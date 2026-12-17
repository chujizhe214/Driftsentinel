import json
import re
import shutil
import tempfile
import zipfile
import zlib
from contextlib import ExitStack
from pathlib import Path

from . import storage as db
from .analytics import profile, read_csv
from .schemas import DatasetUpdate, ModelRegistration, OnnxMapping, Rules, RunRequest


MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 1024 * 1024 * 1024
ID_PREFIX = {'datasets': 'data', 'models': 'model', 'experiments': 'exp', 'predictions': 'pred'}
BUILTIN_ID = {'datasets': 'bank-reference', 'models': 'bank-logistic-v1'}


def manifest(archive):
    entries = archive.infolist()
    if len(entries) > 10000 or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
        raise ValueError('备份解压后过大。')
    if len({entry.filename for entry in entries}) != len(entries):
        raise ValueError('备份包含重复文件。')
    with archive.open('workspace.json') as source:
        metadata = source.read(128 * 1024 * 1024 + 1)
    if len(metadata) > 128 * 1024 * 1024:
        raise ValueError('工作区记录超过 128 MB。')
    document = json.loads(metadata)
    if not isinstance(document, dict) or document.get('format_version') not in (1, 2):
        raise ValueError('不支持此工作区备份版本。')
    records = document.get('records')
    if not isinstance(records, dict) or set(records) != set(db.TABLES):
        raise ValueError('备份的工作区记录不完整。')
    return document['format_version'], records


def validated_records(table, records):
    if not isinstance(records, list):
        raise ValueError('备份的工作区记录格式有误。')
    seen = set()
    for item in reversed(records):
        key = item.get('id') if isinstance(item, dict) else None
        if table == 'settings':
            valid = key == 'rules'
        else:
            valid = isinstance(key, str) and (
                key == BUILTIN_ID.get(table) or re.fullmatch(rf'{ID_PREFIX[table]}_[a-f0-9]{{12}}', key)
            )
        if not valid or key in seen:
            raise ValueError('备份包含无效或重复的记录编号。')
        seen.add(key)
        yield item


def artifact(archive, item, filename, limit):
    if item.get('artifact') != filename:
        raise ValueError('备份中的文件路径与记录不匹配。')
    with archive.open(filename) as source:
        content = source.read(limit + 1)
    if not content or len(content) > limit:
        raise ValueError('备份中有空文件或文件超过大小限制。')
    return content


def restored_experiment(item):
    payload = RunRequest.model_validate(item['request']).model_dump()
    status = item.get('status')
    if status not in ('queued', 'running', 'cancelled', 'failed', 'completed'):
        raise ValueError('备份中有无效的实验状态。')
    if not all(isinstance(item.get(key), str) for key in ('createdAt', 'datasetName', 'modelName', 'message')):
        raise ValueError('备份中的实验记录不完整。')
    if payload['mode'] == 'compare' and not isinstance(item.get('currentDatasetName'), str):
        raise ValueError('备份中的实验缺少待检测数据名称。')
    result = item.get('result')
    if status == 'completed':
        validate_result(result)
    elif status in ('queued', 'running'):
        status = 'failed'
        item = {**item, 'message': '备份时实验尚未结束，请重新运行。',
                'error': '备份时实验尚未结束，请重新运行。'}
    return {**item, 'name': payload['name'], 'request': payload, 'status': status,
            'modelVersion': item.get('modelVersion'), 'result': result if status == 'completed' else None}


def validate_result(result):
    if not isinstance(result, dict) or not isinstance(result.get('scenarios'), list) or not result['scenarios']:
        raise ValueError('备份中的实验缺少场景结果。')
    if (not all(isinstance(result.get(key), (int, float)) for key in ('duration', 'rows', 'fields'))
            or not isinstance(result.get('assumption'), str)
            or not isinstance(result.get('calibration'), dict)):
        raise ValueError('备份中的实验结果不完整。')
    for scenario in result['scenarios']:
        if (not isinstance(scenario, dict) or not isinstance(scenario.get('fields'), list)
                or not isinstance(scenario.get('name'), str)
                or not isinstance(scenario.get('maxPsi'), (int, float))
                or not {'evaluation', 'f1Drop', 'impacted'}.issubset(scenario)):
            raise ValueError('备份中的场景结果格式有误。')
        for field in scenario['fields']:
            if (not isinstance(field, dict) or field.get('risk') not in ('stable', 'warning', 'critical')
                    or not isinstance(field.get('name'), str) or not isinstance(field.get('psi'), (int, float))
                    or not isinstance(field.get('distribution'), dict) or not isinstance(field.get('method'), str)):
                raise ValueError('备份中的字段结果格式有误。')


def stage_record(table, item, archive, staging, owner, version, dataset_path, prediction_path, inspect_onnx):
    key = item['id']
    if table == 'experiments':
        return restored_experiment(item), None, None
    if not item.get('artifact') or (table == 'datasets' and version == 1):
        return None
    staged = staging / key
    if table == 'datasets':
        metadata = DatasetUpdate.model_validate(item)
        frame = read_csv(artifact(archive, item, f'datasets/{key}.csv', 30 * 1024 * 1024), keep_source=True)
        if metadata.label is not None and metadata.label not in frame:
            raise ValueError('备份中的标签列不存在。')
        frame.to_pickle(staged)
        record = {'id': key, 'name': metadata.name or key, 'source': str(item.get('source', '备份恢复')),
                  'role': metadata.role, 'label': metadata.label, 'field_settings': metadata.field_settings,
                  'profile': profile(frame, metadata.field_settings),
                  'createdAt': str(item.get('createdAt', db.now()))}
        return record, staged, dataset_path(key, owner)
    if table == 'predictions':
        content = artifact(archive, item, f'predictions/{key}.csv', 30 * 1024 * 1024)
        frame = read_csv(content, as_text=True)
        staged.write_bytes(content)
        record = {'id': key, 'name': str(item.get('name', key)), 'rows': len(frame),
                  'columns': frame.columns.tolist()}
        return record, staged, prediction_path(owner, key)
    if item.get('kind') != 'onnx':
        return None
    registration = ModelRegistration(name=item['name'], version=item['version'],
                                     positive_class=item['positiveClass'], negative_class=item['negativeClass'])
    if not registration.positive_class.strip() or not registration.negative_class.strip() or (
        registration.positive_class == registration.negative_class
    ):
        raise ValueError('备份中的 ONNX 正负类设置有误。')
    staged.write_bytes(artifact(archive, item, f'models/{key}.onnx', 32 * 1024 * 1024))
    target = db.DATA_DIR / 'model-files' / owner / f'{key}.onnx'
    record = {'id': key, 'name': registration.name, 'version': registration.version, 'kind': 'onnx',
              'path': str(target), 'algorithm': 'ONNX · CPU', 'positiveClass': registration.positive_class,
              'negativeClass': registration.negative_class, 'status': 'unvalidated', 'hasProba': None,
              'filename': str(item.get('filename', f'{key}.onnx')), 'features': [],
              'createdAt': str(item.get('createdAt', db.now()))}
    record.update(inspect_onnx(staged, record, item.get('onnxMapping')))
    return record, staged, target


def publish(owner, staged_records, rules, counts):
    with ExitStack() as cleanup:
        with db.connection() as connection:
            connection.execute('BEGIN IMMEDIATE')
            for table, (record, staged, target) in staged_records:
                key = record['id']
                if connection.execute(f'SELECT 1 FROM {table} WHERE owner=? AND id=?', (owner, key)).fetchone():
                    counts['existing'] += 1
                    continue
                document = json.dumps(record, ensure_ascii=False, allow_nan=False)
                if target is not None:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with staged.open('rb') as source, target.open('xb') as output:
                        cleanup.callback(target.unlink, missing_ok=True)
                        shutil.copyfileobj(source, output)
                connection.execute(f'INSERT INTO {table} (owner, id, document) VALUES (?, ?, ?)',
                                   (owner, key, document))
                counts[table] += 1
            if rules is not None:
                document = json.dumps({'id': 'rules', 'value': rules}, ensure_ascii=False, allow_nan=False)
                connection.execute('INSERT OR REPLACE INTO settings (owner, id, document) VALUES (?, ?, ?)',
                                   (owner, 'rules', document))
                counts['settings'] = 1
        cleanup.pop_all()


def restore_workspace(source, owner, restore_rules, *, dataset_path, prediction_path, inspect_onnx):
    counts = dict.fromkeys((*db.TABLES, 'existing', 'unavailable'), 0)
    with tempfile.TemporaryDirectory(prefix='driftsentinel-restore-') as temporary:
        staged_records = []
        rules = None
        try:
            with zipfile.ZipFile(source) as archive:
                version, records = manifest(archive)
                for table in db.TABLES:
                    for item in validated_records(table, records[table]):
                        if item['id'] == BUILTIN_ID.get(table):
                            continue
                        if table == 'settings':
                            if restore_rules:
                                rules = Rules.model_validate(item['value']).model_dump()
                            continue
                        staged = stage_record(table, item, archive, Path(temporary), owner, version,
                                              dataset_path, prediction_path, inspect_onnx)
                        if staged is None:
                            counts['unavailable'] += 1
                        else:
                            staged_records.append((table, staged))
        except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, UnicodeError, json.JSONDecodeError, RuntimeError) as error:
            raise ValueError('无法读取备份，请选择完整的 DriftSentinel 工作区 ZIP。') from error
        publish(owner, staged_records, rules, counts)
    return counts
