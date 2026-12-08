"""Load and run one model in the Python environment selected by the backend."""

import importlib.util
import os
import pickle
import sys
import warnings
from pathlib import Path

# Bound native allocations before loading numerical libraries on the deployment platform.
if sys.platform == 'linux' and len(sys.argv) > 2 and sys.argv[2] in ('onnx', 'onnx-inspect'):
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    memory_limit = 2 * 1024**3
    resource.setrlimit(resource.RLIMIT_AS, (memory_limit if soft < 0 else min(memory_limit, soft), hard))

import numpy as np
import pandas as pd
from sklearn.exceptions import InconsistentVersionWarning


def load_model(path, kind, positive_class, negative_class):
    if not path.is_file():
        raise ValueError('找不到模型文件，请检查接入时的文件位置。')
    sys.path.insert(0, str(path.parent))
    if kind == 'adapter':
        spec = importlib.util.spec_from_file_location('driftsentinel_adapter', path)
        model = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(model)
    else:
        from joblib import load

        model = load(path)

    if not callable(getattr(model, 'predict', None)):
        raise ValueError('模型必须提供可调用的 predict(X) 函数。')
    probability = getattr(model, 'predict_proba', None)
    features = getattr(model, 'feature_names_in_', None) if kind == 'joblib' else None
    classes = getattr(model, 'classes_', None) if kind == 'joblib' else None
    positive_column = 1
    if classes is not None:
        labels = [str(int(value)) if isinstance(value, (float, np.floating)) and value.is_integer()
                  else str(value) for value in classes]
        if set(labels) != {positive_class, negative_class} or len(labels) != 2:
            raise ValueError('请选择二分类模型，并填写模型训练时使用的正类和负类值。')
        positive_column = labels.index(positive_class)

    def predict(frame):
        if features is not None:
            missing = [name for name in features if name not in frame]
            if missing:
                raise ValueError('模型缺少输入字段：' + '、'.join(missing))
            frame = frame.loc[:, features]
        predicted = np.asarray(model.predict(frame.copy()))
        if not callable(probability):
            return predicted, None
        raw = np.asarray(probability(frame.copy()), dtype=float)
        if raw.ndim == 1:
            return predicted, raw
        if raw.ndim == 2 and raw.shape[1] == 2:
            return predicted, raw[:, positive_column]
        raise ValueError('predict_proba 必须返回 (n,) 或 (n, 2)，适配器的第二列应为正类概率。')

    return predict


def main():
    # Keep model and native-library prints away from the response stream.
    with os.fdopen(os.dup(sys.stdout.fileno()), 'wb') as response:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

        def send(status, value=None):
            pickle.dump((status, value), response)
            response.flush()

        try:
            warnings.filterwarnings('error', category=InconsistentVersionWarning)
            path, kind, positive_class, negative_class = sys.argv[1:]
            if kind == 'onnx-inspect':
                from onnx_model import inspect_session, session_for

                send('ok', inspect_session(session_for(Path(path))))
                return
            if kind == 'onnx':
                from onnx_model import load_model as load_onnx_model

                mapping = pickle.load(sys.stdin.buffer)
                predict = load_onnx_model(path, mapping, positive_class, negative_class)
            else:
                predict = load_model(Path(path), kind, positive_class, negative_class)
            send('ready')
            while True:
                try:
                    frame = pickle.load(sys.stdin.buffer)
                except EOFError:
                    break
                columns, index, values = frame
                data = {name: pd.Series(items, dtype=dtype) for name, dtype, items in values}
                frame = pd.DataFrame(data, columns=columns)
                frame.index = pd.RangeIndex(*index) if isinstance(index, tuple) else index
                send('ok', predict(frame))
        except InconsistentVersionWarning as error:
            send('version', error.original_sklearn_version)
        except Exception as error:
            send('error', str(error))


if __name__ == '__main__':
    main()
