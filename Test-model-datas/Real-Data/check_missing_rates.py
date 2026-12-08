"""Exercise the comparison API on controlled and naturally occurring missing values."""

import json
import os
import sys
from fractions import Fraction
from tempfile import TemporaryDirectory

import joblib
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from scipy.stats import false_discovery_control

from run_real_data_checks import OUTPUT, REPO, SOURCES, assert_metrics, checked, source_csv, submit


FLIGHTS = OUTPUT / 'nyc-flights-delay'
FLIGHT_LABEL = 'arrived_15min_late'
TITANIC_SOURCE = (
    'https://raw.githubusercontent.com/datasciencedojo/datasets/master/titanic.csv',
    '4a437fde05fe5264e1701a7387ac6fb75393772ba38bb2c9c566405af5af4bd7',
)
SOURCES['titanic.csv'] = TITANIC_SOURCE


def masked(frame, columns, indices):
    copy = frame.copy()
    for column in columns:
        if pd.api.types.is_integer_dtype(copy[column]):
            copy[column] = copy[column].astype(float)
        copy.loc[indices, column] = np.nan
    return copy


def audit(client, defaults, frame, model_id, model):
    reports = {}
    uploaded = {}

    def upload(name, rows, role, label):
        content = rows.to_csv(index=False)
        key = (content, role, label)
        if key not in uploaded:
            record = checked(client.post('/api/datasets', params={'role': role},
                                         files={'file': (f'{name}.csv', content, 'text/csv')}))
            assert record['profile']['rows'] == len(rows)
            record = checked(client.patch('/api/datasets/' + record['id'], json={'label': label}))
            uploaded[key] = record['id']
        return uploaded[key]

    def run(name, current, *, reference=frame, rules=defaults, isolated=(), label=FLIGHT_LABEL,
            current_label=FLIGHT_LABEL, with_model=True, expected_current=None, metric=True):
        input_rows = current if expected_current is None else expected_current
        path, item = submit(client, name=name, mode='compare', rules=rules, label=label,
                            current_label=current_label, model_id=model_id if with_model else None,
                            dataset_id=upload(name + '-ref', reference, 'reference', label),
                            current_dataset_id=upload(name, current, 'current', current_label))
        result = item['result']
        assert (result['rows'], result['currentRows']) == (len(reference), len(input_rows))
        assert result['mode'] == 'compare' and not result['calibration']['available']
        scenario, = result['scenarios']
        fields = {f['name']: f for f in scenario['fields']}
        assert set(fields) == set(reference.columns) - {label}
        test_fields = [f for f in fields.values() if f['pvalue'] is not None]
        np.testing.assert_allclose([f['adjustedPvalue'] for f in test_fields],
                                   false_discovery_control([f['pvalue'] for f in test_fields], method='bh'))
        expected_hits = []
        counts = {}
        for column, field in fields.items():
            ref_count, cur_count = int(reference[column].isna().sum()), int(input_rows[column].isna().sum())
            ref_rate, cur_rate = Fraction(ref_count, len(reference)), Fraction(cur_count, len(input_rows))
            assert field['referenceMissing'] == float(ref_rate) and field['missing'] == float(cur_rate)
            distribution = field['distribution']
            assert distribution['labels'][-1] == '缺失'
            assert distribution['reference'][-1] == float(ref_rate)
            assert distribution['current'][-1] == float(cur_rate)
            assert np.isclose(sum(distribution['reference']), 1) and np.isclose(sum(distribution['current']), 1)
            missing_hit = cur_rate > Fraction(str(rules['missing']))
            pvalue = field['adjustedPvalue']
            pvalue_hit = pvalue is not None and pvalue < rules['pvalue']
            psi_hit = field['psi'] >= rules['warning']
            expected = 'warning' if missing_hit or pvalue_hit or psi_hit else 'stable'
            if field['psi'] >= rules['critical']:
                expected = 'critical'
            assert field['risk'] == expected, (name, field)
            if column in isolated:
                assert not pvalue_hit and not psi_hit, (name, field)
                assert field['risk'] == ('warning' if missing_hit else 'stable')
            if missing_hit:
                expected_hits.append(column)
            if field['type'] == 'numeric' and min(len(reference) - ref_count, len(input_rows) - cur_count) < 2:
                assert field['pvalue'] is None and pvalue is None
            counts[column] = {'referenceCount': ref_count, 'currentCount': cur_count, 'referenceRate': float(ref_rate),
                              'currentRate': float(cur_rate), 'risk': field['risk'], 'psi': field['psi'],
                              'adjustedPvalue': pvalue, 'missingRuleHit': missing_hit}
        assert scenario['maxMissing'] == max(field['currentRate'] for field in counts.values())
        f1 = f1_drop = None
        if with_model:
            assert_metrics(result['baseline'], reference, label, model)
            if metric:
                assert_metrics(scenario['evaluation'], input_rows, current_label, model)
                f1 = [result['baseline']['metrics']['f1'], scenario['evaluation']['metrics']['f1']]
                f1_drop = f1[0] - f1[1]
                assert f1_drop == scenario['f1Drop'] and scenario['impacted'] == (f1_drop >= rules['impact'])
            else:
                assert scenario['evaluation']['metrics'] is None and scenario['f1Drop'] is None
        else:
            assert result['baseline'] is None and scenario['evaluation'] is None
        report = client.get(path + '/export', params={'format': 'report'})
        report.raise_for_status()
        assert ('基准缺失率' in report.text and '待检测缺失率' in report.text)
        reports[name] = {'rows': [len(reference), len(input_rows)], 'threshold': rules['missing'],
                         'isolated': isolated, 'missingHits': expected_hits, 'f1': f1, 'f1Drop': f1_drop,
                         'fields': counts, 'warnings': result['warnings']}
        print(name, 'ok', 'missing hits:', expected_hits, 'f1 drop:', f1_drop, flush=True)
        return result

    rng = np.random.default_rng(42)
    perm = rng.permutation(frame.index)
    total = len(frame)
    assert total == 27010 and not frame.isna().any().any()
    by_count = {n: masked(frame, ['distance'], perm[:n]) for n in (1, 2431, 2700, 2701, 2702, 2971, 5402, 5403, 8103, 13505, total - 1, total)}
    isolated_rules = defaults | {'warning': 5., 'critical': 10., 'pvalue': 1e-12}
    run('unchanged', frame, isolated=('distance',))
    for n in (2431, 2700, 2701, 2702, 2971):
        run(f'10pct-boundary-{n}', by_count[n], rules=isolated_rules, isolated=('distance',))
    for n in (2700, 2701, 2702):
        run(f'10pct-default-{n}', by_count[n])
    for threshold, n in ((0, 0), (0, 1), (.2, 5402), (.2, 5403)):
        run(f'custom-{threshold}-{n}', by_count[n] if n else frame,
            rules=isolated_rules | {'missing': threshold}, isolated=('distance',))
    for n in (2701, 2702, total):
        run(f'same-reference-and-current-{n}', by_count[n], reference=by_count[n], isolated=('distance',))
    run('100pct-equals-100pct-threshold', by_count[total], reference=by_count[total],
        rules=defaults | {'missing': 1.}, isolated=('distance',))
    run('reference-30pct-current-11pct', by_count[2971], reference=by_count[8103])
    run('reference-30pct-current-9pct', by_count[2431], reference=by_count[8103])
    run('reference-all-missing-recovers', frame, reference=by_count[total])

    run('distance-random-50pct', by_count[13505])
    run('distance-one-valid-numeric', by_count[total - 1])
    run('distance-entirely-missing', by_count[total])
    categorical = masked(frame, ['carrier'], perm[:2701])
    run('category-same-reference-10pct', categorical, reference=categorical, isolated=('carrier',))
    run('category-entirely-missing', masked(frame, ['carrier'], frame.index))
    run('all-model-inputs-missing', masked(frame, frame.columns.drop(FLIGHT_LABEL), frame.index))
    mixed = masked(frame, ['distance', 'carrier'], perm[:2971])
    mixed = masked(mixed, ['sched_dep_time_minutes'], perm[:13505])
    run('multiple-fields-11-and-50pct', mixed)

    for seed in (7, 13, 42, 71, 123):
        ids = np.random.default_rng(seed).choice(frame.index, 8103, replace=False)
        run(f'distance-30pct-random-{seed}', masked(frame, ['distance'], ids))
    for largest in (False, True):
        ordered = frame.sort_values('distance', ascending=not largest, kind='stable')
        run(f'distance-30pct-{"longest" if largest else "shortest"}', masked(frame, ['distance'], ordered.index[:8103]))
    carrier = frame['carrier'].value_counts().idxmax()
    carrier_rows = frame.index[frame.carrier == carrier]
    assert len(carrier_rows) >= 2971
    run(f'distance-11pct-carrier-{carrier}', masked(frame, ['distance'], carrier_rows[:2971]))
    time_rows = frame.sort_values('sched_dep_time_minutes', kind='stable').index[:8103]
    run('departure-time-30pct-earliest', masked(frame, ['sched_dep_time_minutes'], time_rows))

    tokens = ['', ' ', 'NA', 'NaN', 'null', 'inf', '-inf', '0']
    raw = frame.copy()
    raw['distance'] = raw['distance'].astype(object)
    raw.loc[:len(tokens) - 1, 'distance'] = tokens
    expected = masked(frame, ['distance'], frame.index[:len(tokens) - 1])
    expected.loc[len(tokens) - 1, 'distance'] = 0
    run('csv-missing-tokens-and-valid-zero', raw, expected_current=expected, rules=isolated_rules | {'missing': 0})
    run('missing-label-values', masked(mixed, [FLIGHT_LABEL], perm[:100]), metric=False)
    run('prediction-without-current-label', mixed.drop(columns=FLIGHT_LABEL), current_label=None, metric=False)
    run('no-model-data-drift', mixed, with_model=False)

    reference_id = upload('invalid-ref', frame, 'reference', FLIGHT_LABEL)
    invalid_numeric = frame.copy()
    invalid_numeric['distance'] = invalid_numeric['distance'].astype(object)
    invalid_numeric.loc[0, 'distance'] = 'not-a-number'
    for name, invalid, message in (
        ('invalid-numeric-value', invalid_numeric, '应为数值'),
        ('missing-entire-column', frame.drop(columns='distance'), '缺少基准特征字段'),
    ):
        response = client.post('/api/experiments', json={
            'name': name, 'mode': 'compare', 'dataset_id': reference_id,
            'current_dataset_id': upload(name, invalid, 'current', FLIGHT_LABEL),
            'label': FLIGHT_LABEL, 'current_label': FLIGHT_LABEL,
        })
        assert response.status_code == 422 and message in response.json()['detail']
        reports[name] = {'status': 422, 'message': response.json()['detail']}
        print(name, 'ok', flush=True)

    titanic = source_csv('titanic.csv')
    cohorts = {group: rows[['Age', 'Cabin', 'Sex', 'Survived']].reset_index(drop=True)
               for group, rows in titanic.groupby('Pclass')}
    for ref, current in ((1, 2), (1, 3), (3, 1)):
        run(f'titanic-class-{ref}-vs-{current}', cohorts[current], reference=cohorts[ref],
            label='Survived', current_label='Survived', with_model=False)
    run('titanic-class-3-natural-missing-without-drift', cohorts[3], reference=cohorts[3],
        label='Survived', current_label='Survived', with_model=False, isolated=('Age', 'Cabin'))
    return reports


def main():
    sys.path.insert(0, str(REPO))
    with TemporaryDirectory(prefix='driftsentinel-missing-checks-') as workspace:
        os.environ['DRIFTSENTINEL_DATA_DIR'] = workspace
        os.environ.pop('DRIFTSENTINEL_PUBLIC_ORIGIN', None)
        from backend.app import app

        frame = pd.read_csv(FLIGHTS / 'datas/current_2013-09.csv')
        path = FLIGHTS / 'model/nyc-flights-delay.joblib'
        model = joblib.load(path)
        with TestClient(app) as client, path.open('rb') as file:
            defaults = checked(client.get('/api/rules'))
            record = checked(client.post('/api/models/joblib', files={'file': (path.name, file)}, data={
                'metadata': json.dumps({'name': 'NYC flights missing-rate checks', 'version': 'v1', 'consent': True}),
            }))
            reports = audit(client, defaults, frame, record['id'], model)
            assert checked(client.get('/api/rules')) == defaults
    output = OUTPUT / 'missing-rate-results.json'
    output.write_text(json.dumps({'cases': len(reports), 'results': reports}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{len(reports)} checks passed. {output}', flush=True)


if __name__ == '__main__':
    main()
