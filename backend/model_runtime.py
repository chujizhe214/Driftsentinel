"""Select and cache a compatible Python runtime for each trusted external model."""

import os
import pickle
import re
import subprocess
import sys
import sysconfig
import time
from contextlib import ExitStack
from importlib.metadata import version
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread

import numpy as np
import pandas as pd

from . import storage

INSTALL_LOCK = Lock()
WORKER = Path(__file__).with_name('model_worker.py')


def check_cancelled(cancelled):
    if cancelled():
        raise InterruptedError('实验已取消')


def install(command, cancelled):
    with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as process:
        deadline = time.monotonic() + 300
        try:
            while True:
                check_cancelled(cancelled)
                if time.monotonic() >= deadline:
                    raise ValueError('准备模型环境超时，请检查网络连接后重试。')
                try:
                    _, error = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        if process.returncode:
            if any(message in error for message in (b'Read timed out', b'ConnectionError', b'Retry', b'SSLError')):
                raise ValueError('无法连接依赖包源，请检查网络后重试。')
            if b'No matching distribution' in error or b'Could not find a version' in error:
                raise ValueError('当前 Python 或系统没有可用的依赖安装包。请确认模型保存时使用的 Python 和 scikit-learn 版本。')
            raise ValueError('无法安装模型环境，请检查包源和网络连接后重试。')


def compatible_python(target, progress, cancelled):
    if not re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:(?:rc|a|b)[0-9]{1,3}|\.post[0-9]{1,3})?', target):
        raise ValueError('模型记录的 scikit-learn 版本无法自动安装，请向模型提供方确认依赖。')
    base_python = Path(sys._base_executable)
    if sys.prefix != sys.base_prefix and base_python.is_file():
        try:
            probe = subprocess.run(
                [str(base_python), '-E', '-c', 'import pandas, sklearn; print(sklearn.__version__)'],
                capture_output=True, timeout=15,
            )
            if probe.returncode == 0 and probe.stdout.strip() == target.encode('ascii'):
                return base_python
        except (OSError, subprocess.TimeoutExpired):
            pass

    pandas_version = version('pandas')
    release = tuple(int(part) for part in re.match(r'\d+\.\d+\.\d+', target)[0].split('.'))
    numpy_requirement = 'numpy>=1.26,<2' if release < (1, 5, 0) else 'numpy>=1.26,<3'
    platform = sysconfig.get_platform()
    cache_key = f'{sys.implementation.cache_tag}-{platform}-{target}-pd{pandas_version}-{numpy_requirement[5:]}'
    # Use a portable directory name on Windows.
    folder = storage.DATA_DIR / 'model-runtimes' / re.sub(r'[^\w.-]', '_', cache_key)
    executable = folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    ready = folder / '.ready'
    while not INSTALL_LOCK.acquire(timeout=0.25):
        check_cancelled(cancelled)
    try:
        check_cancelled(cancelled)
        if not (ready.is_file() and executable.is_file()):
            progress(5, f'首次准备模型环境 · scikit-learn {target}')
            try:
                install([sys.executable, '-E', '-m', 'venv', str(folder)], cancelled)
                install([
                    str(executable), '-E', '-m', 'pip', '--disable-pip-version-check',
                    'install', '--no-input', '--only-binary=:all:', '--progress-bar=off', '--retries=2', '--quiet',
                    f'scikit-learn=={target}', f'pandas=={pandas_version}', numpy_requirement,
                ], cancelled)
            except ValueError as error:
                raise ValueError(f'准备 scikit-learn {target} 失败。{error}') from error
            ready.touch()
    finally:
        INSTALL_LOCK.release()
    return executable


class Worker:
    def __init__(self, executable, model, cancelled, isolated=False, timeout=180):
        arguments = [str(executable), *(['-E'] if isolated else []), str(WORKER),
                     model['path'], model['kind'], model['positiveClass'], model['negativeClass']]
        env = None
        if model['kind'] in ('onnx', 'onnx-inspect'):
            env = {**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'}
        self.process = subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env)
        self.cancelled = cancelled
        self.timeout = timeout
        self.responses = Queue()
        Thread(target=self.read, daemon=True).start()
        if model['kind'] == 'onnx':
            Thread(target=self.send, args=(model['onnxMapping'],), daemon=True).start()

    def read(self):
        try:
            while True:
                self.responses.put(pickle.load(self.process.stdout))
        except (EOFError, OSError, ValueError, pickle.UnpicklingError):
            self.responses.put(('error', '模型进程已退出，请检查模型文件和所需依赖。'))

    def send(self, payload):
        try:
            pickle.dump(payload, self.process.stdin)
            self.process.stdin.flush()
        except (OSError, ValueError):
            self.responses.put(('error', '无法向模型进程传送预测数据。'))

    def receive(self):
        deadline = time.monotonic() + self.timeout
        while True:
            check_cancelled(self.cancelled)
            if time.monotonic() >= deadline:
                raise ValueError('模型加载或预测超时。')
            try:
                status, value = self.responses.get(timeout=0.25)
                break
            except Empty:
                pass
        if status == 'error':
            raise ValueError(value)
        return status, value

    def predict(self, frame):
        # Pass column values and dtypes independently of NumPy and pandas pickle internals.
        index = frame.index
        index = (index.start, index.stop, index.step) if isinstance(index, pd.RangeIndex) else index.tolist()
        values = [(name, str(column.dtype), column.tolist()) for name, column in frame.items()]
        Thread(target=self.send, args=((frame.columns.tolist(), index, values),), daemon=True).start()
        return self.receive()

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


class ModelRuntime(ExitStack):
    def __init__(self, model, progress, cancelled):
        super().__init__()
        self.model = model
        self.progress = progress
        self.cancelled = cancelled
        self.version = version('scikit-learn')
        self.isolated = False
        self.worker = None

    def start(self, target=None):
        check_cancelled(self.cancelled)
        executable = sys.executable if target is None else compatible_python(target, self.progress, self.cancelled)
        worker = Worker(executable, self.model, self.cancelled, isolated=target is not None)
        with ExitStack() as startup:
            startup.callback(worker.close)
            status, value = worker.receive()
            if status == 'ready':
                self.callback(startup.pop_all().close)
                self.worker = worker
                if target is not None:
                    self.version = target
                    self.isolated = True
                return
        if target is None:
            self.start(value)
        else:
            raise ValueError(f'模型需要多个 scikit-learn 版本（{target}、{value}），请提供在同一环境保存的模型。')

    def predict(self, frame):
        status, result = self.worker.predict(frame)
        if status == 'version':
            if self.isolated:
                raise ValueError(f'适配器还需要 scikit-learn {result}，请提供在同一环境保存的模型。')
            self.start(result)
            status, result = self.worker.predict(frame)
            if status == 'version':
                raise ValueError(f'适配器还需要 scikit-learn {result}，请提供在同一环境保存的模型。')
        classes, proba = result
        return np.asarray(classes), None if proba is None else np.asarray(proba, dtype=float)
