# DriftSentinel 特殊模型与数据样例

本目录有 12 组独立测试样例。每组的 `model/` 放模型，`datas/` 放基准和待检测 CSV。数据由固定随机种子生成，均为合成数据。

## 怎么测

1. 在「模型 → 接入模型」上传该组的 `model.joblib`。模型名称可填目录名，正类填 `1`，负类填 `0`。第 10 组选择 ONNX，上传 `model.onnx` 并确认输入、类别和概率映射。
2. 把 `baseline.csv` 导入为基准，把 `current.csv` 或表中指定的文件导入为待检测。除特意测试单类别或三分类的样例外，两份数据的真实标签列都选 `target`。
3. 先用基准做「校验输出」，通过后再在「实际数据对比」运行两份数据。第 04 和第 12 组也可用免登录本地工作区接入同目录的 `model_adapter.py`。

## 样例索引

| 目录 | 模型 | 测试步骤和观察点 |
|---|---|---|
| 01_mixed_pipeline_gb18030 | scikit-learn 逻辑回归 Pipeline，含缺失值填补、标准化和独热编码 | 用 `current_gb18030.csv`。中文表头、GB18030、分号分隔、列重排、缺失值和新类别同时出现。模型应完成对比。 |
| 02_sklearn_1_4_2 | 真实 scikit-learn **1.4.2** 随机森林 | 用 `baseline.csv` 和 `current.csv`。在其他版本下观察是否切到 1.4.2 再校验、运行。本机验证时成功复用了已有的兼容解释器。 |
| 03_lightgbm_dependency | 真实 LightGBM **4.6.0** 的 `LGBMClassifier` | 用 `baseline.csv` 校验。运行环境缺少 `lightgbm` 时，模型登记成功后会在校验阶段报告缺少模块。装有 4.6.0 的独立环境已验证两份数据均可预测。 |
| 04_custom_transformer | 自定义 `SignedLogTransformer` 与逻辑回归 Pipeline | 单上传 `model.joblib` 会缺少 `special_sensor_transform`。本地接入 `model_adapter.py` 时，保持三个文件相邻，可校验和运行。 |
| 05_unseen_category_after_50 | 严格独热编码与逻辑回归 | 用 `baseline.csv` 校验，再运行 `current_unseen_after_50.csv`，新类别从第 73 条数据开始出现。也可用 `baseline_unseen_after_50.csv` 校验，再配 `current_clean.csv`。两个案例的前 50 行校验都会通过，完整对比时才遇到新类别。 |
| 06_positional_features | 用无字段名 NumPy 数组训练的逻辑回归 | 先用标准 `baseline.csv` 和 `current.csv`，然后把基准换成 `baseline_swapped.csv`。只换 `current_swapped.csv` 时，平台会按基准列名对齐。换基准后，两列的含义错位，待检测 F1 从约 0.969 降到 0.478，实验仍会完成。 |
| 07_three_class_tree | 真正的三分类决策树，类别为 0、1、2 | 上传模型并用 `baseline.csv` 校验，检查二分类限制提示。CSV 里有三种标签，自动标签候选筛选可能留空。 |
| 08_linear_svc_without_proba | 线性 SVM，含标准化和 `decision_function` | 用标准两份 CSV。应能完成对比并计算 F1，AUC 和 ROC 会显示不可用。 |
| 09_csv_boundaries | 二分类逻辑回归对照模型 | 先用标准两份 CSV 跑通，再逐个替换待检测文件。各变体说明见下文。 |
| 10_onnx_named_inputs | ONNX 逻辑回归，opset 17，有两个具名输入 | 将基准中的 `power` 和 `load` 分别映射到同名输入。类别输出选 `label`，概率输出选 `probabilities`，正类位于第 2 列。两批真实标签均选 `target`。 |
| 11_leading_zero_category | 严格编码字符串工位编号的逻辑回归 Pipeline | 训练按字符串处理 `001`、`007`、`021`。导入后自动数值转换把它们变成 1、7、21，校验时报出含 `isnan` 的类型错误。 |
| 12_invalid_probability_shape | 二分类逻辑回归，以及输出形状故障的 Python 适配器 | 直接上传 `model.joblib` 可作为对照。在本地接入同目录的 `model_adapter.py`，它的 `predict` 返回正常类别，`predict_proba` 故意返回三列。校验应提示概率形状错误。 |

## 09 组的数据变体

| 待检测文件 | 检查点 |
|---|---|
| `current.csv` | 标准对照，应完成实验并返回性能指标。 |
| `current_29_rows.csv` | 导入阶段应提示至少需要 30 行。 |
| `current_50001_rows.csv` | 导入阶段应提示最多支持 50,000 行。 |
| `current_201_columns.csv` | 导入阶段应提示最多支持 200 列。 |
| `current_duplicate_header.csv` | 两个表头去除首尾空格后同名，应在导入阶段拒绝。 |
| `current_missing_field.csv` | 已少了 `load`，应在配置或提交对比时指出该字段。 |
| `current_numeric_text_after_50.csv` | `power` 第 76 条含 `sensor_offline`。应在提交对比时提示该列无法转为数值。 |
| `current_single_class.csv` | 把真实标签手动选为 `target`。只有正类，仍可查看漂移和预测分布，待检测侧性能指标会显示不可用。 |

## 版本信息

- 第 02 组使用 Python 3.12.4、scikit-learn 1.4.2、NumPy 1.26.4、pandas 2.1.4、joblib 1.4.2 训练并保存。
- 其余 scikit-learn 样例使用 Python 3.12.4、scikit-learn 1.9.1、NumPy 2.5.5、pandas 2.3.3、joblib 1.6.0。
- 第 03 组使用 LightGBM 4.6.0。第 10 组通过 ONNX 1.23.2 的结构检查，并用 ONNX Runtime 1.32.0 的 CPU 后端验证预测。
