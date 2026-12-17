import asyncio
import json
import logging
import shutil
import sys
import tempfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
import pandas as pd
import yaml
from fastapi import Depends, FastAPI, HTTPException, UploadFile, File, Form, Request
from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.responses import FileResponse, HTMLResponse, Response, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from . import storage as db
from .accounts import (Workspace, guest_workspace, init_accounts, joblib_available, local_workspace,
                       model_workspace, personal_workspace, public_origin, router as account_router, workspace)
from .analytics import (HIGH_CARDINALITY_THRESHOLD, read_csv, profile, load_predictor, evaluate, run_experiment, run_comparison,
                        comparison_frames, omitted, field_missing_thresholds, psi_performance_rule,
                        batch_signals, calibrate_observed)
from pydantic import ValidationError
from .model_runtime import ModelRuntime, Worker
from .predictions import evaluate_batch
from .schemas import (RunRequest, AdapterRequest, BatchCalibrationRequest, DatasetRole, DatasetUpdate,
                      ModelRegistration, OnnxMapping, Rules)
from .workspace_backup import MAX_ARCHIVE_BYTES, restore_workspace

executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='experiment')
cancellations: dict[str, threading.Event] = {}
submission_lock = threading.Lock()
onnx_slots = threading.BoundedSemaphore(2)
logger = logging.getLogger('driftsentinel')


DEMO_DATASET = 'bank-reference'


def require(table, key, owner):
    item = db.get(table, key, owner)
    if not item and owner != db.LOCAL and table in ('datasets', 'models'):
        item = db.get(table, key, db.DEMO)
    if not item:
        raise HTTPException(404, '记录不存在或已删除')
    return item


def dataset_path(key, owner):
    base = db.DATA_DIR / 'datasets'
    if owner == db.LOCAL:
        return base / f'{key}.pkl'
    return base / (db.DEMO if key == DEMO_DATASET else owner) / f'{key}.pkl'


def dataframe(dataset, owner):
    # Stored snapshots use pickle internally, never deserialize user-supplied files.
    return pd.read_pickle(dataset_path(dataset['id'], owner))


def add_dataset(frame, name, source, key=None, label=None, role=None, owner=db.LOCAL):
    key = key or db.uid('data')
    info = profile(frame)
    path = dataset_path(key, owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        frame.to_pickle(path)
        return db.put('datasets', {'id':key, 'name':name, 'source':source, 'label':label, 'role':role,
                                  'createdAt':db.now(), 'profile':info}, owner)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def bootstrap(owner=db.LOCAL):
    demo_dir = db.ROOT / 'public' / 'demo'
    if not (demo_dir / 'model.json').exists():
        raise RuntimeError('缺少示例数据，请运行 python scripts/prepare_demo.py')
    info = json.loads((demo_dir / 'model.json').read_text(encoding='utf-8'))
    demo_dataset = db.get('datasets', DEMO_DATASET, owner)
    if not demo_dataset:
        add_dataset(pd.read_csv(demo_dir / 'bank_reference.csv'), 'Bank Marketing · reference',
                    'UCI Bank Marketing', DEMO_DATASET, 'y', 'reference', owner)
    elif demo_dataset.get('role') != 'reference':
        demo_dataset['role'] = 'reference'
        db.put('datasets', demo_dataset, owner)
    existing_model=db.get('models', info['id'], owner)
    if not existing_model:
        db.put('models', {'id':info['id'], 'name':info['name'], 'version':info['version'], 'kind':'builtin',
                         'algorithm':info['algorithm'], 'path':str(demo_dir / 'model.json'), 'status':'ready',
                         'positiveClass':info['positiveClass'], 'negativeClass':info['negativeClass'],
                         'trainRows':info['trainRows'], 'features':[f['name'] for f in info['numeric']+info['categorical']],
                         'hasProba':True,'createdAt':db.now()}, owner)
    elif existing_model['path'] != str(demo_dir / 'model.json'):
        # The same workspace may move between a host install and Docker.
        existing_model['path']=str(demo_dir / 'model.json')
        db.put('models', existing_model, owner)


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    if public_origin():
        init_accounts()
    bootstrap(db.DEMO if public_origin() else db.LOCAL)
    yield
    for event in list(cancellations.values()):
        event.set()


app=FastAPI(title='DriftSentinel',version='1.0.0',lifespan=lifespan,docs_url=None)
app.include_router(account_router)


@app.get('/docs', include_in_schema=False)
def swagger_docs(request: Request):
    root_path = request.scope.get('root_path', '').rstrip('/')
    page = get_swagger_ui_html(
        openapi_url=root_path + app.openapi_url,
        title=f'{app.title} - Swagger UI',
        oauth2_redirect_url=root_path + app.swagger_ui_oauth2_redirect_url,
        init_oauth=app.swagger_ui_init_oauth,
        swagger_ui_parameters=app.swagger_ui_parameters,
    )
    theme = Path(__file__).with_name('swagger.css').read_text(encoding='utf-8')
    return HTMLResponse(page.body.decode('utf-8').replace('</head>', f'<style>\n{theme}</style>\n</head>', 1))


@app.get(app.swagger_ui_oauth2_redirect_url, include_in_schema=False)
def swagger_oauth_redirect():
    return get_swagger_ui_oauth2_redirect_html()


@app.middleware('http')
async def protect_online_api(request: Request, call_next):
    path = request.url.path
    origin = public_origin()
    if not origin or not path.startswith('/api/'):
        return await call_next(request)
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and (
        request.headers.get('origin', origin) != origin
        or request.headers.get('sec-fetch-site', 'same-origin') != 'same-origin'
    ):
        response = JSONResponse(status_code=403, content={'detail': '请求来源无效'})
    elif request.method == 'POST' and (
        path.rstrip('/') == '/api/models'
        or (path.rstrip('/') == '/api/models/joblib' and not joblib_available(request))
    ):
        response = JSONResponse(status_code=403, content={'detail': '在线工作区可上传 ONNX，Python 适配器和 .joblib 请在本机接入。'})
    else:
        response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.exception_handler(ValueError)
async def value_error(_request: Request, exc: ValueError):
    return JSONResponse(status_code=422,content={'detail':str(exc)})


@app.get('/api/health')
def health(request: Request):
    if public_origin():
        return {'status':'ok','version':'1.0.0','mode':'online','joblibUpload':joblib_available(request)}
    return {'status':'ok','version':'1.0.0','mode':'local','storage':str(db.DATA_DIR)}


@app.get('/api/datasets')
def datasets(current: Workspace = Depends(workspace)):
    if current.owner == db.LOCAL:
        return db.all_items('datasets')
    return db.all_items('datasets', current.owner) + db.all_items('datasets', db.DEMO)


@app.post('/api/datasets')
async def upload_dataset(file: UploadFile=File(...), role: DatasetRole | None=None,
                         current: Workspace = Depends(personal_workspace)):
    if not file.filename or not file.filename.lower().endswith('.csv'):
        raise HTTPException(422,'仅支持 .csv 文件')
    content=await file.read(30*1024*1024+1)
    frame=await asyncio.to_thread(read_csv,content,keep_source=True)
    return await asyncio.to_thread(add_dataset,frame,Path(file.filename).stem,
                                   '本地导入' if current.owner == db.LOCAL else 'CSV 导入',
                                   label=None,role=role,owner=current.owner)


@app.patch('/api/datasets/{key}')
def update_dataset(key: str, payload: DatasetUpdate, current: Workspace = Depends(personal_workspace)):
    if key == DEMO_DATASET and current.owner != db.LOCAL:
        raise HTTPException(409, '内置示例数据集为只读')
    item=require('datasets',key,current.owner)
    if payload.label and payload.label not in [f['name'] for f in item['profile']['fields']]:
        raise HTTPException(422,'标签列不存在')
    changes = payload.model_dump(exclude_unset=True)
    if key == 'bank-reference' and 'role' in changes and payload.role != 'reference':
        raise HTTPException(422, '内置示例固定用作基准数据')
    if payload.name is None:
        changes.pop('name', None)
    settings = changes.get('field_settings', item.get('field_settings', {}))
    label = changes.get('label', item.get('label'))
    if label in settings:
        raise HTTPException(422, '标签列不能同时指定字段类型或用途，请先设为自动')
    if 'field_settings' in changes:
        changes['profile'] = profile(dataframe(item, current.owner), settings)
    item.update(changes)
    return db.put('datasets',item,current.owner)


@app.delete('/api/datasets/{key}')
def delete_dataset(key: str, current: Workspace = Depends(personal_workspace)):
    require('datasets',key,current.owner)
    if key=='bank-reference':
        raise HTTPException(409,'内置示例数据集保留用于一键演示')
    db.delete('datasets',key,current.owner)
    dataset_path(key,current.owner).unlink(missing_ok=True)
    return {'ok':True}


@app.get('/api/datasets/{key}/csv')
def download_dataset(key: str, current: Workspace = Depends(workspace)):
    item=require('datasets',key,current.owner)
    frame = dataframe(item, current.owner)
    return Response(frame.attrs.get('csv_source') or frame.to_csv(index=False), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition':f'attachment; filename="{key}.csv"'})


def prediction_path(owner, key):
    return db.DATA_DIR / 'prediction-files' / owner / f'{key}.csv'


@app.get('/api/predictions')
def predictions(current: Workspace = Depends(personal_workspace)):
    return db.all_items('predictions', current.owner)


@app.post('/api/predictions', status_code=201)
def upload_predictions(file: UploadFile = File(...), current: Workspace = Depends(personal_workspace)):
    if not file.filename or not file.filename.lower().endswith('.csv'):
        raise HTTPException(422, '请选择预测 CSV 文件。')
    content = file.file.read(30 * 1024 * 1024 + 1)
    frame = read_csv(content, as_text=True)
    key = db.uid('pred')
    path = prediction_path(current.owner, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('xb') as target:
            target.write(content)
        return db.put('predictions', {'id': key, 'name': Path(file.filename).name,
                                     'rows': len(frame), 'columns': frame.columns.tolist()}, current.owner)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.delete('/api/predictions/{key}')
def delete_predictions(key: str, current: Workspace = Depends(personal_workspace)):
    require('predictions', key, current.owner)
    db.delete('predictions', key, current.owner)
    prediction_path(current.owner, key).unlink(missing_ok=True)
    return {'ok': True}


def model_response(model, owner):
    return model if owner == db.LOCAL else {k: v for k, v in model.items() if k != 'path'}


def require_model(key, owner, allow_joblib):
    model = require('models', key, owner)
    if owner != db.LOCAL and model['kind'] not in ('builtin', 'onnx') and (not allow_joblib or model['kind'] != 'joblib'):
        raise HTTPException(404, '模型在当前工作区不可用')
    return model


@app.get('/api/models')
def models(request: Request, current: Workspace = Depends(workspace)):
    if current.owner == db.LOCAL:
        return db.all_items('models')
    builtins = db.all_items('models', db.DEMO)
    personal = []
    if current.username:
        allowed = {'onnx', 'joblib'} if joblib_available(request) else {'onnx'}
        personal = [model for model in db.all_items('models', current.owner) if model['kind'] in allowed]
    return [model_response(model, current.owner) for model in personal + builtins]


@app.post('/api/models', dependencies=[Depends(local_workspace)])
def create_adapter(payload: AdapterRequest):
    check_model_registration(payload)
    path=Path(payload.path).expanduser().resolve()
    if not path.is_file() or path.suffix.lower()!='.py':
        raise HTTPException(422,'适配器路径必须指向当前运行机器上的 .py 文件')
    return db.put('models', model_record(payload, db.uid('model'), path, 'adapter', 'Python adapter'))


def check_model_registration(payload):
    if not payload.consent:
        raise HTTPException(422, '请确认信任此模型文件或适配器，允许工作台在本机加载并执行。')
    if payload.positive_class == payload.negative_class:
        raise HTTPException(422,'正类与负类不能相同')


def model_record(payload, key, path, kind, algorithm):
    return {'id':key,'name':payload.name,'version':payload.version,'path':str(path),'kind':kind,
            'algorithm':algorithm,'positiveClass':payload.positive_class,'negativeClass':payload.negative_class,
            'status':'unvalidated','hasProba':None,'features':[],'createdAt':db.now()}


@app.post('/api/models/joblib')
def import_joblib(file: UploadFile = File(...), metadata: str = Form(...),
                  current: Workspace = Depends(model_workspace)):
    try:
        payload = ModelRegistration.model_validate_json(metadata)
    except ValidationError as error:
        raise HTTPException(422, '请检查模型名称、版本及正负类设置。') from error
    check_model_registration(payload)
    if not file.filename or not file.filename.lower().endswith('.joblib'):
        raise HTTPException(422, '请选择 .joblib 模型文件。')
    if not file.size or file.size > 128 * 1024 * 1024:
        raise HTTPException(422, '请选择非空且不超过 128 MB 的模型文件。')
    key = db.uid('model')
    path = db.DATA_DIR / 'model-files' / f'{key}.joblib'
    path.parent.mkdir(parents=True, exist_ok=True)
    target = path.open('xb')
    try:
        with target:
            shutil.copyfileobj(file.file, target)
        item = model_record(payload, key, path, 'joblib', 'scikit-learn')
        item['filename'] = file.filename
        db.put('models', item, current.owner)
        return model_response(item, current.owner)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@contextmanager
def onnx_worker(model, cancelled=lambda: False):
    if not onnx_slots.acquire(blocking=False):
        raise ValueError('ONNX 推理服务繁忙，请稍后重试。')
    try:
        if cancelled():
            raise InterruptedError('实验已取消')
        worker = Worker(sys.executable, model, cancelled, isolated=True, timeout=45)
        try:
            yield worker
        finally:
            worker.close()
    finally:
        onnx_slots.release()


@app.post('/api/models/onnx', status_code=201)
def import_onnx(file: UploadFile = File(...), metadata: str = Form(...),
                current: Workspace = Depends(personal_workspace)):
    try:
        payload = ModelRegistration.model_validate_json(metadata)
    except ValidationError as error:
        raise HTTPException(422, '请检查模型名称、版本及正负类设置。') from error
    if not payload.positive_class.strip() or not payload.negative_class.strip() or payload.positive_class == payload.negative_class:
        raise ValueError('请填写不同的正类和负类值。')
    if not file.filename or not file.filename.lower().endswith('.onnx'):
        raise ValueError('请选择 .onnx 模型文件。')
    if not file.size or file.size > 32 * 1024 * 1024:
        raise ValueError('请选择非空且不超过 32 MB 的 ONNX 文件。')
    key = db.uid('model')
    path = db.DATA_DIR / 'model-files' / current.owner / f'{key}.onnx'
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('xb') as target:
            shutil.copyfileobj(file.file, target)
        item = model_record(payload, key, path, 'onnx', 'ONNX · CPU')
        with onnx_worker({**item, 'kind': 'onnx-inspect'}) as worker:
            _, item['onnx'] = worker.receive()
        item['filename'] = Path(file.filename).name
        db.put('models', item, current.owner)
        return model_response(item, current.owner)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.put('/api/models/{key}/onnx-mapping')
def configure_onnx(key: str, mapping: OnnxMapping, current: Workspace = Depends(personal_workspace)):
    from .onnx_model import validate_mapping

    item = require_model(key, current.owner, allow_joblib=False)
    if item['kind'] != 'onnx':
        raise HTTPException(404, '未找到 ONNX 模型。')
    features = validate_mapping(item['onnx'], mapping)
    item.update(onnxMapping=mapping.model_dump(), features=features, status='unvalidated', hasProba=None)
    item.pop('lastValidation', None)
    if not db.update_model(item, current.owner):
        raise HTTPException(404, '模型登记已移除。')
    return model_response(item, current.owner)


@contextmanager
def prediction_session(model, progress=lambda *_: None, cancelled=lambda: False):
    if model is None or model['kind'] == 'builtin':
        yield (load_predictor(model) if model else None), None
        return
    if model['kind'] == 'onnx':
        if not model.get('onnxMapping'):
            raise ValueError('请先在模型页面保存 ONNX 字段映射。')
        with onnx_worker(model, cancelled) as worker:
            worker.receive()

            def predict(frame):
                _, values = worker.predict(frame)
                return values

            yield predict, None
        return
    with ModelRuntime(model, progress, cancelled) as runtime:
        runtime.start()
        yield runtime.predict, runtime


@app.post('/api/models/{key}/validate')
def validate_adapter(key: str, payload: dict, request: Request, current: Workspace = Depends(personal_workspace)):
    item=require_model(key, current.owner, allow_joblib=joblib_available(request))
    if current.owner != db.LOCAL and item['kind'] == 'builtin':
        raise HTTPException(409, '内置模型已完成校验')
    dataset=require('datasets',str(payload.get('dataset_id','')),current.owner)
    frame=dataframe(dataset,current.owner).head(50)
    try:
        with prediction_session(item) as (predictor, runtime):
            result=evaluate(frame,dataset['label'],item,predictor)
            item.update(status='ready',hasProba=result['probability'] is not None,
                        lastValidation={'rows':len(frame),'at':db.now(),'ok':True})
            if runtime:
                item['runtime'] = {'sklearnVersion': runtime.version, 'isolated': runtime.isolated}
    except Exception as exc:
        item.pop('runtime', None)
        item.update(status='error',hasProba=None,lastValidation={'ok':False,'error':str(exc),'at':db.now()})
        db.update_model(item, current.owner)
        raise HTTPException(422,f'模型输出校验失败：{exc}') from exc
    if not db.update_model(item, current.owner):
        raise HTTPException(404, '模型登记已移除。')
    return model_response(item, current.owner)


@app.delete('/api/models/{key}')
def delete_model(key: str, request: Request, current: Workspace = Depends(personal_workspace)):
    item=require_model(key, current.owner, allow_joblib=joblib_available(request))
    if item['kind']=='builtin':
        raise HTTPException(409,'内置示例模型不能删除')
    db.delete('models',key,current.owner)
    if item['kind'] == 'joblib':
        (db.DATA_DIR / 'model-files' / f'{key}.joblib').unlink(missing_ok=True)
    if item['kind'] == 'onnx':
        Path(item['path']).unlink(missing_ok=True)
    return {'ok':True}


def execute(key, dataset, model, payload, event, current_dataset, owner, imported=None):
    def update(progress, message):
        item=db.get('experiments',key,owner)
        if item:
            item.update(progress=progress,message=message)
            db.put('experiments',item,owner)
    try:
        item=require('experiments',key,owner)
        item.update(status='running',startedAt=db.now(),progress=2,message='正在读取实验数据')
        db.put('experiments',item,owner)
        reference = dataframe(dataset,owner)
        current = dataframe(current_dataset,owner) if current_dataset else None
        if event.is_set():
            raise InterruptedError('实验已取消')
        if model:
            update(4, '正在加载模型并检查运行环境')
        with prediction_session(model, update, event.is_set) as (predictor, _):
            if current is not None:
                result=run_comparison(reference,current,model,payload,update,event.is_set,predictor=predictor,imported=imported)
            else:
                result=run_experiment(reference,model,payload,update,event.is_set,predictor=predictor)
        if event.is_set():
            raise InterruptedError('实验已取消')
        update(98, '正在保存实验结果')
        item=require('experiments',key,owner)
        item.update(status='completed',progress=100,message='实验已完成',result=result,finishedAt=db.now())
        db.put('experiments',item,owner)
    except Exception as exc:
        item=db.get('experiments',key,owner)
        if item:
            item.update(status='cancelled' if isinstance(exc,InterruptedError) else 'failed',error=str(exc),message=str(exc),finishedAt=db.now())
            db.put('experiments',item,owner)
        if not isinstance(exc,InterruptedError):
            logger.exception('Experiment failed: %s',key)
    finally:
        cancellations.pop(key,None)


@app.post('/api/comparison-check')
def comparison_check(payload: RunRequest, current: Workspace = Depends(personal_workspace)):
    if payload.mode != 'compare':
        raise HTTPException(422, '请选择实际数据对比')
    dataset = require('datasets', payload.dataset_id, current.owner)
    observed = require('datasets', payload.current_dataset_id, current.owner)
    settings = dataset.get('field_settings', {})
    config = payload.predictions
    ids = (config.reference.data_id_column, config.current.data_id_column) if config else (None, None)
    ref, _, extras = comparison_frames(dataframe(dataset, current.owner), dataframe(observed, current.owner),
                                      payload.label, payload.current_label, id_columns=ids,
                                      settings=settings, model_inputs=bool(payload.model_id))
    return {'matched': len(set(ref.columns) - omitted(settings)), 'extras': extras,
            'excluded': sorted(omitted(settings))}


@app.get('/api/batch-trends')
def batch_trends(current: Workspace = Depends(workspace)):
    rows = []
    for item in db.all_items('experiments', current.owner):
        req = item['request']
        if item['status'] != 'completed' or req.get('mode') != 'compare':
            continue
        result = item['result']
        scene = result['scenarios'][0]
        metrics = (scene.get('evaluation') or {}).get('metrics') or {}
        fields = [{key: f.get(key) for key in (
            'name', 'psi', 'risk', 'method', 'pvalue', 'adjustedPvalue', 'missing', 'missingThreshold'
        )} for f in scene['fields']]
        rows.append({'id': item['id'], 'correction': result.get('pvalueCorrection'),
                     'categoricalPsi': result.get('categoricalPsi', 'top12'),
                     'baselineF1': ((result.get('baseline') or {}).get('metrics') or {}).get('f1'),
                     'f1Drop': scene.get('f1Drop'), 'f1': metrics.get('f1'), 'fields': fields,
                     **batch_signals(result)})
    return rows


@app.post('/api/experiments',status_code=202)
def create_experiment(payload: RunRequest, request: Request, response: Response,
                      current: Workspace = Depends(workspace)):
    if current.guest:
        if payload.dataset_id != DEMO_DATASET or payload.mode != 'stress':
            raise HTTPException(401,'请登录后使用自己的数据或运行实际数据对比')
        if (payload.samples or 0) > 3000 or len(payload.scenarios) > 5:
            raise HTTPException(422,'示例最多支持 3,000 个样本和 5 个场景')
    with submission_lock:
        if public_origin() and len(cancellations) >= 8:
            raise HTTPException(503,'实验队列繁忙，请稍后重试')
        if current.owner is None:
            current = guest_workspace(request, response)
        return submit_experiment(payload, current, joblib_available(request))


def submit_experiment(payload: RunRequest, current: Workspace, allow_joblib: bool):
    owner = current.owner
    if db.has_active_experiment(owner):
        raise HTTPException(409,'已有实验正在运行，请等待完成或取消后再试')
    dataset=require('datasets',payload.dataset_id,owner)
    current_dataset=require('datasets',payload.current_dataset_id,owner) if payload.mode=='compare' else None
    model=require_model(payload.model_id, owner, allow_joblib) if payload.model_id else None
    settings = dataset.get('field_settings', {})
    if payload.field_settings is not None and payload.field_settings != settings:
        raise HTTPException(409, '基准字段配置已变化，请刷新后重新配置实验')
    payload.field_settings = settings
    fields={f['name']:f for f in dataset['profile']['fields']}
    if not set(fields) - omitted(settings) - {payload.label}:
        raise HTTPException(422, '请至少保留一个检测字段')
    if payload.label and payload.label not in fields:
        raise HTTPException(422,'标签列不存在')
    if model and model['kind']=='builtin':
        if payload.label in model['features']:
            raise HTTPException(422,f'真实标签列“{payload.label}”是内置模型所需的输入特征，不能同时作为标签。请选择实际结果列，或选择仅分析数据漂移。')
        if not set(model['features']).issubset(fields):
            raise HTTPException(422,'所选数据不满足内置模型输入。请接入匹配的适配器，或选择仅分析数据漂移。')
    if model and model['kind'] == 'onnx':
        if not model.get('onnxMapping'):
            raise ValueError('请先在模型页面保存 ONNX 字段映射。')
        missing = set(model['features']) - (set(fields) - {payload.label})
        if missing:
            raise ValueError('基准数据未提供模型输入字段：' + '、'.join(sorted(missing)))
    enabled=[s for s in payload.scenarios if s.enabled]
    if payload.mode=='stress' and not enabled:
        raise HTTPException(422,'请至少启用一个漂移场景')
    imported = None
    if current_dataset:
        reference, observed = dataframe(dataset, owner), dataframe(current_dataset, owner)
        config = payload.predictions
        ids = (config.reference.data_id_column, config.current.data_id_column) if config else (None, None)
        comparison_frames(reference, observed, payload.label, payload.current_label, id_columns=ids, settings=settings, model_inputs=bool(model))
        if config:
            classes = {'positiveClass': config.positive_class, 'negativeClass': config.negative_class}
            imported = []
            for side, frame, label, mapping in (
                ('基准', reference, payload.label, config.reference),
                ('待检测', observed, payload.current_label, config.current),
            ):
                require('predictions', mapping.table_id, owner)
                path = prediction_path(owner, mapping.table_id)
                try:
                    table = read_csv(path.read_bytes(), as_text=True)
                except FileNotFoundError as error:
                    raise HTTPException(404, f'{side}预测 CSV 已移除，请重新导入。') from error
                imported.append(evaluate_batch(frame, label, table, mapping, classes, side))
    for s in enabled:
        if s.field in omitted(settings):
            raise HTTPException(422, f'{s.field} 已排除，不能用于扰动')
        if s.field not in fields or s.field==payload.label:
            raise HTTPException(422,f'场景字段 {s.field} 不存在或被选为标签')
        if s.type in ('mean_shift','variance','outlier') and fields[s.field]['type']!='numeric':
            raise HTTPException(422,f'{s.field} 必须是数值字段')
        if s.type=='categorical':
            if fields[s.field]['type']!='categorical':
                raise HTTPException(422,f'{s.field} 必须是类别字段')
            if fields[s.field]['unique'] > HIGH_CARDINALITY_THRESHOLD:
                raise HTTPException(422,f'{s.field} 有超过 {HIGH_CARDINALITY_THRESHOLD} 个类别，仅提供 PSI，不能用于类别比例场景。')
    model_name = model['name'] if model else '导入预测 CSV' if imported else '仅数据漂移'
    item={'id':db.uid('exp'),'name':payload.name,'datasetName':dataset['name'],'modelName':model_name,
          'modelVersion':model['version'] if model else None,'status':'queued','progress':0,'message':'准备运行',
          'createdAt':db.now(),'request':payload.model_dump(),'result':None,'error':None}
    if current_dataset:
        item['currentDatasetName']=current_dataset['name']
    if current.guest:
        db.clear_experiments(owner)
    db.put('experiments',item,owner)
    event=threading.Event(); cancellations[item['id']]=event
    executor.submit(execute,item['id'],dataset,model,payload.model_dump(),event,current_dataset,owner,imported)
    return item


@app.get('/api/experiments')
def experiments(current: Workspace = Depends(workspace)):
    return [{k:v for k,v in item.items() if k!='result'} | {'summary':
            {'duration':item['result']['duration'],'scenarios':len(item['result']['scenarios']),
             'driftFields':sum(f['risk']!='stable' for f in item['result']['scenarios'][0]['fields']),
             'impacted':sum(bool(r['impacted']) for r in item['result']['scenarios'])} if item.get('result') else None}
            for item in db.all_items('experiments',current.owner)]


@app.post('/api/experiments/clear')
def clear_experiment_history(current: Workspace = Depends(personal_workspace)):
    with submission_lock:
        if db.has_active_experiment(current.owner):
            raise HTTPException(409, '请等待正在运行的实验完成或取消后再清理历史')
        db.clear_experiments(current.owner)
    return {'ok': True}


@app.get('/api/workspace/export')
def export_workspace(current: Workspace = Depends(personal_workspace)):
    records = {
        name: db.all_items(name, current.owner)
        for name in ('datasets', 'models', 'experiments', 'settings', 'predictions')
    }
    archive_file = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode='w+b')
    with zipfile.ZipFile(archive_file, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for dataset in records['datasets']:
            source = dataset_path(dataset['id'], current.owner)
            if source.is_file():
                relative = f'datasets/{dataset["id"]}.csv'
                frame = dataframe(dataset, current.owner)
                archive.writestr(relative, frame.attrs.get('csv_source') or frame.to_csv(index=False))
                dataset['artifact'] = relative
        for model in records['models']:
            source = Path(model['path']) if model.get('path') else None
            if source and source.is_file():
                relative = f'models/{Path(model["id"]).name}{source.suffix}'
                archive.write(source, relative)
                model['artifact'] = relative
            model.pop('path', None)
        for prediction in records['predictions']:
            source = prediction_path(current.owner, prediction['id'])
            if source.is_file():
                relative = f'predictions/{Path(prediction["id"]).name}.csv'
                archive.write(source, relative)
                prediction['artifact'] = relative
        archive.writestr('workspace.json', json.dumps(
            {'format_version': 2, 'exported_at': db.now(), 'records': records},
            ensure_ascii=False, indent=2,
        ))
    archive_file.seek(0)

    def content():
        try:
            while chunk := archive_file.read(1024 * 1024):
                yield chunk
        finally:
            archive_file.close()

    return StreamingResponse(content(), media_type='application/zip',
                             headers={'Content-Disposition': 'attachment; filename="driftsentinel-workspace.zip"'})


def inspect_restored_onnx(path, record, saved_mapping):
    from .onnx_model import validate_mapping

    with onnx_worker({**record, 'path': str(path), 'kind': 'onnx-inspect'}) as worker:
        _, info = worker.receive()
    if saved_mapping is None:
        return {'onnx': info}
    mapping = OnnxMapping.model_validate(saved_mapping)
    return {'onnx': info, 'onnxMapping': mapping.model_dump(), 'features': validate_mapping(info, mapping)}


@app.post('/api/workspace/import')
def import_workspace(file: UploadFile = File(...), restore_rules: bool = Form(False),
                     current: Workspace = Depends(personal_workspace)):
    if not file.filename or not file.filename.lower().endswith('.zip'):
        raise HTTPException(422, '请选择 DriftSentinel 导出的工作区 ZIP。')
    if not file.size or file.size > MAX_ARCHIVE_BYTES:
        raise HTTPException(422, '请选择非空且不超过 512 MB 的工作区 ZIP。')
    try:
        return restore_workspace(file.file, current.owner, restore_rules, dataset_path=dataset_path,
                                 prediction_path=prediction_path, inspect_onnx=inspect_restored_onnx)
    except FileExistsError as error:
        raise HTTPException(409, '恢复文件与工作区中的文件冲突，本次导入未写入记录。') from error


@app.get('/api/experiments/{key}')
def experiment(key: str, current: Workspace = Depends(workspace)):
    return require('experiments',key,current.owner)


def comparable_batch(anchor, item):
    request = item['request']
    context = anchor['request']
    result = item.get('result') or {}
    return (item['status'] == 'completed' and request.get('mode') == 'compare'
            and request.get('model_id') and request['model_id'] == context.get('model_id')
            and item.get('modelVersion') == anchor.get('modelVersion')
            and request['dataset_id'] == context['dataset_id'] and request.get('label') == context.get('label')
            and (request.get('field_settings') or {}) == (context.get('field_settings') or {})
            and result.get('categoricalPsi') == (anchor.get('result') or {}).get('categoricalPsi')
            and result.get('pvalueCorrection') == 'benjamini-hochberg' and result['scenarios'][0].get('f1Drop') is not None
            and min(result['rows'], result['currentRows']) >= context['rules']['min_samples'])


def batch_order(item):
    return item['createdAt'], item['id']


@app.get('/api/experiments/{key}/calibration-batches')
def calibration_batches(key: str, current: Workspace = Depends(personal_workspace)):
    anchor = require('experiments', key, current.owner)
    batches = {}
    for item in db.all_items('experiments', current.owner):
        if comparable_batch(anchor, item):
            dataset_id = item['request']['current_dataset_id']
            if dataset_id not in batches or batch_order(item) > batch_order(batches[dataset_id]):
                batches[dataset_id] = item
    return [{'id': item['id'], 'name': item['name'], 'datasetName': item.get('currentDatasetName'),
             'createdAt': item['createdAt'], 'rows': item['result']['currentRows'],
             'f1Drop': item['result']['scenarios'][0]['f1Drop'], **batch_signals(item['result'])}
            for item in sorted(batches.values(), key=batch_order)]


@app.post('/api/experiments/{key}/calibration-batches')
def calibrate_batches(key: str, payload: BatchCalibrationRequest, current: Workspace = Depends(personal_workspace)):
    anchor = require('experiments', key, current.owner)
    rules = anchor['request']['rules']
    items = [require('experiments', item_id, current.owner) for item_id in payload.experiment_ids]
    if not all(comparable_batch(anchor, item) for item in items):
        raise HTTPException(422, '请选择使用相同基准、模型和真实标签，且满足最少样本数的已完成对比。')
    if len({item['request']['current_dataset_id'] for item in items}) != len(items):
        raise HTTPException(422, '每份待检测数据只能参加一次校准。')
    return calibrate_observed([item['result'] for item in sorted(items, key=batch_order)], rules)


@app.post('/api/experiments/{key}/cancel')
def cancel(key: str, current: Workspace = Depends(workspace)):
    item=require('experiments',key,current.owner)
    event=cancellations.get(key)
    if event and item['status'] in ('queued', 'running'):
        event.set()
    return {'ok':True,'status':item['status']}


@app.delete('/api/experiments/{key}')
def delete_experiment(key: str, current: Workspace = Depends(workspace)):
    item=require('experiments',key,current.owner)
    if item['status'] in ('running','queued'):
        raise HTTPException(409,'请先取消正在运行的实验')
    db.delete('experiments',key,current.owner)
    return {'ok':True}


def build_config(item, rules):
    result=item['result']
    if not result:
        raise HTTPException(409,'实验尚未完成')
    features={}
    missing_thresholds = field_missing_thresholds(rules, item['request'])
    for f in result['scenarios'][0]['fields']:
        features[f['name']]={'method':'psi','warning_threshold':rules['warning'],'critical_threshold':rules['critical'],
                             'secondary_method':f['method'],'pvalue_threshold':rules['pvalue']}
        if f['name'] in missing_thresholds:
            features[f['name']]['missing_rate_alert'] = missing_thresholds[f['name']]
    compare=item['request'].get('mode')=='compare'
    config={'schema_version':'1.0','model_name':item['modelName'],'model_version':item['modelVersion'],
            'task_type':'binary_classification' if item['request']['model_id'] or item['request'].get('predictions') else 'data_drift',
            'mode':'compare' if compare else 'stress','experiment_id':item['id'],'generated_at':db.now(),
            'reference':{'dataset':item['datasetName'],'dataset_id':item['request']['dataset_id'],'rows':result['rows'],'label_column':item['request']['label']},
            'field_settings':item['request'].get('field_settings') or {},
            'features':features,'global_rules':{'missing_rate_alert':rules['missing'],'prediction_rate_change':rules['prediction_change'],'f1_drop':rules['impact'],
                                                'categorical_psi':result.get('categoricalPsi', 'top12'),
                                                'pvalue_correction':item['result'].get('pvalueCorrection', 'none')},
            'monitor_window':rules['window'],'minimum_samples':rules['min_samples'],
            'calibration_scope':'实际对比使用已有规则，不根据单次结果自动推荐阈值。' if compare else '模拟校准适用于当前基准数据、模型、样本量与受控压力场景，更换后需重新校准。'}
    if compare:
        config['current']={'dataset':item['currentDatasetName'],'dataset_id':item['request']['current_dataset_id'],
                           'rows':result['currentRows'],'label_column':item['request'].get('current_label')}
        if item['request'].get('predictions'):
            config['prediction_source'] = 'csv'
            config['predictions'] = item['request']['predictions']
    else:
        config['reference']['seed']=item['request']['seed']
    performance = psi_performance_rule(rules, item['request'])
    if performance is not None and performance['field'] in features:
        target = ({'fields': [performance['field'], performance['second_field']], 'aggregation': 'max'}
                  if performance.get('second_field') else {'field': performance['field']})
        config['psi_performance_warning'] = {**target, 'threshold': performance['threshold'], 'operator': '>='}
    return config


@app.get('/api/experiments/{key}/export')
def export(key: str, format: str='yaml', source: str='experiment', current: Workspace = Depends(workspace)):
    item=require('experiments',key,current.owner)
    if format=='report':
        result=item.get('result')
        if not result:
            raise HTTPException(409,'实验尚未完成')
        compare=item['request'].get('mode')=='compare'
        method_labels = {'ks': 'KS', 'chi_square': '卡方'}
        def cell(value):
            return str(value).replace('|','\\|').replace('\n',' ')
        lines=[f'# {item["name"]}',f'\n- 模式：{"实际数据对比" if compare else "模拟压力测试"}',
               f'- 基准数据：{item["datasetName"]}（{result["rows"]} 行）',
               f'- 模型：{item["modelName"]} {item["modelVersion"] or ""}']
        if compare:
            lines.append(f'- 待检测数据：{item["currentDatasetName"]}（{result["currentRows"]} 行）')
        else:
            lines.extend([f'- 随机种子：{item["request"]["seed"]}',f'- 场景：{len(result["scenarios"])}'])
        rules = item['request']['rules']
        corrected = bool(result.get('pvalueCorrection'))
        category_mode = '全部类别' if result.get('categoricalPsi') == 'all' else '前 12 类，其余合并（历史口径）'
        lines.extend([
            f'- 类别 PSI：{category_mode}',
            f"- 实验规则：PSI 预警 ≥ {rules['warning']}，严重 ≥ {rules['critical']}；"
            f"{'BH 校正' if corrected else '原始'} p < {rules['pvalue']}，默认缺失率 > {rules['missing']:.2%}，"
            f"F1 下降 ≥ {rules['impact'] * 100:.2f} 个百分点",
            f"\n{result['assumption']}",
            '\n| 对比项 | 最大 PSI | 准确率 | 精确率 | 召回率 | F1 | AUC | 误报率 | F1 下降（百分点） |',
            '|---|---:|---:|---:|---:|---:|---:|---:|---:|',
        ])

        def metric_row(name, evaluation, psi=None, drop=None):
            metrics = (evaluation or {}).get('metrics') or {}
            values = [psi] + [metrics.get(k) for k in ('accuracy', 'precision', 'recall', 'f1', 'auc')]
            formatted = ['—' if v is None else f'{v:.3f}' for v in values]
            tn, fp = metrics['confusion'][0] if metrics.get('confusion') else (0, 0)
            formatted.append(f'{fp / (tn + fp):.2%}' if tn + fp else '—')
            formatted.append(f'{drop * 100:.2f}' if drop is not None else '—')
            return '| ' + ' | '.join([cell(name), *formatted]) + ' |'

        lines.append(metric_row('基准', result.get('baseline')))
        for r in result['scenarios']:
            lines.append(metric_row(r['name'], r['evaluation'], r['maxPsi'], r.get('f1Drop')))
        def risk_label(field):
            p = field.get('adjustedPvalue' if corrected else 'pvalue')
            if (field['risk'] == 'warning' and field['psi'] < rules['warning']
                    and field['missing'] <= field.get('missingThreshold', rules['missing'])
                    and p is not None and p < rules['pvalue']):
                return '统计显著'
            return {'stable': '稳定', 'warning': '关注', 'critical': '严重'}[field['risk']]

        if compare:
            lines.extend(['\n| 字段 | PSI | 原始 p 值 | BH 校正后 p 值 | 基准缺失率 | 待检测缺失率 | 缺失阈值 | 风险 | 触发原因 | 检验说明 |',
                          '|---|---:|---:|---:|---:|---:|---:|---|---|---|'])
            for field in result['scenarios'][0]['fields']:
                raw, adjusted = field.get('pvalue'), field.get('adjustedPvalue')
                p = adjusted if corrected else raw
                limit = field.get('missingThreshold', rules['missing'])
                reasons = []
                if field['psi'] >= rules['warning']:
                    reasons.append('PSI')
                if p is not None and p < rules['pvalue']:
                    reasons.append('BH 校正 p' if corrected else '原始 p')
                if field['missing'] > limit:
                    reasons.append('缺失率')
                note = field.get('methodNote') or method_labels.get(field['method'], '—')
                risk = risk_label(field)
                lines.append('| ' + ' | '.join([
                    cell(field['name']), f"{field['psi']:.3f}",
                    *(f'{v:.6g}' if v is not None else '—' for v in (raw, adjusted)),
                    f"{field['referenceMissing']:.2%}", f"{field['missing']:.2%}", f'{limit:.2%}',
                    risk, '、'.join(reasons) or '—', cell(note),
                ]) + ' |')
            lines.extend(f'\n- {warning}' for warning in result.get('warnings',[]))
        else:
            for scenario in result['scenarios']:
                top_fields = sorted(scenario['fields'], key=lambda field: field['psi'], reverse=True)[:5]
                lines.extend([
                    f'\n## {cell(scenario["name"])} · PSI 最高的字段',
                    '\n| 字段 | PSI | 风险 | 检验说明 |',
                    '|---|---:|---|---|',
                ])
                for field in top_fields:
                    note = field.get('methodNote') or method_labels.get(field['method'], '—')
                    lines.append(f'| {cell(field["name"])} | {field["psi"]:.3f} | {risk_label(field)} | {cell(note)} |')
        content='\n'.join(lines); ext='md'; media='text/markdown'
    else:
        if source not in ('experiment', 'workspace'):
            raise HTTPException(422, '请选择实验规则或工作区规则')
        rules = item['request']['rules'] if source == 'experiment' else get_rules(current)
        config=build_config(item,rules)
        if format not in ('yaml','json'):
            raise HTTPException(422,'导出格式必须为 yaml、json 或 report')
        content=yaml.safe_dump(config,allow_unicode=True,sort_keys=False) if format=='yaml' else json.dumps(config,ensure_ascii=False,indent=2)
        ext=format; media='text/yaml' if format=='yaml' else 'application/json'
    return Response(content,media_type=media,headers={'Content-Disposition':f'attachment; filename="{key}.{ext}"'})


@app.get('/api/rules')
def get_rules(current: Workspace = Depends(workspace)):
    return (db.get('settings','rules',current.owner) or {}).get('value',Rules().model_dump())


@app.put('/api/rules')
def save_rules(payload: Rules, current: Workspace = Depends(personal_workspace)):
    db.put('settings',{'id':'rules','value':payload.model_dump()},current.owner)
    return payload


@app.get('/api/adapter-template')
def adapter_template(probability: bool=True):
    code='''"""DriftSentinel 本地表格二分类适配器（joblib / scikit-learn 示例）。"""
from pathlib import Path
from joblib import load

# 修改模型文件名；建议加载包含训练时预处理的完整 Pipeline。
# 模型文件与本适配器放在同一文件夹，路径同时适用于 Docker 和本地运行。
model = load(Path(__file__).parent / "model.joblib")

def predict(X):
    # X 是平台传入的 pandas DataFrame，不包含已选择的真实标签列。
    # 字段、类型、顺序和预处理须与训练时一致；返回长度为 len(X) 的类别数组。
    return model.predict(X)
'''
    if probability:
        code+='''
def predict_proba(X):
    # 模型必须支持 predict_proba；无此接口请选择“仅类别预测”模板。
    # 两列概率的第二列必须对应平台登记的正类，请检查 model.classes_ 顺序。
    # 也可改为返回一维正类概率，范围为 0–1，长度为 len(X)。
    return model.predict_proba(X)
'''
    filename='model_adapter_proba.py' if probability else 'model_adapter.py'
    return Response(code,media_type='text/plain; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="{filename}"'})


dist=db.ROOT/'dist'
if (dist/'assets').exists():
    app.mount('/assets',StaticFiles(directory=dist/'assets'),name='assets')


@app.get('/')
@app.get('/login', include_in_schema=False)
def index():
    if (dist/'index.html').exists():
        return FileResponse(dist/'index.html', headers={'Cache-Control':'no-store'})
    return {'message':'前端尚未构建。运行 npm run build，或在开发模式访问 http://127.0.0.1:5173','docs':'/docs'}
