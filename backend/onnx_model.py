"""CPU inference for self-contained tabular ONNX classifiers."""

import math
from pathlib import Path

import numpy as np
import onnx
import pandas as pd
from google.protobuf.descriptor import FieldDescriptor


DTYPES = {
    'tensor(float)': np.float32, 'tensor(double)': np.float64,
    'tensor(int64)': np.int64, 'tensor(int32)': np.int32,
    'tensor(string)': object, 'tensor(bool)': np.bool_,
}
CLASS_TYPES = {'tensor(int64)', 'tensor(int32)', 'tensor(string)', 'tensor(bool)'}
FLOAT_TYPES = {'tensor(float)', 'tensor(double)'}
BATCH_SIZE = 512


def check_graph(model):
    if model.functions or model.training_info:
        raise ValueError('请选择仅包含标准推理算子的 ONNX 文件。')
    pending = [model.graph]
    while pending:
        message = pending.pop()
        if isinstance(message, onnx.TensorProto) and (message.external_data or message.data_location):
            raise ValueError('ONNX 权重须保存在同一个文件内，请在导出时合并外部权重。')
        if isinstance(message, onnx.NodeProto):
            if message.domain not in ('', 'ai.onnx', 'ai.onnx.ml') or message.op_type in ('Loop', 'Scan'):
                raise ValueError(f'当前服务不支持此 ONNX 算子：{message.op_type}。')
        for field, value in message.ListFields():
            if field.type == FieldDescriptor.TYPE_MESSAGE:
                if field.is_repeated:
                    pending.extend(value)
                else:
                    pending.append(value)


def session_for(path):
    import onnxruntime as ort

    if not path.is_file():
        raise ValueError('找不到 ONNX 文件，请重新上传。')
    try:
        content = path.read_bytes()
        graph = onnx.load_model_from_string(content)
    except Exception as error:
        raise ValueError('无法读取 ONNX，请检查文件是否完整。') from error
    check_graph(graph)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    try:
        return ort.InferenceSession(content, sess_options=options, providers=['CPUExecutionProvider'])
    except Exception as error:
        raise ValueError('当前 CPU 推理环境无法加载此 ONNX。请检查模型算子、导出版本和输入形状。') from error


def input_width(item):
    shape = item.shape
    if (item.type not in DTYPES or not shape or len(shape) not in (1, 2)
            or isinstance(shape[0], int) and shape[0] != 1):
        raise ValueError(f'输入「{item.name}」需要一维或二维表格张量，批次维应为动态或 1。')
    width = 1 if len(shape) == 1 else shape[1]
    if not isinstance(width, int) or not 1 <= width <= 200:
        raise ValueError(f'输入「{item.name}」需要固定的表格列数，支持 1–200 列。')
    return width


def output_kind(item):
    if item.type.startswith('seq(map(') and ',tensor(float)' in item.type:
        return 'probability_map'
    shape = item.shape
    if not shape:
        return None
    vector = len(shape) == 1 or len(shape) == 2 and shape[1] == 1
    if vector and item.type in CLASS_TYPES:
        return 'class'
    if item.type in FLOAT_TYPES:
        if vector:
            return 'probability_vector'
        if len(shape) == 2 and (shape[1] == 2 or not isinstance(shape[1], int)):
            return 'probability_matrix'
    return None


def inspect_session(session):
    inputs = [{'name': entry.name, 'type': entry.type, 'width': input_width(entry)} for entry in session.get_inputs()]
    if not inputs or sum(item['width'] for item in inputs) > 200:
        raise ValueError('请选择含 1–200 个输入字段的表格模型。')
    outputs = [{'name': entry.name, 'kind': kind} for entry in session.get_outputs()
               if (kind := output_kind(entry))]
    if not any(item['kind'] == 'class' for item in outputs):
        raise ValueError('模型须提供每行一个类别值的输出。')
    return {'inputs': inputs, 'outputs': outputs}


def validate_mapping(info, mapping):
    if set(mapping.inputs) != {item['name'] for item in info['inputs']}:
        raise ValueError('请为每个 ONNX 输入指定 CSV 字段。')
    fields = []
    for item in info['inputs']:
        columns = mapping.inputs[item['name']]
        if len(columns) != item['width']:
            raise ValueError(f'输入「{item["name"]}」须选择 {item["width"]} 列。')
        if len(set(columns)) != len(columns):
            raise ValueError(f'输入「{item["name"]}」内不能重复选择同一列。')
        fields.extend(columns)
        for field in columns:
            if field in mapping.fill:
                value = mapping.fill[field]
                if not value.strip():
                    raise ValueError(f'字段「{field}」的固定填充值不能为空。')
                convert(pd.Series([value]), item['type'], field)
    if set(mapping.fill) - set(fields):
        raise ValueError('填补规则须对应模型输入字段。')
    outputs = {item['name']: item['kind'] for item in info['outputs']}
    if outputs.get(mapping.class_output) != 'class':
        raise ValueError('请选择模型的类别输出。')
    kind = outputs.get(mapping.probability_output)
    if mapping.probability_output and (kind is None or kind == 'class'):
        raise ValueError('请选择有效的模型概率输出。')
    if (kind == 'probability_matrix') != (mapping.probability_column is not None):
        raise ValueError('两列概率输出须指定正类所在列。')
    return list(dict.fromkeys(fields))


def convert(series, tensor_type, field):
    dtype = DTYPES[tensor_type]
    missing = series.isna().to_numpy()
    if dtype is object:
        if missing.any():
            raise ValueError(f'字段「{field}」存在缺失值，请配置与训练一致的固定填充值。')
        return series.map(str).to_numpy(dtype=object)
    if dtype is np.bool_:
        values = series.astype(str).str.lower().map({'true': True, 'false': False, '1': True, '0': False})
        if values.isna().any():
            raise ValueError(f'字段「{field}」须为布尔值 true/false 或 1/0，请检查空值及字段映射。')
        return values.to_numpy(dtype=dtype)
    numbers = pd.to_numeric(series, errors='coerce')
    if (numbers.isna().to_numpy() & ~missing).any():
        raise ValueError(f'字段「{field}」含非数值内容，请检查字段映射或填充值。')
    if np.issubdtype(dtype, np.integer):
        bounds = np.iinfo(dtype)
        if missing.any() or any(not math.isfinite(value) or int(value) != value or
                                not bounds.min <= int(value) <= bounds.max for value in numbers):
            raise ValueError(f'字段「{field}」须为范围内的整数，请检查空值及字段映射。')
    with np.errstate(over='ignore'):
        values = numbers.to_numpy(dtype=dtype)
    if np.issubdtype(dtype, np.floating) and np.isinf(values).any():
        raise ValueError(f'字段「{field}」有超出模型数值范围的内容。')
    return values


def load_model(path, mapping, positive_class, negative_class):
    session = session_for(Path(path))
    info = inspect_session(session)
    outputs = {item['name']: item['kind'] for item in info['outputs']}
    probability_kind = outputs.get(mapping['probability_output'])
    names = [mapping['class_output']]
    if probability_kind:
        names.append(mapping['probability_output'])
    inputs = session.get_inputs()
    batch_size = 1 if any(entry.shape[0] == 1 for entry in inputs) else BATCH_SIZE

    def predict(frame):
        feeds = {}
        for entry in inputs:
            data = []
            for field in mapping['inputs'][entry.name]:
                if field not in frame:
                    raise ValueError(f'模型缺少输入字段：{field}')
                series = frame[field]
                if field in mapping['fill']:
                    series = series.astype(object).where(series.notna(), mapping['fill'][field])
                data.append(convert(series, entry.type, field))
            feeds[entry.name] = data[0] if len(entry.shape) == 1 else np.column_stack(data)

        classes, probabilities = [], []
        for start in range(0, len(frame), batch_size):
            stop = min(start + batch_size, len(frame))
            try:
                raw = session.run(names, {name: value[start:stop] for name, value in feeds.items()})
            except Exception as error:
                raise ValueError('ONNX 推理失败。请检查基准/待检测数据的字段、类型和缺失值处理。') from error
            expected = stop - start
            if raw[0].shape not in ((expected,), (expected, 1)):
                raise ValueError('ONNX 类别输出须与输入样本逐行对应。')
            classes.append(raw[0].reshape(-1))
            if probability_kind == 'probability_map':
                pairs = [{str(key): value for key, value in entry.items()} for entry in raw[1]]
                if len(pairs) != expected or any(set(entry) != {positive_class, negative_class} for entry in pairs):
                    raise ValueError('ONNX 概率输出的类别键与设置的正负类不一致。')
                probabilities.append(np.array([entry[positive_class] for entry in pairs]))
            elif probability_kind == 'probability_matrix':
                if raw[1].shape != (expected, 2):
                    raise ValueError('ONNX 概率输出须为与样本等长的两列。')
                probabilities.append(raw[1][:, mapping['probability_column']])
            elif probability_kind:
                if raw[1].shape not in ((expected,), (expected, 1)):
                    raise ValueError('ONNX 概率输出须与输入样本逐行对应。')
                probabilities.append(raw[1].reshape(-1))
        return np.concatenate(classes), np.concatenate(probabilities) if probability_kind else None

    return predict
