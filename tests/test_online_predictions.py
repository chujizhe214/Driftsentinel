import json

import onnx
import pytest
from fastapi.testclient import TestClient
from onnx import TensorProto as Tensor, helper

from backend import storage
from backend.app import app
from test_api import run


@pytest.fixture
def online_client(tmp_path, monkeypatch):
    origin = 'https://prediction.example.test'
    monkeypatch.setenv('DRIFTSENTINEL_PUBLIC_ORIGIN', origin)
    monkeypatch.setattr(storage, 'DATA_DIR', tmp_path)
    with TestClient(app, base_url=origin, client=('192.0.2.42', 1234)) as client:
        assert client.post('/api/auth/register', json={
            'username': 'Tester', 'password': 'example test password',
        }).status_code == 201
        yield client


def upload(client, route, text):
    response = client.post(route, files={'file': ('sample.csv', text)})
    assert response.is_success, response.text
    return response.json()['id']


def tabular_model(shape):
    inputs = [helper.make_tensor_value_info('signal', Tensor.FLOAT, shape)]
    outputs = [helper.make_tensor_value_info('label', Tensor.INT64, [None, 1]),
               helper.make_tensor_value_info('prob', Tensor.FLOAT, [None, 2])]
    zero = helper.make_tensor('zero', Tensor.FLOAT, [], [0])
    one = helper.make_tensor('one', Tensor.FLOAT, [], [1])
    nodes = [
        helper.make_node('Greater', ['signal', 'zero'], ['boolean']),
        helper.make_node('Cast', ['boolean'], ['label'], to=Tensor.INT64),
        helper.make_node('Sigmoid', ['signal'], ['pos']),
        helper.make_node('Sub', ['one', 'pos'], ['neg']),
        helper.make_node('Concat', ['neg', 'pos'], ['prob'], axis=1),
    ]
    return helper.make_model(helper.make_graph(nodes, 'binary', inputs, outputs, [zero, one]),
                             ir_version=8, opset_imports=[helper.make_opsetid('', 17)])


def upload_onnx(client, model):
    return client.post('/api/models/onnx', files={'file': ('model.onnx', model.SerializeToString())},
                       data={'metadata': json.dumps({'name': 'Tabular model', 'version': '1'})})


def request(reference, current, **kwargs):
    return {'name': 'Batch comparison', 'mode': 'compare', 'dataset_id': reference,
            'current_dataset_id': current, 'label': 'truth', 'current_label': 'truth', **kwargs}


def test_public_onnx_evaluates_both_batches_and_preserves_raw_missingness(online_client):
    client = online_client
    rows = [f'{1 if i % 2 else -1},{i % 2}\n' for i in range(40)]
    reference = upload(client, '/api/datasets?role=reference', 'x,truth\n' + ''.join(rows))
    current = upload(client, '/api/datasets?role=current', 'x,truth\n' + ',0\n' + ''.join(rows[1:]))
    response = upload_onnx(client, tabular_model([None, 1]))
    assert response.status_code == 201, response.text
    item = response.json()
    assert 'path' not in item
    key = item['id']
    mapping = {'inputs': {'signal': ['x']}, 'fill': {'x': '-1'}, 'class_output': 'label',
               'probability_output': 'prob', 'probability_column': 1}
    url = f'/api/models/{key}'
    assert client.put(url + '/onnx-mapping', json={**mapping, 'probability_column': None}).status_code == 422
    assert client.put(url + '/onnx-mapping', json=mapping).is_success
    validated = client.post(url + '/validate', json={'dataset_id': reference})
    assert validated.status_code == 200, validated.text
    assert validated.json()['hasProba'] is True
    report = run(client, request(reference, current, model_id=key))['result']
    assert report['baseline']['metrics']['f1'] == 1
    observed = report['scenarios'][0]
    assert observed['evaluation']['metrics']['auc'] == 1
    assert observed['fields'][0]['missing'] == pytest.approx(1 / 40)
    backup = client.get('/api/workspace/export').content
    assert client.delete(url).status_code == 200
    restored = client.post('/api/workspace/import', files={'file': ('workspace.zip', backup)})
    assert restored.status_code == 200, restored.text
    assert restored.json()['models'] == 1
    restored_model = next(item for item in client.get('/api/models').json() if item['id'] == key)
    assert restored_model['onnxMapping'] == mapping
    assert restored_model['status'] == 'unvalidated'
    assert 'path' not in restored_model
    replayed = run(client, request(reference, current, model_id=key))
    assert replayed['result']['scenarios'][0] == observed


def test_onnx_rejects_non_tabular_input_and_external_weights(online_client):
    client = online_client
    response = upload_onnx(client, tabular_model([None, 1, 1, 1]))
    assert response.status_code == 422, response.text
    assert '表格张量' in response.text or '推理环境' in response.text
    external = tabular_model([None, 1])
    weights = external.graph.initializer[0]
    weights.data_location = Tensor.EXTERNAL
    location = weights.external_data.add()
    location.key, location.value = 'location', 'weights.bin'
    response = upload_onnx(client, external)
    assert response.status_code == 422 and '外部权重' in response.text


def test_public_prediction_csv_aligns_exact_ids_and_checks_input(online_client):
    client = online_client
    ids = ['NA', '1', '001'] + [f'{i:03}' for i in range(2, 39)]
    rows = list(enumerate(ids))
    dataset = lambda name: f'{name},x,truth\n' + ''.join(f'{key},{i},{i % 2}\n' for i, key in rows)
    table = 'key,guess,score\n' + ''.join(f'{key},{i % 2},{i % 2}\n' for i, key in reversed(rows))
    reference = upload(client, '/api/datasets?role=reference', dataset('reference_id'))
    current = upload(client, '/api/datasets?role=current', dataset('observed_id'))
    predictions = upload(client, '/api/predictions', table)
    batch = {'table_id': predictions, 'prediction_id_column': 'key', 'class_column': 'guess'}
    config = {'reference': {**batch, 'data_id_column': 'reference_id', 'probability_column': 'score'},
              'current': {**batch, 'data_id_column': 'observed_id'}}
    payload = request(reference, current, predictions=config)
    experiment = run(client, payload)
    result = experiment['result']
    assert result['predictionSource'] == 'csv'
    assert result['baseline']['metrics']['auc'] == 1
    observed = result['scenarios'][0]
    assert observed['evaluation']['metrics']['f1'] == 1
    assert observed['evaluation']['metrics']['auc'] is None
    assert [field['name'] for field in observed['fields']] == ['x']
    export = client.get(f'/api/experiments/{experiment["id"]}/export?format=json').json()
    assert export['task_type'] == 'binary_classification' and export['prediction_source'] == 'csv'
    without_truth = run(client, {**payload, 'current_label': None})['result']['scenarios'][0]['evaluation']
    assert without_truth['metrics'] is None and without_truth['positiveRate'] == .5
    for edited, message in [
        (table.replace('001,0,0', '1,0,0'), '业务 ID 重复'),
        (table.replace('001,0,0', 'unmatched,0,0'), '无法完整对齐'),
        (table.replace('001,0,0', '001,0,2'), '0–1'),
    ]:
        invalid = upload(client, '/api/predictions', edited)
        response = client.post('/api/experiments', json={**payload, 'predictions': {
            **config, 'reference': {**config['reference'], 'table_id': invalid},
        }})
        assert response.status_code == 422 and message in response.text
    with TestClient(app, base_url='https://prediction.example.test', client=('192.0.2.43', 1234)) as guest:
        assert guest.get('/api/predictions').status_code == 401
        assert guest.post('/api/auth/register', json={
            'username': 'Another', 'password': 'example test password',
        }).status_code == 201
        assert guest.get('/api/predictions').json() == []
        assert guest.delete(f'/api/predictions/{predictions}').status_code == 404
