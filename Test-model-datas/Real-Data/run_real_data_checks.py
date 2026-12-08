"""Prepare public datasets, train two models, and check the actual comparison API."""

import hashlib
import json
import os
import secrets
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import joblib
import numpy as np
import pandas as pd
import sklearn
from fastapi.testclient import TestClient
from scipy.stats import false_discovery_control
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, f1_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler


OUTPUT = Path(__file__).resolve().parent
REPO = OUTPUT.parents[1]
CACHE = REPO / 'test-workspace' / 'real-data-source'
SOURCES = {
    'flights.csv': (
        'https://raw.githubusercontent.com/vincentarelbundock/Rdatasets/master/csv/nycflights13/flights.csv',
        'b791a2590c9167aa0bd3cb45af3f64101180878cf088c183eae4011e3a654f42',
    ),
    'penguins.csv': (
        'https://raw.githubusercontent.com/allisonhorst/palmerpenguins/8957207b78d6ccd1b4654a9dd9c9041b657478ab/inst/extdata/penguins.csv',
        'f204db2c753b0937caac3cb35258562c14f073e4bbc76be24b4c51ce22767a93',
    ),
}


def source_csv(name):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / name
    url, checksum = SOURCES[name]
    if not path.exists():
        response = httpx.get(url, timeout=90, follow_redirects=True)
        response.raise_for_status()
        path.write_bytes(response.content)
    if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
        raise ValueError(f'Source checksum mismatch: {path}')
    return pd.read_csv(path)


def flight_batches():
    source = source_csv('flights.csv')
    eligible = source.dropna(subset=['arr_delay']).copy()
    date = pd.to_datetime(eligible[['year', 'month', 'day']])
    features = eligible[['carrier', 'origin', 'dest', 'distance']].copy()
    features['weekday'] = date.dt.day_name()
    for name in ('sched_dep_time', 'sched_arr_time'):
        hhmm = eligible[name]
        features[f'{name}_minutes'] = (hhmm // 100 * 60 + hhmm % 100) % (24 * 60)
    label = 'arrived_15min_late'
    features[label] = (eligible.arr_delay >= 15).astype(int)
    months = {f'2013-{month:02d}': features.loc[eligible.month == month] for month in range(7, 13)}
    train = features.loc[eligible.month <= 6]
    return train, months, label, len(source), len(eligible)


def penguin_batches():
    source = source_csv('penguins.csv')
    features = source[['bill_length_mm', 'bill_depth_mm', 'flipper_length_mm', 'body_mass_g']].copy()
    label = 'is_adelie'
    features[label] = (source.species == 'Adelie').astype(int)
    years = {str(year): features.loc[source.year == year] for year in range(2008, 2010)}
    return features.loc[source.year == 2007], years, label, len(source), len(source)


def train_model(train, label):
    inputs = train.drop(columns=label)
    numeric = inputs.select_dtypes(include='number').columns.tolist()
    categorical = inputs.select_dtypes(exclude='number').columns.tolist()
    preprocess = ColumnTransformer([
        ('number', make_pipeline(SimpleImputer(strategy='median'), StandardScaler()), numeric),
        ('category', make_pipeline(SimpleImputer(strategy='most_frequent'),
                                   OneHotEncoder(handle_unknown='ignore', min_frequency=15)), categorical),
    ])
    pipeline = make_pipeline(preprocess, LogisticRegression(class_weight='balanced', max_iter=1000, random_state=42))
    return pipeline.fit(inputs, train[label])


def checked(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f'{response.request.method} {response.request.url.path}: {response.status_code} {response.text[:1000]}')
    return response.json()


def submit(client, **payload):
    item = checked(client.post('/api/experiments', json=payload), 202)
    path = '/api/experiments/' + item['id']
    for _ in range(1200):
        completed = checked(client.get(path))
        if completed['status'] == 'completed':
            return path, completed
        if completed['status'] in ('cancelled', 'failed'):
            raise RuntimeError(f'{payload["name"]}: {completed["error"]}')
        time.sleep(.1)
    raise RuntimeError(f'Timed out waiting for {payload["name"]}')


def assert_metrics(outcome, frame, label, model):
    features = frame.drop(columns=label)
    expected_class = model.predict(features)
    expected_probability = model.predict_proba(features)[:, 1]
    metrics = outcome['metrics']
    assert metrics['confusion'] == confusion_matrix(frame[label], expected_class).tolist()
    assert np.isclose(metrics['f1'], f1_score(frame[label], expected_class))
    assert np.isclose(metrics['auc'], roc_auc_score(frame[label], expected_probability))


def compare_checks(result, reference, current, label, model, rules):
    assert result['mode'] == 'compare' and not result['calibration']['available']
    assert (result['rows'], result['currentRows']) == (len(reference), len(current))
    assert not result['ignoredFields']
    scenario, = result['scenarios']
    assert scenario['type'] == 'observed'
    assert {field['name'] for field in scenario['fields']} == set(reference.columns) - {label}
    assert_metrics(result['baseline'], reference, label, model)
    assert_metrics(scenario['evaluation'], current, label, model)
    assert np.isclose(scenario['f1Drop'], result['baseline']['metrics']['f1'] - scenario['evaluation']['metrics']['f1'])
    assert scenario['impacted'] == (scenario['f1Drop'] >= rules['impact'])
    tested = [f for f in scenario['fields'] if f['pvalue'] is not None]
    np.testing.assert_allclose([f['adjustedPvalue'] for f in tested],
                               false_discovery_control([f['pvalue'] for f in tested], method='bh'))
    for field in scenario['fields']:
        col = field['name']
        assert np.isclose(field['referenceMissing'], reference[col].isna().mean())
        assert np.isclose(field['missing'], current[col].isna().mean())
        pvalue = field['adjustedPvalue']
        expected = 'stable'
        if field['psi'] >= rules['warning'] or field['missing'] > rules['missing'] or (pvalue is not None and pvalue < rules['pvalue']):
            expected = 'warning'
        if field['psi'] >= rules['critical']:
            expected = 'critical'
        assert field['risk'] == expected, field


def run_case(client, rules, slug, builder):
    train, batches, label, original_count, eligible_count = builder()
    ref_period, *current_periods = batches
    root = OUTPUT / slug
    for folder in ('model', 'datas', 'reports'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    model = train_model(train, label)
    model_path = root / 'model' / f'{slug}.joblib'
    joblib.dump(model, model_path, compress=3)
    with model_path.open('rb') as f:
        registered = checked(client.post('/api/models/joblib', files={'file': (model_path.name, f)},
                                        data={'metadata': json.dumps({'name': slug, 'version': 'v1', 'consent': True})}))

    data_ids = {}
    for period, frame in batches.items():
        role = 'reference' if period == ref_period else 'current'
        path = root / 'datas' / f'{role}_{period}.csv'
        frame.to_csv(path, index=False)
        with path.open('rb') as f:
            record = checked(client.post('/api/datasets', params={'role': role}, files={'file': (path.name, f, 'text/csv')}))
        assert record['profile']['rows'] == len(frame)
        if record['label'] != label:
            record = checked(client.patch('/api/datasets/' + record['id'], json={'label': label}))
        assert record['label'] == label and record['role'] == role
        data_ids[period] = record['id']

    validated = checked(client.post(f'/api/models/{registered["id"]}/validate', json={'dataset_id': data_ids[ref_period]}))
    assert validated['status'] == 'ready' and validated['hasProba'] and validated['lastValidation']['ok']
    spec = dict(dataset_id=data_ids[ref_period], model_id=registered['id'], label=label, rules=rules)
    summary = {'sourceRows': original_count, 'eligibleRows': eligible_count, 'trainRows': len(train),
               'label': label, 'referencePeriod': ref_period, 'validation': validated['lastValidation'],
               'runtime': validated['runtime'], 'comparisons': {}}

    for period in current_periods:
        path, item = submit(client, name=f'{slug} {ref_period} vs {period}', mode='compare',
                            current_dataset_id=data_ids[period], current_label=label, **spec)
        result = item['result']
        compare_checks(result, batches[ref_period], batches[period], label, model, rules)
        report = client.get(path + '/export', params={'format': 'report'})
        report.raise_for_status()
        (root / 'reports' / f'{period}.md').write_text(report.text, encoding='utf-8')
        (root / 'reports' / f'{period}.json').write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding='utf-8')
        scenario = result['scenarios'][0]
        summary['comparisons'][period] = {
            'rows': [result['rows'], result['currentRows']],
            'f1': [result['baseline']['metrics']['f1'], scenario['evaluation']['metrics']['f1']],
            'auc': [result['baseline']['metrics']['auc'], scenario['evaluation']['metrics']['auc']],
            'actualPositiveRate': [float(batches[ref_period][label].mean()), float(batches[period][label].mean())],
            'f1Drop': scenario['f1Drop'], 'impacted': scenario['impacted'], 'warnings': result['warnings'],
            'alerts': {name: list(fields) for name, fields in {
                'psi': (f['name'] for f in scenario['fields'] if f['psi'] >= rules['warning']),
                'pvalue': (f['name'] for f in scenario['fields'] if f['adjustedPvalue'] is not None and f['adjustedPvalue'] < rules['pvalue']),
                'missing': (f['name'] for f in scenario['fields'] if f['missing'] > rules['missing']),
            }.items()},
            'topField': scenario['fields'][0], 'duration': result['duration'],
        }
        print(slug, period, summary['comparisons'][period]['f1'], flush=True)

    if slug == 'nyc-flights-delay':
        # Run calibration on July only. August through December play no role in threshold selection.
        configs = [('mean_shift', 'sched_dep_time_minutes', 20, None),
                   ('variance', 'distance', 30, None),
                   ('categorical', 'carrier', 40, batches[ref_period].carrier.mode().iloc[0]),
                   ('missing', 'distance', 20, None),
                   ('missing', 'sched_dep_time_minutes', 30, None)]
        scenarios = [{'id': str(i), 'type': kind, 'field': field, 'strength': strength, 'category': category}
                     for i, (kind, field, strength, category) in enumerate(configs)]
        _, stress = submit(client, name='NYC flights July stress calibration', seed=42, samples=3000,
                           sweep=True, combine=True, scenarios=scenarios, **spec)
        assert stress['result']['calibration']['available']
        (root / 'reports' / 'july-calibration.json').write_text(json.dumps(stress, ensure_ascii=False, indent=2), encoding='utf-8')
        summary['calibration'] = stress['result']['calibration']
        print(slug, 'July calibration', {family: value['best'] for family, value in summary['calibration']['families'].items()}, flush=True)
    return summary


def main():
    sys.path.insert(0, str(REPO))
    origin = 'http://127.0.0.1:8010'
    with TemporaryDirectory(prefix='driftsentinel-real-data-') as workspace:
        os.environ.update(DRIFTSENTINEL_DATA_DIR=workspace, DRIFTSENTINEL_PUBLIC_ORIGIN=origin,
                          DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS='1')
        from backend.app import app

        with TestClient(app, base_url=origin, client=('127.0.0.1', 50000)) as client:
            assert checked(client.get('/api/health'))['joblibUpload']
            checked(client.post('/api/auth/register', json={'username': 'real_data_check', 'password': secrets.token_urlsafe(18)}), 201)
            rules = checked(client.get('/api/rules'))
            outcome = {'python': sys.version.split()[0], 'sklearn': sklearn.__version__, 'rules': rules,
                       'nyc-flights-delay': run_case(client, rules, 'nyc-flights-delay', flight_batches),
                       'palmer-penguins': run_case(client, rules, 'palmer-penguins', penguin_batches)}
            assert checked(client.get('/api/rules')) == rules
    (OUTPUT / 'results.json').write_text(json.dumps(outcome, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
