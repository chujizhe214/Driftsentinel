import json
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
from backend.analytics import (
    batch_signals,
    benjamini_hochberg,
    calibrate_observed,
    calibration,
    calibration_samples,
    detect,
    distribution,
    evaluate,
    generate,
    load_predictor,
    profile,
    read_csv,
    run_experiment,
    validate_calibration,
    validate_output,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def frame():
    return pd.DataFrame({'value':np.arange(100,dtype=float),'group':['a']*50+['b']*50,'label':['no','yes']*50})


def test_csv_handles_quoted_multiline_and_bom():
    content='\ufeffvalue,group,label\n'+''.join(f'{i},"a,b\ninside",{i%2}\n' for i in range(30))
    result=read_csv(content.encode('utf-8'))
    assert len(result)==30
    assert result.group.iloc[0]=='a,b\ninside'


@pytest.mark.parametrize('text',['a,a\n1,2\n','a,b\n1,2,3\n','just a single column\n1\n','a,b\n'])
def test_csv_rejects_invalid_input(text):
    with pytest.raises(ValueError):
        read_csv(text.encode())


def test_profile_counts_missing_duplicates(frame):
    frame.loc[0,'value']=np.nan
    combined=pd.concat([frame,frame.iloc[[1]]],ignore_index=True)
    result=profile(combined)
    assert result['duplicates']==1
    assert result['fields'][0]['missing']==pytest.approx(1/101)


def test_identical_data_psi_zero_and_new_values_finite(frame):
    assert distribution(frame.value,frame.value,'numeric')['psi']==pytest.approx(0)
    shifted=frame.value+1000
    assert np.isfinite(distribution(frame.value,shifted,'numeric')['psi'])
    assert distribution(frame.value,shifted,'numeric')['psi']>1


def test_categorical_distribution_with_missing_and_new_categories():
    reference = pd.Series(['a'] * 40 + ['b'] * 30 + ['c'] * 20 + [None] * 10)
    current = pd.Series(['a'] * 25 + ['b'] * 35 + ['new'] * 25 + [None] * 15)
    reference_values = reference.dropna().astype(str)
    current_values = current.dropna().astype(str)
    categories = pd.concat([reference_values, current_values]).value_counts().head(12).index.tolist()
    labels = categories.copy()
    reference_counts = [(reference_values == category).sum() for category in categories]
    current_counts = [(current_values == category).sum() for category in categories]
    if len(labels) > len(categories):
        reference_counts.append(len(reference_values) - sum(reference_counts))
        current_counts.append(len(current_values) - sum(current_counts))
    reference_counts.append(reference.isna().sum())
    current_counts.append(current.isna().sum())
    reference_share = np.asarray(reference_counts, dtype=float) / len(reference)
    current_share = np.asarray(current_counts, dtype=float) / len(current)
    expected_reference = np.clip(reference_share, 1e-6, None)
    expected_current = np.clip(current_share, 1e-6, None)
    expected_reference /= expected_reference.sum()
    expected_current /= expected_current.sum()
    expected = np.sum((expected_current - expected_reference)
                      * np.log(expected_current / expected_reference))
    actual = distribution(reference, current, 'categorical')
    assert actual['labels'] == labels + ['缺失']
    assert actual['reference'] == pytest.approx(reference_share)
    assert actual['current'] == pytest.approx(current_share)
    assert actual['psi'] == pytest.approx(expected)


def test_high_cardinality_category_skips_chi_square_and_preserves_psi(monkeypatch):
    import backend.analytics as analytics

    reference = pd.DataFrame({'record_id': [f'id-{index}' for index in range(10_000)]})
    current = reference.copy()
    rules = {'warning': .2, 'critical': .3, 'pvalue': .05, 'missing': .1}
    monkeypatch.setattr(analytics, 'chi2_contingency', lambda *_args, **_kwargs: pytest.fail('卡方检验不应运行'))
    field = detect(reference, current, None, rules)[0]
    assert field['method'] == 'psi_only'
    assert field['methodNote'] == '高基数类别，仅提供 PSI'
    assert field['statistic'] is None and field['pvalue'] is None
    assert field['psi'] == pytest.approx(0)


def test_sparse_categorical_expectations_skip_chi_square(frame):
    reference = pd.DataFrame({'category': ['a'] * 45 + ['b'] * 5})
    current = pd.DataFrame({'category': ['a'] * 45 + ['new'] * 5})
    field = detect(reference, current, None, {
        'warning': .2, 'critical': .3, 'pvalue': .05, 'missing': .1,
    })[0]
    assert field['method'] == 'psi_only'
    assert field['methodNote'] == '类别期望频数过低，仅提供 PSI'
    assert field['pvalue'] is None


def test_categorical_chi_square_matches_contingency_from_value_counts():
    from scipy.stats import chi2_contingency

    reference = pd.Series(['a'] * 80 + ['b'] * 70 + [None] * 50)
    current = pd.Series(['a'] * 60 + ['b'] * 90 + [None] * 50)
    counts = np.array([[80, 70, 50], [60, 90, 50]])
    expected_statistic, expected_pvalue, _, _ = chi2_contingency(counts, correction=False)
    field = detect(reference.to_frame('category'), current.to_frame('category'), None, {
        'warning': .2, 'critical': .3, 'pvalue': .05, 'missing': .1,
    })[0]
    assert field['method'] == 'chi_square'
    assert field['statistic'] == pytest.approx(expected_statistic)
    assert field['pvalue'] == pytest.approx(expected_pvalue)


def test_benjamini_hochberg_adjusts_pvalues_monotonically_and_keeps_missing_values():
    adjusted = benjamini_hochberg([.01, .04, .03, .2, None])
    assert adjusted == pytest.approx([.04, 4 / 75, 4 / 75, .2, None])


def test_field_risk_uses_adjusted_pvalues_across_all_tested_fields(frame, monkeypatch):
    from types import SimpleNamespace
    import backend.analytics as analytics

    reference = pd.DataFrame({f'feature_{i}': frame['value'] for i in range(16)})

    def fake_ks(sample_a, sample_b, method):
        return SimpleNamespace(statistic=.01, pvalue=.01 if sample_a.name == 'feature_0' else .5)

    monkeypatch.setattr(analytics, 'ks_2samp', fake_ks)
    fields = detect(reference, reference, None, {
        'warning': .5,
        'critical': .6,
        'pvalue': .05,
        'missing': .1,
    })
    first = next(field for field in fields if field['name'] == 'feature_0')
    assert first['pvalue'] == .01
    assert first['adjustedPvalue'] == pytest.approx(.16)
    assert first['risk'] == 'stable'


@pytest.mark.parametrize('typ,strength',[('mean_shift',20),('variance',80),('missing',30),('outlier',10),('categorical',75)])
def test_scenarios_are_reproducible_and_do_not_mutate(frame,typ,strength):
    field='group' if typ=='categorical' else 'value'
    config={'type':typ,'field':field,'strength':strength,'category':'a'}
    original=frame.copy(deep=True)
    pd.testing.assert_frame_equal(generate(frame,config,42),generate(frame,config,42))
    pd.testing.assert_frame_equal(frame,original)


def test_variance_mean_and_missing_targets(frame):
    changed=generate(frame,{'type':'variance','field':'value','strength':100},42)
    assert changed.value.mean()==pytest.approx(frame.value.mean())
    assert changed.value.var()==pytest.approx(frame.value.var()*2)
    missing=generate(frame,{'type':'missing','field':'value','strength':25},42)
    assert missing.value.isna().mean()==pytest.approx(.25)


def test_categorical_resamples_whole_rows(frame):
    changed=generate(frame,{'type':'categorical','field':'group','strength':80,'category':'a'},42)
    assert (changed.group=='a').mean()==.8
    assert (changed.group.to_numpy()==np.where(changed.value.to_numpy()<50,'a','b')).all()


def test_label_excluded_from_detectors(frame):
    rules={'warning':.2,'critical':.3,'pvalue':.05,'missing':.1}
    result=detect(frame,frame,'label',rules)
    assert {f['name'] for f in result}=={'value','group'}
    assert all(f['psi']==0 and f['risk']=='stable' for f in result)


def test_exported_model_matches_sklearn_and_reference_metrics():
    data=json.loads((ROOT/'public/demo/model.json').read_text())
    model={'id':data['id'],'kind':'builtin','path':str(ROOT/'public/demo/model.json'),'positiveClass':'yes','negativeClass':'no'}
    predictor=load_predictor(model)
    rows=pd.DataFrame([p['row'] for p in data['parityRows']])
    _,proba=predictor(rows)
    np.testing.assert_allclose(proba,[p['probability'] for p in data['parityRows']],atol=1e-12)
    reference=pd.read_csv(ROOT/'public/demo/bank_reference.csv')
    metrics=evaluate(reference,'y',model,predictor)['metrics']
    for key in ('f1','recall','auc'):
        assert metrics[key]==pytest.approx(data['referenceMetrics'][key],abs=1e-12)
    assert evaluate(reference,None,model,predictor)['metrics'] is None


def test_invalid_prediction_shapes_and_probabilities():
    model={'positiveClass':'1','negativeClass':'0'}
    with pytest.raises(ValueError,match='一维'):
        validate_output(np.ones((4,1)),None,4,model)
    with pytest.raises(ValueError,match='概率'):
        validate_output(np.ones(4),np.array([.5,.5,np.nan,.4]),4,model)


def test_calibration_no_labels_cannot_claim_recommendation():
    assert not calibration([],None,{'impact':.03})['available']


def test_batch_signals_keep_direction_and_support_unlabelled_predictions():
    baseline = {'positiveRate': .5, 'probability': [.5, .5], 'metrics': {'confusion': [[2, 1], [0, 1]]}}
    current = {'positiveRate': .25, 'probability': [.75, .25], 'metrics': {'confusion': [[2, 0], [1, 1]]}}
    result = {'baseline': baseline, 'scenarios': [{'evaluation': current}]}
    assert batch_signals(result) == {'predictionDelta': -.25, 'actualDelta': .25, 'probabilityDistance': .25}
    current.update(metrics=None, probability=None)
    assert batch_signals(result) == {'predictionDelta': -.25, 'actualDelta': None, 'probabilityDistance': None}


def test_chronological_calibration_never_rebalances_by_outcome_or_refits_on_holdout():
    def batch(drop, rate):
        scene = scored_scenario(.9 - drop, kind='observed')
        scene.update(f1Drop=drop, fields=[])
        scene['evaluation']['positiveRate'] = rate
        return {'baseline': {'metrics': {'f1': .9}, 'positiveRate': .5}, 'scenarios': [scene]}

    rules = {'impact': .03, 'prediction_change': .15}
    steady, up, down = batch(0, .5), batch(.1, .75), batch(.1, .25)
    blocked = calibrate_observed([steady] * 4 + [up] * 4, rules)
    assert blocked['screening']['tuningAffected'] == 0
    assert blocked['screening']['validationAffected'] == 4
    assert all(report['candidate'] is None for report in blocked['families'].values())
    tuning = [steady, up, steady, down]
    good = calibrate_observed(tuning * 2, rules)['families']['prediction_change']
    assert good['best']['threshold'] == .25
    assert good['validation']['tp'] == 2
    # A candidate that passes the minimum recall can still be strictly worse than the old rule.
    worse = calibrate_observed(tuning + [steady, up, steady, batch(.1, .7)], rules)['families']['prediction_change']
    assert worse['validation']['recall'] == .5
    assert worse['previousValidation']['tp'] == 2
    assert worse['best'] is None and '保留原阈值' in worse['reason']
    shifted = calibrate_observed(tuning + [steady, batch(.1, .6)] * 2, rules)['families']['prediction_change']
    assert shifted['candidate'] == good['candidate']
    assert shifted['validation']['fn'] == 2 and shifted['best'] is None
    sparse = calibrate_observed(tuning + [up] * 4, rules)['families']['prediction_change']
    assert sparse['candidate'] == good['candidate'] and sparse['best'] is None
    unknown = batch(.1, None)
    missing = calibrate_observed(tuning + tuning + [unknown], rules)
    assert missing['predictionReplay']['skipped'] == 1
    assert missing['families']['prediction_change']['best'] is None
    assert '预测正类比例' in missing['families']['prediction_change']['reason']


def test_single_field_psi_locks_field_and_threshold_before_validation():
    base = {'metrics': {'f1': .9}}
    rules = {'impact': .03}

    def cases(first, second):
        return [{**scored_scenario(.8 if i >= 2 else .9, psi=9.),
                 'fieldPsi': {'age': age, 'contact': contact, 'month': 9.}}
                for i, (age, contact) in enumerate(zip(first, second))]

    tuning = cases([.1, .2, .6, .7], [.3, .4, .1, .2])
    holdout = cases([.6, .7, .1, .2], [.1, .2, .6, .7])
    result = calibration(tuning, base, rules, select=True)
    assert result['families']['psi']['candidate'] is None
    chosen = result['psiPerformance']
    assert chosen['field'] == 'age' and chosen['candidate']['threshold'] == pytest.approx(.4)
    validate_calibration(result, holdout, base, rules)
    assert chosen['field'] == 'age' and chosen['validation']['threshold'] == pytest.approx(.4)
    assert chosen['validation']['tp'] == 0 and chosen['best'] is None
    validate_calibration(result, tuning, base, rules)
    assert chosen['best']['threshold'] == pytest.approx(.4)


def test_constant_numeric_psi_distinguishes_lower_higher_equal_and_missing():
    reference = pd.Series([0.] * 100)
    assert distribution(reference, reference, 'numeric')['psi'] == 0
    shifted = distribution(reference, pd.Series([10.] * 100), 'numeric')
    assert shifted['psi'] > 1
    assert shifted['reference'] == [0, 1, 0, 0]
    assert shifted['current'] == [0, 0, 1, 0]
    mixed = distribution(reference, pd.Series([-1., 0., 1., np.nan]), 'numeric')
    assert mixed['current'] == [.25, .25, .25, .25]


def scored_scenario(f1, *, kind='mean_shift', psi=0., missing=0., adjusted=1., raw=1.):
    return {'type': kind, 'evaluation': {'metrics': {'f1': f1}}, 'maxPsi': psi,
            'maxMissing': missing, 'minAdjustedPvalue': adjusted, 'minPvalue': raw}


def test_calibration_missing_cutoff_matches_actual_detection():
    reference = pd.DataFrame({'value': np.arange(100, dtype=float)})
    current = reference.copy()
    rules = {'warning': 9., 'critical': 10., 'pvalue': 0., 'missing': .1, 'impact': .03}
    scenarios = []
    for missing_count, expected_risk in [(10, 'stable'), (11, 'warning')]:
        current.loc[:missing_count - 1, 'value'] = np.nan
        field = detect(reference, current, None, rules)[0]
        assert field['risk'] == expected_risk
        scenarios.append(scored_scenario(.8, kind='missing', missing=field['missing']))
    result = calibration(scenarios, {'metrics': {'f1': .9}}, rules)
    score = next(row for row in result['families']['missing']['rows'] if row['threshold'] == .1)
    assert (score['tp'], score['fn']) == (1, 1)


def test_calibration_pvalue_prefers_bh_including_explicit_null_and_strict_cutoff():
    legacy = scored_scenario(.8, raw=.001)
    del legacy['minAdjustedPvalue']
    cases = [legacy, scored_scenario(.8, adjusted=.08, raw=.001),
             scored_scenario(.8, adjusted=None, raw=.001), scored_scenario(.8, adjusted=.05, raw=.001),
             scored_scenario(.8, adjusted=.049, raw=.001)]
    result = calibration(cases, {'metrics': {'f1': .9}}, {'impact': .03})
    score = next(row for row in result['families']['pvalue']['rows'] if row['threshold'] == .05)
    assert (score['tp'], score['fn']) == (2, 3)
    assert score['falseAlarm'] is None


def test_sparse_numeric_field_has_no_ks_pvalue():
    reference = pd.DataFrame({'value': [0., np.nan, np.nan]})
    current = pd.DataFrame({'value': [10., np.nan, np.nan]})
    field = detect(reference, current, None, {'warning': .2, 'critical': .3, 'pvalue': .05, 'missing': .1})[0]
    assert field['pvalue'] is None and field['adjustedPvalue'] is None
    assert field['psi'] > 1


@pytest.mark.parametrize('affected_count,non_affected_count,psi', [(2, 2, 0.), (1, 3, .5), (3, 1, .5), (0, 4, .5)])
def test_calibration_abstains_without_enough_evidence_or_detection(affected_count, non_affected_count, psi):
    baseline = {'metrics': {'f1': .9}}
    cases = [scored_scenario(.8, psi=psi)] * affected_count + [scored_scenario(.9)] * non_affected_count
    cases = [{**case, 'type': 'combined', 'steps': [{'type': 'missing'}]} for case in cases]
    result = calibration(cases, baseline, {'impact': .03}, select=True)
    for family in ('missing', 'psi', 'pvalue'):
        assert result['families'][family]['candidate'] is None
        assert result['families'][family]['best'] is None


def test_calibration_holds_threshold_fixed_when_validation_fails():
    baseline = {'metrics': {'f1': .9}}
    non_impacts = [scored_scenario(.9, psi=.02), scored_scenario(.9, psi=.08)]
    tuning = [scored_scenario(.8, psi=.55), scored_scenario(.75, psi=.6)] + non_impacts
    holdout = [scored_scenario(.8, psi=.2), scored_scenario(.75, psi=.23)] + non_impacts
    rules = {'impact': .03}
    result = calibration(tuning, baseline, rules, select=True)
    validate_calibration(result, holdout, baseline, rules)
    family = result['families']['psi']
    assert family['candidate']['threshold'] == family['validation']['threshold'] == .5
    assert family['candidate']['tp'] == family['validation']['fn'] == 2
    assert family['best'] is None and '复测组' in family['reason']
    result = calibration(holdout, baseline, rules, select=True)
    assert result['families']['psi']['candidate']['threshold'] == .2
    assert result['families']['psi']['best'] is None


def test_calibration_split_is_disjoint_stratified_deterministic_and_respects_size(frame):
    frame['label'] = ['rare'] * 3 + ['common'] * 97
    tuning, validation = calibration_samples(frame, 'label', 500, 10, np.random.default_rng(42))
    assert len(tuning) == len(validation) == 49
    assert set(tuning.value).isdisjoint(validation.value)
    assert all(set(group.label) == {'rare', 'common'} for group in (tuning, validation))
    again = calibration_samples(frame, 'label', 500, 10, np.random.default_rng(42))
    pd.testing.assert_frame_equal(tuning, again[0])
    pd.testing.assert_frame_equal(validation, again[1])
    small = calibration_samples(frame, 'label', 20, 10, np.random.default_rng(42))
    assert len(small[0]) == len(small[1]) == 20
    assert calibration_samples(frame, 'label', 500, 50, np.random.default_rng(42)) is None


def test_experiment_validates_a_usable_candidate_on_both_partitions():
    from backend.schemas import Rules

    frame = pd.DataFrame({'signal': [-1., 1.] * 50, 'label': [0, 1] * 50})
    model = {'positiveClass': '1', 'negativeClass': '0'}

    def predict(data):
        return (data.signal > 0).to_numpy(dtype=int), None

    scenarios = [{'id': str(i), 'type': kind, 'field': 'signal', 'strength': strength, 'enabled': True}
                 for i, (kind, strength) in enumerate([
                     ('mean_shift', 120), ('mean_shift', 200), ('variance', 20), ('variance', 50), ('variance', 50),
                 ])]
    request = {'label': 'label', 'seed': 42, 'samples': 140, 'scenarios': scenarios,
               'sweep': False, 'rules': Rules(min_samples=25).model_dump()}
    result = run_experiment(frame, model, request, lambda *_: None, lambda: False, predictor=predict)
    assert result['rows'] == 140 and len(result['scenarios']) == 6
    cal = result['calibration']
    assert cal['screening']['tuningSamples'] == cal['screening']['validationSamples'] == 50
    psi = cal['families']['psi']
    assert psi['count'] == 4
    assert psi['best']['threshold'] == psi['validation']['threshold'] == .5
    assert psi['best']['recall'] == psi['validation']['recall'] == 1
    assert psi['best']['falseAlarm'] == psi['validation']['falseAlarm'] == 0

    request['rules']['min_samples'] = 51
    result = run_experiment(frame, model, request, lambda *_: None, lambda: False, predictor=predict)
    assert result['rows'] == 140
    assert result['calibration']['families']['psi']['best'] is None
    assert '至少 51 行' in result['calibration']['families']['psi']['reason']


def test_experiment_reports_field_progress_and_honors_cancellation_during_detection(frame):
    from backend.schemas import Rules

    request = {
        'label': 'label', 'seed': 42, 'samples': 100,
        'scenarios': [{'id': 'missing', 'type': 'missing', 'field': 'value',
                       'strength': 20, 'enabled': True}],
        'sweep': False, 'rules': Rules().model_dump(),
    }
    messages = []
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 6

    with pytest.raises(InterruptedError, match='实验已取消'):
        run_experiment(frame, None, request,
                       lambda _progress, message: messages.append(message), cancelled,
                       predictor=None)
    assert any('已完成 0/2 个字段' in message for message in messages)
    assert any('已完成 1/2 个字段' in message for message in messages)


def test_categorical_numeric_codes_match_across_batch_dtypes():
    from backend.analytics import distribution
    import pandas as pd

    reference = pd.Series([0, 1, 2] * 20)
    assert distribution(reference, reference.astype(float), 'categorical')['psi'] == 0


def test_tail_replacement_is_detected_even_if_chart_looks_unchanged():
    def frame(prefix):
        common = [str(i) for i in range(12) for _ in range(100)]
        return pd.DataFrame({'dest': common + [f'{prefix}{i}' for i in range(100)] * 6})

    rules = {'warning': .5, 'critical': .6, 'pvalue': .05, 'missing': .1}
    field = detect(frame('A'), frame('B'), None, rules)[0]
    chart = field['distribution']
    assert chart['reference'] == chart['current']
    assert len(chart['labels']) == 14
    assert chart['newCategories'] == chart['lostCategories'] == 100
    assert chart['newCategoryShare'] == pytest.approx(1 / 3)
    assert field['method'] == 'psi_only'
    assert field['risk'] == 'critical' and field['psi'] > .6


def test_calibration_adds_tuning_only_cutoffs_between_grid_points():
    base, rules = {'metrics': {'f1': .9}}, {'impact': .03}
    tuning = [scored_scenario(.9, psi=.11), scored_scenario(.9, psi=.12),
              scored_scenario(.7, psi=.14), scored_scenario(.8, psi=.145)]
    cal = calibration(tuning, base, rules, select=True)
    family = cal['families']['psi']
    assert family['candidate']['threshold'] == pytest.approx(.13)
    assert family['best'] is None
    validate_calibration(cal, tuning, base, rules)
    assert family['best']['threshold'] == pytest.approx(.13)


def test_pair_is_locked_before_holdout_and_both_fields_must_contribute():
    base, rules = {'metrics': {'f1': .9}}, {'impact': .03}

    def case(field, affected=True):
        return {**scored_scenario(.7 if affected else .9, psi=1.),
                'fieldPsi': {name: float(name == field) for name in ['a', 'b', 'c', 'd']}}

    tuning = [case('a')] * 3 + [case('b')] * 3 + [case('c')] + [case('d', False)] * 5
    cal = calibration(tuning, base, rules, select=True)
    perf = cal['psiPerformance']
    assert (perf['field'], perf['secondField']) == ('a', 'b')
    assert perf['uniqueHits'] == [3, 3] and perf['best'] is None
    validate_calibration(cal, tuning, base, rules)
    assert perf['best']['threshold'] == .5
    # Overall recall passes, but b no longer adds enough unique detections.
    validation = [case('a')] * 5 + [case('b'), case('c')] + [case('d', False)] * 5
    validate_calibration(cal, validation, base, rules)
    assert perf['validationUniqueHits'] == [5, 1] and perf['best'] is None
    assert perf['validation']['threshold'] == .5


def test_noise_check_vetoes_sensitive_rule_and_is_reproducible():
    from backend.analytics import check_psi_noise
    frame = pd.DataFrame({'a': np.arange(300, dtype=float)})
    def check(t):
        report = {'field': 'a', 'candidate': {'threshold': t}, 'best': {'threshold': t}}
        check_psi_noise(report, frame, None, 42, lambda: False)
        return report
    rejected = check(.00001)
    assert rejected['best'] is None and rejected['noiseCheck']['hits'] > 10
    assert rejected == check(.00001)
    assert check(5.)['best'] is not None
