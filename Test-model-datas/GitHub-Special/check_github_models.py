"""Prepare GitHub fixtures and exercise the local and public-mode APIs."""

import hashlib
import json
import os
import sys
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import joblib
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from sklearn.datasets import load_svmlight_files
from sklearn.linear_model import Ridge
from sklearn.metrics import f1_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier


ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
RAW = 'https://raw.githubusercontent.com'
MNIST = 'https://media.githubusercontent.com/media/onnx/models/main/validated/vision/classification/mnist/model'
SOURCES = {
    'agaricus.train': f'{RAW}/dmlc/xgboost/master/demo/data/agaricus.txt.train',
    'agaricus.test': f'{RAW}/dmlc/xgboost/master/demo/data/agaricus.txt.test',
    'titanic.csv': f'{RAW}/datasciencedojo/datasets/master/titanic.csv',
    'wine.csv': f'{RAW}/scikit-learn/scikit-learn/main/sklearn/datasets/data/wine_data.csv',
    'diabetes_data.gz': f'{RAW}/scikit-learn/scikit-learn/main/sklearn/datasets/data/diabetes_data_raw.csv.gz',
    'diabetes_target.gz': f'{RAW}/scikit-learn/scikit-learn/main/sklearn/datasets/data/diabetes_target.csv.gz',
    'mnist-12.onnx': f'{MNIST}/mnist-12.onnx',
    'mnist-12.tar.gz': f'{MNIST}/mnist-12.tar.gz',
}


def download():
    cache = REPO / 'test-workspace/github-special-source'
    cache.mkdir(parents=True, exist_ok=True)

    def fetch(item):
        name, url = item
        path = cache / name
        if not path.exists():
            content = httpx.get(url, timeout=60, follow_redirects=True).raise_for_status().content
            path.write_bytes(content)
        return name, path

    with ThreadPoolExecutor() as pool:
        return dict(pool.map(fetch, SOURCES.items()))


def setup(name):
    root = ROOT / name
    for folder in ('datas', 'model'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    return root


def export_batches(root, reference, current, prep=None):
    if prep is not None:
        reference, current = prep(reference), prep(current)
    paths = root / 'datas/baseline.csv', root / 'datas/current.csv'
    reference.to_csv(paths[0], index=False)
    current.to_csv(paths[1], index=False)
    return paths


def xgboost_case(source):
    from xgboost import Booster, DMatrix, XGBClassifier

    root = setup('01_xgboost_sparse')
    x_train, y_train, x_test, y_test = load_svmlight_files([str(source['agaricus.train']), str(source['agaricus.test'])])
    names = [f'indicator_{index:03}' for index in range(x_train.shape[1])]
    train = pd.DataFrame(x_train.toarray(), columns=names)
    test = pd.DataFrame(x_test.toarray(), columns=names).assign(target=y_test.astype(int))
    reference, current = train_test_split(test, train_size=800, random_state=42, stratify=test.target)
    paths = export_batches(root, reference, current)
    model = XGBClassifier(n_estimators=35, max_depth=4, n_jobs=1, random_state=42)
    model.fit(train, y_train.astype(int))
    joblib.dump(model, root / 'model/model.joblib')
    model.get_booster().save_model(root / 'model/model.ubj')
    adapter = root / 'model/model_adapter.py'
    adapter.write_text('''from pathlib import Path

from xgboost import Booster, DMatrix

model = Booster()
model.load_model(Path(__file__).with_name('model.ubj'))


def predict_proba(frame):
    return model.predict(DMatrix(frame.loc[:, model.feature_names]))


def predict(frame):
    return (predict_proba(frame) > 0.5).astype(int)
''', encoding='utf-8')
    # Independently check predictions from the upstream native loader and sklearn wrapper.
    original = Booster()
    original.load_model(root / 'model/model.ubj')
    np.testing.assert_allclose(model.predict_proba(current[names])[:, 1],
                               original.predict(DMatrix(current[names])), rtol=1e-6)
    return root, paths, (reference, current), model


def titanic_case(source):
    from catboost import CatBoostClassifier

    root = setup('02_catboost_mixed')
    columns = ['Age', 'Fare', 'Pclass', 'Sex', 'Embarked', 'Cabin', 'Survived']
    categories = ['Sex', 'Embarked', 'Cabin']
    frame = pd.read_csv(source['titanic.csv'])[columns]
    train, held = train_test_split(frame, test_size=.45, random_state=42, stratify=frame.Survived)
    reference, current = train_test_split(held, test_size=.5, random_state=42, stratify=held.Survived)

    def fill_categories(rows):
        return rows.assign(**{column: rows[column].fillna('__missing__') for column in categories})

    paths = export_batches(root, reference, current)
    prepared_paths = (root / 'datas/baseline_prepared.csv', root / 'datas/current_prepared.csv')
    for rows, path in zip((reference, current), prepared_paths):
        fill_categories(rows).to_csv(path, index=False)
    model = CatBoostClassifier(iterations=50, depth=4, thread_count=1, random_seed=42, verbose=False,
                               allow_writing_files=False, cat_features=categories)
    training = fill_categories(train)
    model.fit(training.drop(columns='Survived'), training.Survived)
    joblib.dump(model, root / 'model/model.joblib')
    model.save_model(str(root / 'model/model.cbm'))
    adapter = root / 'model/model_adapter.py'
    adapter.write_text('''from pathlib import Path

from catboost import CatBoostClassifier

model = CatBoostClassifier().load_model(str(Path(__file__).with_name('model.cbm')))


def model_input(frame):
    features = frame.loc[:, model.feature_names_].copy()
    for name in ('Sex', 'Embarked', 'Cabin'):
        features[name] = features[name].fillna('__missing__').astype(str)
    return features


def predict(frame):
    return model.predict(model_input(frame), thread_count=1)


def predict_proba(frame):
    return model.predict_proba(model_input(frame), thread_count=1)
''', encoding='utf-8')
    return root, paths, prepared_paths, (reference, current), fill_categories, model


def sklearn_cases(source):
    names = ('alcohol,malic_acid,ash,alcalinity,magnesium,total_phenols,flavanoids,nonflavanoid_phenols,'
             'proanthocyanins,color_intensity,hue,diluted_wine,proline,target').split(',')
    wine = pd.read_csv(source['wine.csv'], skiprows=1, names=names)
    diabetes = pd.read_csv(source['diabetes_data.gz'], sep=r'\s+', header=None).add_prefix('feature_')
    diabetes['target'] = pd.read_csv(source['diabetes_target.gz'], header=None)[0]
    for name, frame, model in (
        ('03_sklearn_wine_multiclass', wine, DecisionTreeClassifier(max_depth=4, random_state=42)),
        ('04_sklearn_diabetes_regression', diabetes, Ridge()),
    ):
        shuffled = frame.sample(frac=1, random_state=42)
        train_end, reference_end = len(frame) // 2, 3 * len(frame) // 4
        train = shuffled.iloc[:train_end]
        reference = shuffled.iloc[train_end:reference_end]
        current = shuffled.iloc[reference_end:]
        root = setup(name)
        model.fit(train.drop(columns='target'), train.target)
        joblib.dump(model, root / 'model/model.joblib')
        yield root, export_batches(root, reference, current), frame.target.nunique()


def onnx_case(source):
    import onnx
    import onnxruntime as ort

    root = setup('05_onnx_mnist_image')
    path = root / 'model/mnist-12.onnx'
    path.write_bytes(source['mnist-12.onnx'].read_bytes())
    dataset = root / 'datas/mnist-12.tar.gz'
    dataset.write_bytes(source['mnist-12.tar.gz'].read_bytes())
    with tarfile.open(dataset) as archive:
        members = archive.getnames()
        get_tensor = lambda name: onnx.numpy_helper.to_array(onnx.TensorProto.FromString(archive.extractfile(name).read()))
        sample = get_tensor(next(name for name in members if name.endswith('/input_0.pb')))
        expected = get_tensor(next(name for name in members if name.endswith('/output_0.pb')))
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
    actual, = session.run(None, {session.get_inputs()[0].name: sample})
    np.testing.assert_allclose(actual, expected, rtol=1e-4, atol=1e-4)
    image_csv = root / 'datas/image_pixels_784_columns.csv'
    # Repeated upstream image, only for testing the CSV column limit.
    pd.DataFrame(np.repeat(sample.reshape(1, 784), 30, axis=0), columns=[f'pixel_{i}' for i in range(784)]).to_csv(image_csv, index=False)
    return path, image_csv, list(sample.shape), list(actual.shape)


def response_data(response, status=200):
    assert response.status_code == status, (response.request.method, str(response.request.url), response.status_code, response.text[:500])
    return response.json()


def attach(client, model_path, positive='1', negative='0', status=200):
    data = {'name': model_path.parent.parent.name, 'version': '1', 'consent': True,
            'positive_class': positive, 'negative_class': negative}
    if model_path.suffix == '.py':
        return response_data(client.post('/api/models', json={**data, 'path': str(model_path)}), status)
    with model_path.open('rb') as model:
        return response_data(client.post('/api/models/joblib', files={'file': (model_path.name, model)},
                                         data={'metadata': json.dumps(data)}), status)


def upload(client, csv_path, label, role, status=200):
    with csv_path.open('rb') as data:
        upload_response = client.post('/api/datasets', params={'role': role}, files={'file': (csv_path.name, data, 'text/csv')})
    item = response_data(upload_response, status)
    if status == 200 and item['label'] != label:
        return response_data(client.patch('/api/datasets/' + item['id'], json={'label': label}))
    return item


def validate(client, model, reference, status=200):
    return response_data(client.post(f'/api/models/{model["id"]}/validate', json={'dataset_id': reference['id']}), status)


def compare(client, model, files, label, native, data, positive=1):
    reference = upload(client, files[0], label, 'reference')
    current = upload(client, files[1], label, 'current')
    model_record = validate(client, model, reference)
    prepared = response_data(client.post('/api/experiments', json={
        'name': model['name'], 'mode': 'compare', 'dataset_id': reference['id'], 'current_dataset_id': current['id'],
        'model_id': model['id'], 'label': label, 'current_label': label,
    }), 202)
    path = '/api/experiments/' + prepared['id']
    for _ in range(800):
        item = response_data(client.get(path))
        if item['status'] in ('completed', 'failed', 'cancelled'):
            break
        time.sleep(.1)
    assert item['status'] == 'completed', item.get('error')
    result = item['result']
    scenario, = result['scenarios']
    assert scenario['type'] == 'observed' and not result['calibration']['available']
    native_checks = []
    for frame, evaluation in zip(data, (result['baseline'], scenario['evaluation'])):
        count = len(frame)
        classes = native.predict(frame.drop(columns=label))
        probabilities = native.predict_proba(frame.drop(columns=label))[:, list(native.classes_).index(positive)]
        metrics = evaluation['metrics']
        expected_f1 = f1_score(frame[label], classes, pos_label=positive)
        expected_auc = roc_auc_score(frame[label].eq(positive), probabilities)
        np.testing.assert_allclose([metrics['f1'], metrics['auc']], [expected_f1, expected_auc], atol=1e-10)
        native_checks.append({'rows': count, 'f1': metrics['f1'], 'auc': metrics['auc']})
    assert (result['rows'], result['currentRows']) == tuple(len(frame) for frame in data)
    return {'status': 'completed', 'fields': result['fields'], 'groups': native_checks, 'runtime': model_record['runtime']}


def main():
    from importlib.metadata import version

    sys.path.insert(0, str(REPO))
    source = download()
    xgb, xgb_paths, xgb_rows, xgb_native = xgboost_case(source)
    cat, cat_raw, cat_prepared, cat_rows, prep_cat, cat_native = titanic_case(source)
    category_rows = tuple(prep_cat(rows) for rows in cat_rows)
    wine, diabetes = sklearn_cases(source)
    onnx, image, image_shape, output_shape = onnx_case(source)

    results = {}
    with TemporaryDirectory(prefix='driftsentinel-github-special-') as workspace:
        os.environ['DRIFTSENTINEL_DATA_DIR'] = workspace
        os.environ.pop('DRIFTSENTINEL_PUBLIC_ORIGIN', None)
        from backend.app import app

        with TestClient(app) as client:
            result = results[xgb.name] = {}
            result['joblib_reverse_positive'] = compare(client, attach(client, xgb / 'model/model.joblib', '0', '1'),
                                                        xgb_paths, 'target', xgb_native, xgb_rows, positive=0)
            result['native_upload'] = attach(client, xgb / 'model/model.ubj', status=422)
            result['local_adapter'] = compare(client, attach(client, xgb / 'model/model_adapter.py'),
                                              xgb_paths, 'target', xgb_native, xgb_rows)

            result = results[cat.name] = {}
            registered = attach(client, cat / 'model/model.joblib')
            raw = upload(client, cat_raw[0], 'Survived', 'reference')
            result['joblib_raw'] = validate(client, registered, raw, 422)
            result['joblib_prepared'] = compare(client, registered, cat_prepared, 'Survived', cat_native, category_rows)
            result['native_upload'] = attach(client, cat / 'model/model.cbm', status=422)
            result['local_adapter_raw'] = compare(client, attach(client, cat / 'model/model_adapter.py'),
                                                  cat_raw, 'Survived', cat_native, category_rows)

            for root, files, classes in (wine, diabetes):
                model = attach(client, root / 'model/model.joblib')
                reference = upload(client, files[0], 'target', 'reference')
                results[root.name] = {'target_values': classes, 'validation': validate(client, model, reference, 422)}
            results['05_onnx_mnist_image'] = {'external_predictions_match': True, 'tensor_input': image_shape,
                                             'tensor_output': output_shape, 'native_upload': attach(client, onnx, status=422),
                                             'wide_csv': upload(client, image, None, 'current', status=422)}

    with TemporaryDirectory(prefix='driftsentinel-github-public-') as workspace:
        origin = 'https://test.driftsentinel.example'
        os.environ.update(DRIFTSENTINEL_DATA_DIR=workspace, DRIFTSENTINEL_PUBLIC_ORIGIN=origin)
        from backend import storage
        storage.DATA_DIR = Path(workspace)
        with TestClient(app, base_url=origin) as client:
            assert not response_data(client.get('/api/health'))['joblibUpload']
            response_data(client.post('/api/auth/register', json={'username': 'github_check', 'password': 'test-fixture-password'}), 201)
            results['public_https'] = {'third_party_joblib': attach(client, xgb / 'model/model.joblib', status=403),
                                      'local_adapter': attach(client, xgb / 'model/model_adapter.py', status=403)}

    for name, result in results.items():
        print(name, result, flush=True)
    data = {'versions': {name: version(name) for name in ('scikit-learn', 'xgboost', 'catboost', 'onnxruntime')},
            'sources': {name: {'url': SOURCES[name], 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                        for name, path in source.items()}, 'results': results}
    (ROOT / 'results.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
