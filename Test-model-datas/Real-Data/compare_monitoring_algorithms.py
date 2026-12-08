"""Compare DriftSentinel and open-source monitoring methods on fixed reference datasets.

Prepare rows and PSI in the project environment. Run the evaluation in an isolated
environment with nannyml==0.13.1 and salesforce-merlion==2.0.4 installed.
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

OUTPUT = Path(__file__).resolve().parent
REPO = OUTPUT.parents[1]
sys.path.insert(0, str(REPO))
IMPACT = .03
RECALL_MIN = .5
ALARM_MAX = .25


def prepare(path):
    import httpx
    import joblib
    import pandas as pd
    from sklearn.metrics import f1_score

    from backend.analytics import detect, load_predictor
    from backend.schemas import Rules
    from check_bank_monthly_psi import load_batches
    from run_real_data_checks import CACHE, source_csv, train_model

    rules = Rules().model_dump()

    def observed(frame, label, positive, predictor):
        classification, probability = predictor(frame.drop(columns=label))
        prediction = [int(value == positive) for value in classification]
        actual = frame[label].eq(positive).astype(int).tolist()
        return {'probability': probability.tolist(), 'prediction': prediction, 'actual': actual,
                'f1': float(f1_score(actual, prediction))}

    def build(reference, monthly, label, positive, predictor):
        reference = reference.reset_index(drop=True)
        baseline = observed(reference, label, positive, predictor)
        batches = []
        for time, frame in monthly:
            if len(frame) < rules['min_samples'] or frame[label].nunique() != 2:
                continue
            frame = frame.reset_index(drop=True)
            batch = observed(frame, label, positive, predictor)
            fields = detect(reference, frame, label, rules)
            psi = {f['name']: f['psi'] for f in fields}
            batches.append({'time': str(time), 'rows': len(frame), 'fieldPsi': psi, 'maxPsi': max(psi.values()), **batch})
        return {'baseline': baseline, 'batches': batches}

    reference, monthly, _, _ = load_batches()
    bank = {'kind': 'builtin', 'path': str(REPO / 'public/demo/model.json'), 'positiveClass': 'yes', 'negativeClass': 'no'}
    datasets = {'Bank Marketing': build(reference, monthly, 'y', 'yes', load_predictor(bank))}
    prior = json.loads((OUTPUT / 'bank-monthly-psi-results.json').read_text(encoding='utf-8'))
    for original, repeat in zip(prior['batches'], datasets['Bank Marketing']['batches'], strict=True):
        assert repeat['time'] == original['period'] and abs(repeat['f1'] - original['f1']) < 1e-12
        assert abs(repeat['maxPsi'] - original['maxPsi']) < 1e-12
    print('Bank Marketing prepared', flush=True)

    folder = OUTPUT / 'nyc-flights-delay'
    flight_model = joblib.load(folder / 'model/nyc-flights-delay.joblib')
    flight_reference = pd.read_csv(folder / 'datas/reference_2013-07.csv')
    raw_flights = source_csv('flights.csv').dropna(subset=['arr_delay'])
    days = pd.to_datetime(raw_flights[['year', 'month', 'day']])
    flight_months = []
    for month in range(8, 13):
        source = raw_flights.loc[days.dt.month == month]
        month_days = days.loc[source.index]
        window = pd.read_csv(folder / 'datas' / f'current_2013-{month:02d}.csv')
        assert len(window) == len(source)
        assert window.weekday.tolist() == month_days.dt.day_name().tolist()
        assert window.arrived_15min_late.tolist() == source.arr_delay.ge(15).astype(int).tolist()
        assert window.distance.tolist() == source.distance.tolist()
        window['week'] = ((month_days - pd.Timestamp('2013-08-01')).dt.days // 7).to_numpy()
        flight_months.append(window)
    flight_future = pd.concat(flight_months, ignore_index=True)
    flight_weeks = [(pd.Timestamp('2013-08-01') + pd.Timedelta(days=7 * int(i)), frame.drop(columns='week'))
                    for i, frame in flight_future.groupby('week') if i < 21]
    datasets['NYC Flights'] = build(flight_reference, flight_weeks, 'arrived_15min_late', 1,
                                    lambda frame: (flight_model.predict(frame), flight_model.predict_proba(frame)[:, 1]))
    print('NYC Flights prepared', flush=True)

    electricity_path = CACHE / 'electricity.arff'
    if not electricity_path.exists():
        url = 'https://www.openml.org/data/v1/download/2419/electricity-normalized.arff'
        electricity_path.write_bytes(httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().content)
    columns = ['date', 'day', 'period', 'nswprice', 'nswdemand', 'vicprice', 'vicdemand', 'transfer', 'class']
    with electricity_path.open(encoding='utf-8') as file:
        for line in file:
            if line.strip().lower() == '@data':
                break
        electricity = pd.read_csv(file, names=columns)
    assert len(electricity) == 45312
    electricity = electricity.sort_values(['date', 'period'], kind='stable', ignore_index=True)
    electricity['class'] = electricity['class'].eq('UP').astype(int)
    electricity = electricity.drop(columns=['date', 'nswprice', 'vicprice'])
    train_end, reference_end, window = 13440, 20160, 672
    model = train_model(electricity.iloc[:train_end], 'class')
    periods = [(f'{i + 1}-{i + window}', electricity.iloc[i:i + window])
               for i in range(reference_end, len(electricity) - window + 1, window)]
    datasets['Electricity'] = build(electricity.iloc[train_end:reference_end], periods, 'class', 1,
                                    lambda frame: (model.predict(frame), model.predict_proba(frame)[:, 1]))
    print('Electricity prepared', flush=True)

    bike_archive = CACHE / 'bike-sharing.zip'
    if not bike_archive.exists():
        url = 'https://archive.ics.uci.edu/static/public/275/bike+sharing+dataset.zip'
        bike_archive.write_bytes(httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().content)
    with ZipFile(bike_archive) as archive, archive.open('hour.csv') as hourly:
        rides = pd.read_csv(hourly, parse_dates=['dteday'])
    assert len(rides) == 17379 and not rides.duplicated(['dteday', 'hr']).any()
    assert rides.cnt.eq(rides.casual + rides.registered).all()
    rides = rides.sort_values(['dteday', 'hr'])
    features = rides[['hr', 'weekday', 'workingday', 'weathersit', 'temp', 'hum', 'windspeed']].copy()
    features['high_demand'] = rides.cnt.ge(150).astype(int)
    train_end = pd.Timestamp('2011-07-01')
    reference_end = pd.Timestamp('2011-10-01')
    period_days = 14
    test_days = rides.loc[rides.dteday >= reference_end, 'dteday']
    full_periods = (test_days.max() - reference_end + pd.Timedelta(days=1)).days // period_days
    ids = (test_days - reference_end).dt.days // period_days
    periods = [(reference_end + pd.DateOffset(days=period_days * int(i)), features.loc[days.index])
               for i, days in test_days.groupby(ids) if i < full_periods]
    model = train_model(features.loc[rides.dteday < train_end], 'high_demand')
    reference = features.loc[rides.dteday.between(train_end, reference_end, inclusive='left')]
    datasets['Bike Sharing'] = build(reference, periods, 'high_demand', 1,
                                     lambda frame: (model.predict(frame), model.predict_proba(frame)[:, 1]))
    print('Bike Sharing prepared', flush=True)
    path.write_text(json.dumps({'rules': rules, 'datasets': datasets}, allow_nan=False), encoding='utf-8')


def evaluate(prepared, output):
    from importlib.metadata import version

    os.environ['NML_DISABLE_USAGE_LOGGING'] = '1'
    import numpy as np
    import pandas as pd
    from merlion.post_process.threshold import Threshold
    from merlion.utils import TimeSeries
    from nannyml import CBPE
    from sklearn.metrics import f1_score, roc_curve

    from backend.analytics import calibration, validate_calibration

    def summarize(rows, alert):
        hits = [bool(alert(row)) for row in rows]
        positive = [row['affected'] for row in rows]
        return {'tp': sum(a and b for a, b in zip(hits, positive)), 'positives': sum(positive),
                'fp': sum(a and not b for a, b in zip(hits, positive)), 'negatives': len(rows) - sum(positive)}

    def qualifies(counts):
        return (min(counts['positives'], counts['negatives']) >= 2
                and counts['tp'] / counts['positives'] >= RECALL_MIN
                and counts['fp'] / counts['negatives'] <= ALARM_MAX)

    def roc_threshold(rows, score):
        truth = [row['affected'] for row in rows]
        alarm, recall, thresholds = roc_curve(truth, [score(row) for row in rows], drop_intermediate=False)
        eligible = np.flatnonzero((recall >= RECALL_MIN) & (alarm <= ALARM_MAX))
        if not len(eligible):
            return None
        n_positive = sum(truth)
        n_negative = len(truth) - n_positive
        f1 = 2 * recall * n_positive / (n_positive + recall * n_positive + alarm * n_negative)
        i = max(eligible, key=lambda j: (f1[j], -alarm[j], thresholds[j]))
        return float(thresholds[i]), (float(f1[i]), -float(alarm[i]))

    def merlion_95(rows, score):
        series = pd.Series([score(row) for row in rows], index=pd.date_range('2020-01-01', periods=len(rows), freq='D'), name='psi')
        model = Threshold(abs_score=False)
        model.train(TimeSeries.from_pd(series), unsup_quantile=.95)
        assert np.isclose(model.alm_threshold, np.quantile(series.to_numpy(), .95))
        return float(model.alm_threshold)

    def cbpe_predictions(reference, batches):
        def probabilities(row):
            return pd.DataFrame({key: row[key] for key in ('prediction', 'probability', 'actual')})

        data = pd.concat([probabilities(row).drop(columns='actual').assign(batch=i)
                          for i, row in enumerate(batches)], ignore_index=True)
        ref = probabilities(reference)
        cbpe = CBPE(y_true='actual', y_pred='prediction', y_pred_proba='probability',
                    metrics=['f1'], problem_type='classification_binary', chunk_size=max(1, len(ref) // 5))
        cbpe.fit(ref)
        # Estimate each independently to retain the actual calendar batch boundaries and sizes.
        for batch_id, frame in data.groupby('batch', sort=True):
            cbpe.chunker.chunk_size = len(frame)
            estimate = cbpe.estimate(frame.drop(columns='batch').reset_index(drop=True)).filter(period='analysis').data
            f1 = estimate[('f1', 'value')].to_numpy()
            assert len(f1) == 1 and np.isfinite(f1[0])
            batches[batch_id]['estimatedF1'] = float(f1[0])

    raw = json.loads(prepared.read_text(encoding='utf-8'))
    output_data = {'versions': {name: version(name) for name in ('scikit-learn', 'salesforce-merlion', 'nannyml')}, 'datasets': {}}
    for name, data in raw['datasets'].items():
        reference = data['baseline']
        baseline = {'metrics': {'f1': reference['f1']}}
        batches = data['batches']
        cbpe_predictions(reference, batches)
        for row in batches:
            row.update(f1Drop=reference['f1'] - row['f1'], affected=reference['f1'] - row['f1'] >= IMPACT)
            assert abs(f1_score(row['actual'], row['prediction']) - row['f1']) < 1e-12

        groups = [[row for row in batches if row['affected'] == group] for group in (True, False)]
        halves = [(group[:(len(group) + 1) // 2], group[(len(group) + 1) // 2:]) for group in groups]
        split_at = (len(batches) + 1) // 2
        result = {'referenceF1': reference['f1'], 'referenceRows': len(reference['actual']), 'splits': {},
                  'batches': [{key: value for key, value in row.items() if key not in ('actual', 'probability', 'prediction')}
                              for row in batches]}
        split_data = [('stratified', halves[0][0] + halves[1][0], halves[0][1] + halves[1][1]),
                      ('chronological', batches[:split_at], batches[split_at:])]
        for split, tuning, holdout in split_data:
            marks = lambda rows: [{**row, 'type': 'observed', 'evaluation': {'metrics': {'f1': row['f1']}},
                                   'minPvalue': None, 'maxMissing': 0.} for row in rows]
            class_count = Counter(row['affected'] for row in tuning)
            eligible = min(class_count.get(True, 0), class_count.get(False, 0)) >= 2
            current = calibration(marks(tuning), baseline, raw['rules'], select=eligible)
            validate_calibration(current, marks(holdout), baseline, raw['rules'])
            scores = {}

            def compare(method, cutoff, score, *, field=None):
                if cutoff is None:
                    scores[method] = None
                    return
                report = {key: summarize(rows, lambda row: score(row) >= cutoff)
                          for key, rows in [('tuning', tuning), ('holdout', holdout)]}
                scores[method] = {**report, 'cutoff': cutoff, 'field': field,
                                  'holdoutQualifies': qualifies(report['holdout'])}

            global_psi = lambda row: row['maxPsi']
            compare('default_psi', .2, global_psi)
            candidate = current['families']['psi']['candidate']
            compare('current', candidate['threshold'] if candidate else None, global_psi)
            if not candidate:
                single = current.get('psiPerformance')
                if single:
                    compare('current', single['candidate']['threshold'], lambda row: row['fieldPsi'][single['field']], field=single['field'])
            roc = roc_threshold(tuning, global_psi) if eligible else None
            compare('roc', roc[0] if roc else None, global_psi)
            scores['roc_field'] = None
            if eligible:
                def field_score(field):
                    return lambda row: row['fieldPsi'][field]

                per_field = [(field, roc_threshold(tuning, field_score(field)))
                             for field in sorted(tuning[0]['fieldPsi'])]
                available = [(field, point) for field, point in per_field if point is not None]
                if available:
                    field, (cutoff, _) = max(available, key=lambda pair: pair[1][1])
                    compare('roc_field', cutoff, field_score(field), field=field)
            normal = [row for row in tuning if not row['affected']]
            compare('merlion', merlion_95(normal, global_psi) if len(normal) >= 2 else None, global_psi)
            if len(normal) >= 2:
                thresholds = {field: merlion_95(normal, lambda row: row['fieldPsi'][field])
                              for field in sorted(normal[0]['fieldPsi'])}
                compare('merlion_fields', 0., lambda row: max(row['fieldPsi'][field] - cutoff for field, cutoff in thresholds.items()))
                scores['merlion_fields']['fieldThresholds'] = thresholds
            else:
                scores['merlion_fields'] = None
            estimated_drop = lambda row: reference['f1'] - row['estimatedF1']
            compare('cbpe', IMPACT, estimated_drop)
            scores['cbpe']['mae'] = float(np.mean([abs(row['estimatedF1'] - row['f1']) for row in holdout]))
            scores['combined'] = None
            if eligible:
                # Use only tuning batches below the F1 impact line to scale both signals.
                normal_psi = sorted(global_psi(row) for row in normal)
                normal_drop = sorted(estimated_drop(row) for row in normal)

                def percentile_rank(sorted_values, value):
                    left = np.searchsorted(sorted_values, value, side='left')
                    right = np.searchsorted(sorted_values, value, side='right')
                    return (left + right) / (2 * len(sorted_values))

                def combined_score(row):
                    psi_rank = percentile_rank(normal_psi, global_psi(row))
                    estimated_f1_rank = percentile_rank(normal_drop, estimated_drop(row))
                    return .5 * (psi_rank + estimated_f1_rank)

                cutoff = roc_threshold(tuning, combined_score)
                compare('combined', cutoff[0] if cutoff else None, combined_score)
                result.setdefault('combinedScore', {})[split] = {
                    'weights': [0.5, 0.5], 'normalPsi': normal_psi, 'normalEstimatedF1Drop': normal_drop,
                    'tuning': {row['time']: combined_score(row) for row in tuning},
                    'holdout': {row['time']: combined_score(row) for row in holdout},
                }
            result['splits'][split] = scores
        output_data['datasets'][name] = result
        print(name, len(batches), {split: {method: details['holdout'] if details else None
                                         for method, details in scores.items()}
                                   for split, scores in result['splits'].items()}, flush=True)
    output.write_text(json.dumps(output_data, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['prepare', 'evaluate'])
    parser.add_argument('cache', type=Path)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(args.cache)
    else:
        evaluate(args.cache, OUTPUT / 'monitoring-algorithm-results.json')
