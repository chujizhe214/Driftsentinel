# GitHub 公开模型与数据兼容性测试

这里有五组独立样例。`model/` 保存模型和可用的本地适配器，`datas/` 保存数据文件。XGBoost、CatBoost、决策树和 Ridge 是用公开数据本地训练的。MNIST 模型和它的输入输出张量来自 ONNX Model Zoo。实验通过 DriftSentinel 的数据上传、登记模型、校验输出和实际数据对比接口运行，测试记录写入临时工作区。

| 样例 | 文件及真实标签 | 接入结果 |
| --- | --- | --- |
| `01_xgboost_sparse` | XGBoost 2.1.4。官方 Agaricus LIBSVM 数据转换为 126 个指示字段，保留上游训练集，官方测试集拆为 800 行基准、811 行待检测。标签 `target`。 | 安装 XGBoost 后，`.joblib` 和 `.ubj` 加本地适配器均完成对比。直接上传 `.ubj` 被拒绝。额外用 `.joblib` 把 `0` 作为正类、`1` 作为负类，F1 和 AUC 与直接推理一致。 [XGBoost 官方示例数据](https://github.com/dmlc/xgboost/tree/master/demo/data) |
| `02_catboost_mixed` | CatBoost 1.2.10，Titanic 实际记录，200 行基准、201 行待检测。标签 `Survived`，正类 `1`、负类 `0`。 | 原始 CSV 里的类别空值使直接 `.joblib` 校验失败。使用 `baseline_prepared.csv` 和 `current_prepared.csv` 可通过，或用 `.cbm` 加本地适配器在原始 CSV 上运行。两种通过方式的 F1 和 AUC 一致。直接上传 `.cbm` 被拒绝。 [Titanic 数据](https://github.com/datasciencedojo/datasets/blob/master/titanic.csv) · [CatBoost](https://github.com/catboost/catboost) |
| `03_sklearn_wine_multiclass` | 真实 Wine 数据上的三分类决策树，标签 `target` 有 `0`、`1`、`2`。 | `.joblib` 可以登记，输出校验明确提示当前只支持二分类。 [Wine 数据源](https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/datasets/data/wine_data.csv) |
| `04_sklearn_diabetes_regression` | 真实糖尿病进展数据上的 Ridge 回归，`target` 为连续量。 | `.joblib` 可以登记，输出校验返回预测类别与配置不一致。界面提示没有具体说这是回归模型限制。 [scikit-learn 数据目录](https://github.com/scikit-learn/scikit-learn/tree/main/sklearn/datasets/data) |
| `05_onnx_mnist_image` | 上游 `mnist-12.onnx` 输入为 `[1,1,28,28]` 张量，输出为 10 个类别分数。 | ONNX Runtime 1.32.0 的 CPU 推理与上游输出张量吻合。平台上传入口拒绝 `.onnx`。把官方样本重复 30 次展成 784 列时，平台在分隔符识别处就返回通用 CSV 格式错误。完整 CSV 已独立读出 30 行、每行 784 列。平台的列数上限为 200。 [MNIST Model Zoo](https://github.com/onnx/models/tree/main/validated/vision/classification/mnist) |

项目默认 Python 环境的 XGBoost 和 CatBoost `.joblib` 均可登记，校验分别报缺少 `xgboost`、`catboost`。安装了这两项的隔离测试环境中，两种模型均完成实际对比。另用 HTTPS 公开工作区配置测试了已登录账号，`.joblib` 和本地适配器登记均返回 403。运行时版本、文件来源、SHA-256 和 API 结果见 [results.json](results.json)。

四个成功完成的实际对比都把平台的 F1、AUC 和相同批次的直接推理结果做了核对。Titanic 原始数据和预处理数据包含相同的记录。MNIST 的 30 行宽表是重复同一个真实样本得到的输入格式测试文件。

## 公开站点用户复测

使用项目默认环境和公开 HTTPS 工作区配置，注册并登录测试账号。XGBoost、Titanic 原始数据、Wine 和糖尿病回归的基准及待检测 CSV 均可上传，四组都完成了字段漂移对比和报告导出。上传对应的第三方 `.joblib` 均返回 403，可选模型列表仅有内置银行模型。用与内置模型匹配的银行数据测试时，平台正常计算了两批数据的性能指标。

本地通过的模型测试包含额外准备。测试脚本将 XGBoost 的 LIBSVM 转成 CSV 并导出模型，测试环境预先安装了 XGBoost 和 CatBoost。Titanic 的类别空值由测试脚本生成的已处理 CSV 或本地适配器填充。ONNX 验证使用另装的 ONNX Runtime，在平台外读取官方张量。平台在可用的接入路径中负责上传、字段对齐、输出校验、运行对比，以及计算模型和漂移指标。公开环境结果的验收范围是网页登录后的数据对比和内置模型推理。

可使用独立的 Python 3.12 环境复现。成功运行使用 scikit-learn 1.9.1、pandas 2.3.3、NumPy 1.26.4 和 `ml-dtypes 0.5.4`。XGBoost 的原生 `.ubj` 通过 `Booster.save_model()` 导出。XGBoost 2.1.4 的 sklearn 封装在本次搭配的 scikit-learn 1.9.1 中直接调用 `save_model()` 时缺少 `_estimator_type`。

```powershell
python -m pip install -r requirements.txt numpy==1.26.4 pandas==2.3.3 scikit-learn==1.9.1 xgboost==2.1.4 catboost==1.2.10 onnx==1.23.2 onnxruntime==1.32.0 ml-dtypes==0.5.4
python Test-model-datas/GitHub-Special/check_github_models.py
```
