import json
import sqlite3
import time

from fastapi.testclient import TestClient

from backend import storage
from backend.app import app


ORIGIN = 'https://drift.example.test'
PASSWORD = 'example password for tests'
CSV = 'value,label\n' + ''.join(f'{i},{i % 2}\n' for i in range(60))
DEMO = {
    'name': 'Online demo', 'dataset_id': 'bank-reference', 'model_id': 'bank-logistic-v1',
    'label': 'y', 'samples': 60, 'sweep': False,
    'scenarios': [{'id': 'shift', 'type': 'mean_shift', 'field': 'duration', 'strength': 20}],
}


def test_online_accounts_scope_data_rules_and_experiments(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, 'DATA_DIR', tmp_path)
    monkeypatch.setenv('DRIFTSENTINEL_PUBLIC_ORIGIN', ORIGIN)
    monkeypatch.setenv('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS', '1')

    # Simulate upgrading a database created by the local-only release.
    with sqlite3.connect(tmp_path / 'workspace.db') as previous:
        previous.execute('CREATE TABLE settings (id TEXT PRIMARY KEY, document TEXT NOT NULL)')
        previous.execute('INSERT INTO settings VALUES (?, ?)', ('rules', '{"id":"rules","value":{"warning":0.9}}'))

    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob, TestClient(app, base_url=ORIGIN) as guest:
        assert storage.get('settings', 'rules')['value']['warning'] == 0.9
        assert guest.get('/api/auth/session').json() == {'mode': 'online', 'account': None}
        assert guest.get('/api/rules').json()['warning'] == 0.2
        assert [row['id'] for row in guest.get('/api/datasets').json()] == ['bank-reference']
        assert guest.post('/api/datasets', files={'file': ('demo.csv', CSV)}).status_code == 401
        assert guest.post('/api/workspace/import', files={'file': ('workspace.zip', b'')}).status_code == 401
        assert guest.put('/api/rules', json={'warning': 0.25}).status_code == 401

        result = guest.post('/api/experiments', json=DEMO)
        assert result.status_code == 202, result.text
        guest_experiment = result.json()['id']
        assert bob.get(f'/api/experiments/{guest_experiment}').status_code == 404
        assert guest.get(f'/api/experiments/{guest_experiment}').status_code == 200

        for client, username in ((alice, 'Alice'), (bob, 'Bob')):
            registration = client.post('/api/auth/register', json={'username': username, 'password': PASSWORD})
            assert registration.status_code == 201, registration.text
            assert '__Host-ds_account=' in registration.headers['set-cookie']
            assert 'HttpOnly' in registration.headers['set-cookie'] and 'Secure' in registration.headers['set-cookie']
            assert client.get('/api/auth/session').json()['account']['username'] == username

        assert alice.post('/api/auth/register', json={'username': 'ALICE', 'password': PASSWORD}).status_code == 409
        assert alice.post('/api/models/joblib').status_code == 403
        assert alice.patch('/api/datasets/bank-reference', json={'name': 'renamed'}).status_code == 409
        denied = alice.put('/api/rules', json={'warning': 0.25}, headers={'Origin': 'https://elsewhere.example'})
        assert denied.status_code == 403
        assert alice.put('/api/rules', json={'warning': 0.25}).status_code == 200
        assert bob.get('/api/rules').json()['warning'] == 0.2

        uploaded = alice.post('/api/datasets?role=reference', files={'file': ('alice.csv', CSV)})
        assert uploaded.status_code == 200, uploaded.text
        dataset = uploaded.json()['id']
        assert dataset not in [row['id'] for row in bob.get('/api/datasets').json()]
        assert bob.get(f'/api/datasets/{dataset}/csv').status_code == 404
        assert bob.patch(f'/api/datasets/{dataset}', json={'name': 'renamed'}).status_code == 404
        assert bob.delete(f'/api/datasets/{dataset}').status_code == 404
        assert alice.get(f'/api/datasets/{dataset}/csv').status_code == 200
        assert bob.get('/api/datasets').headers['cache-control'] == 'no-store'

        backup = alice.get('/api/workspace/export').content
        assert alice.delete(f'/api/datasets/{dataset}').is_success
        restored = alice.post('/api/workspace/import', files={'file': ('workspace.zip', backup)})
        assert restored.status_code == 200, restored.text
        assert restored.json()['datasets'] == 1
        assert bob.get(f'/api/datasets/{dataset}/csv').status_code == 404

        private_run = {**DEMO, 'dataset_id': dataset, 'model_id': None, 'label': 'label',
                       'scenarios': [{**DEMO['scenarios'][0], 'field': 'value'}]}
        assert bob.post('/api/experiments', json=private_run).status_code == 404
        started = alice.post('/api/experiments', json=private_run)
        assert started.status_code == 202, started.text
        key = started.json()['id']
        for _ in range(200):
            experiment = alice.get(f'/api/experiments/{key}').json()
            if experiment['status'] not in ('queued', 'running'):
                break
            time.sleep(0.05)
        assert experiment['status'] == 'completed', experiment
        assert bob.get('/api/experiments').json() == []
        assert bob.post(f'/api/experiments/{key}/cancel').status_code == 404
        assert bob.delete(f'/api/experiments/{key}').status_code == 404
        assert bob.get(f'/api/experiments/{key}/export?format=json').status_code == 404
        assert alice.get(f'/api/experiments/{key}/export?format=json').status_code == 200

        cookie = alice.cookies.get('__Host-ds_account')
        assert alice.post('/api/auth/logout').status_code == 200
        assert alice.get(f'/api/experiments/{key}').status_code == 404
        assert alice.get('/api/auth/session', headers={'Cookie': f'__Host-ds_account={cookie}'}).json()['account'] is None
        assert alice.post('/api/auth/login', json={'username': 'alice', 'password': 'incorrect'}).status_code == 401
        assert alice.post('/api/auth/login', json={'username': 'alice', 'password': PASSWORD}).status_code == 200
        assert alice.get(f'/api/experiments/{key}').json()['status'] == 'completed'


def test_local_account_model_upload_is_scoped_and_used_for_comparison(tmp_path, monkeypatch):
    import pandas as pd
    from joblib import dump
    from sklearn.linear_model import LogisticRegression

    origin = 'http://127.0.0.1:8000'
    monkeypatch.setattr(storage, 'DATA_DIR', tmp_path)
    monkeypatch.setenv('DRIFTSENTINEL_PUBLIC_ORIGIN', origin)
    monkeypatch.setenv('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS', '1')
    columns = pd.DataFrame({'value': range(60)})
    model_file = tmp_path / 'classifier.joblib'
    dump(LogisticRegression().fit(columns, (columns['value'] > 29).astype(int)), model_file)
    metadata = json.dumps({'name': 'Account classifier', 'version': '1', 'consent': True})
    upload = {'files': {'file': (model_file.name, model_file.read_bytes())}, 'data': {'metadata': metadata}}

    with TestClient(app, base_url=origin, client=('127.0.0.1', 50000)) as user:
        assert user.get('/api/health').json()['joblibUpload']
        assert user.post('/api/models/joblib', **upload).status_code == 401
        registration = user.post('/api/auth/register', json={'username': 'ModelOwner', 'password': PASSWORD})
        assert registration.status_code == 201
        assert user.post('/api/models', json={'path': 'adapter.py'}).status_code == 403
        uploaded = user.post('/api/models/joblib', **upload)
        assert uploaded.status_code == 200, uploaded.text
        assert 'path' not in uploaded.json()
        key = uploaded.json()['id']

        datasets = [
            user.post(f'/api/datasets?role={role}', files={'file': (f'{role}.csv', CSV)}).json()['id']
            for role in ('reference', 'current')
        ]
        validate = {'dataset_id': datasets[0]}
        checked = user.post(f'/api/models/{key}/validate', json=validate)
        assert checked.status_code == 200, checked.text
        assert checked.json()['status'] == 'ready'
        run = {**DEMO, 'mode': 'compare', 'model_id': key, 'dataset_id': datasets[0],
               'current_dataset_id': datasets[1], 'label': 'label', 'current_label': 'label'}
        started = user.post('/api/experiments', json=run)
        assert started.status_code == 202, started.text
        for _ in range(200):
            experiment = user.get(f"/api/experiments/{started.json()['id']}").json()
            if experiment['status'] not in ('queued', 'running'):
                break
            time.sleep(0.05)
        assert experiment['status'] == 'completed', experiment
        assert experiment['result']['scenarios'][0]['evaluation']['metrics']['f1'] is not None

        with TestClient(app, base_url=origin, client=('127.0.0.1', 50001)) as other:
            assert other.post('/api/auth/register', json={'username': 'ModelOther', 'password': PASSWORD}).status_code == 201
            assert key not in [model['id'] for model in other.get('/api/models').json()]
            assert other.post(f'/api/models/{key}/validate', json=validate).status_code == 404
            assert other.delete(f'/api/models/{key}').status_code == 404

        monkeypatch.delenv('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS')
        assert key not in [model['id'] for model in user.get('/api/models').json()]
        assert user.post('/api/experiments', json=run).status_code == 404
        monkeypatch.setenv('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS', '1')
        assert user.delete(f'/api/models/{key}').status_code == 200
        assert key not in [model['id'] for model in user.get('/api/models').json()]
