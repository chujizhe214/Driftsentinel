"""Backtest the built-in Bank Marketing model on monthly UCI campaign batches."""

import json
import os
import sys
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx
import pandas as pd
from fastapi.testclient import TestClient
from sklearn.metrics import f1_score
from sklearn.model_selection import train_test_split

from run_real_data_checks import CACHE, OUTPUT, REPO, checked, submit


SOURCE = 'https://archive.ics.uci.edu/static/public/222/bank+marketing.zip'


def load_batches():
    path = CACHE / 'bank-uci.zip'
    if not path.exists():
        data = httpx.get(SOURCE, timeout=60, follow_redirects=True).raise_for_status().content
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with ZipFile(path) as archive:
        with ZipFile(BytesIO(archive.read('bank.zip'))) as bank:
            full = pd.read_csv(BytesIO(bank.read('bank-full.csv')), sep=';')
            sample = pd.read_csv(BytesIO(bank.read('bank.csv')), sep=';')
    month_number = dict(zip('jan feb mar apr may jun jul aug sep oct nov dec'.split(), range(1, 13)))
    month = full.month.map(month_number)
    year = 2008 + month.lt(month.shift()).cumsum()
    periods = pd.to_datetime({'year': year, 'month': month, 'day': full.day}).dt.to_period('M')
    assert periods.is_monotonic_increasing and str(periods.iloc[-1]) == '2010-11'
    demo_overlap = pd.MultiIndex.from_frame(full).isin(pd.MultiIndex.from_frame(sample))
    assert demo_overlap.sum() == len(sample)
    _, expected_reference = train_test_split(sample, test_size=.30, random_state=42, stratify=sample.y)
    reference = pd.read_csv(REPO / 'public/demo/bank_reference.csv')
    pd.testing.assert_frame_equal(expected_reference.reset_index(drop=True), reference)
    return reference, full.loc[~demo_overlap].groupby(periods), len(full), int(demo_overlap.sum())


def threshold_counts(batches, threshold):
    affected = [batch for batch in batches if batch['affected']]
    other = [batch for batch in batches if not batch['affected']]
    return {'threshold': threshold, 'hits': sum(b['maxPsi'] >= threshold for b in affected),
            'affected': len(affected), 'extraAlerts': sum(b['maxPsi'] >= threshold for b in other),
            'other': len(other)}


def run_backtest(client, reference, monthly):
    from backend.analytics import load_predictor

    rules = checked(client.get('/api/rules'))
    model = next(item for item in checked(client.get('/api/models')) if item['id'] == 'bank-logistic-v1')
    predict = load_predictor({**model, 'path': str(REPO / 'public/demo/model.json')})
    base_f1 = f1_score(reference.y, predict(reference.drop(columns='y'))[0], pos_label='yes')
    accepted, excluded, ids = [], [], []
    for period, frame in monthly:
        period = str(period)
        if len(frame) < rules['min_samples'] or frame.y.nunique() != 2:
            excluded.append({'period': period, 'rows': len(frame)})
            continue
        dataset = checked(client.post('/api/datasets', params={'role': 'current'},
                                     files={'file': (f'bank-{period}.csv', frame.to_csv(index=False), 'text/csv')}))
        _, experiment = submit(client, name=f'Bank Marketing {period}', mode='compare', dataset_id='bank-reference',
                               current_dataset_id=dataset['id'], model_id=model['id'], label='y', current_label='y')
        result = experiment['result']
        observed, = result['scenarios']
        f1 = f1_score(frame.y, predict(frame.drop(columns='y'))[0], pos_label='yes')
        delta = base_f1 - f1
        assert abs(observed['f1Drop'] - delta) < 1e-12
        assert abs(result['baseline']['metrics']['f1'] - base_f1) < 1e-12
        assert observed['impacted'] == (delta >= rules['impact'])
        assert result['currentRows'] == len(frame)
        fields = observed['fields']
        assert observed['maxPsi'] == max(field['psi'] for field in fields)
        accepted.append({'period': period, 'rows': len(frame), 'f1': f1, 'f1Drop': delta,
                         'affected': observed['impacted'], 'maxPsi': observed['maxPsi'],
                         'topField': fields[0]['name'], 'fields': {field['name']: field['psi'] for field in fields}})
        ids.append(experiment['id'])
        print(period, len(frame), round(delta * 100, 2), round(observed['maxPsi'], 3), fields[0]['name'], flush=True)
    path = f'/api/experiments/{ids[0]}/calibration-batches'
    assert {batch['id'] for batch in checked(client.get(path))} == set(ids)
    calibration = checked(client.post(path, json={'experiment_ids': ids}))
    groups = {affected: [batch for batch in accepted if batch['affected'] == affected] for affected in (True, False)}
    tuning, validation = [], []
    for group in groups.values():
        midpoint = (len(group) + 1) // 2
        tuning.extend(group[:midpoint])
        validation.extend(group[midpoint:])
    assert calibration['screening']['affectedBatches'] == len(groups[True])
    assert calibration['screening']['otherBatches'] == len(groups[False])
    for row in calibration['families']['psi']['rows']:
        actual = threshold_counts(tuning, row['threshold'])
        assert (row['tp'], row['tp'] + row['fn'], row['fp'], row['fp'] + row['tn']) == (
            actual['hits'], actual['affected'], actual['extraAlerts'], actual['other'])
    return {'referenceRows': len(reference), 'referenceF1': base_f1, 'rules': rules, 'batches': accepted,
            'excluded': excluded, 'calibration': calibration['families']['psi'],
            'psiPerformance': calibration.get('psiPerformance'),
            'scan': {name: [threshold_counts(batches, row['threshold']) for row in calibration['families']['psi']['rows']]
                     for name, batches in [('all', accepted), ('tuning', tuning), ('validation', validation)]}}


def main():
    reference, monthly, source_rows, excluded_demo = load_batches()
    sys.path.insert(0, str(REPO))
    with TemporaryDirectory(prefix='driftsentinel-bank-monthly-') as directory:
        os.environ['DRIFTSENTINEL_DATA_DIR'] = directory
        os.environ.pop('DRIFTSENTINEL_PUBLIC_ORIGIN', None)
        from backend.app import app

        with TestClient(app) as client:
            outcome = run_backtest(client, reference, monthly)
    path = OUTPUT / 'bank-monthly-psi-results.json'
    path.write_text(json.dumps({'source': SOURCE, 'sourceRows': source_rows, 'excludedDemoRows': excluded_demo,
                                **outcome}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(path)


if __name__ == '__main__':
    main()
