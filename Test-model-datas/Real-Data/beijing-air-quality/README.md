# 北京多站点空气质量 · DriftSentinel 测试包

用同一套真实观测比较季节变化、站点差异、传感器缺测和模型性能。需要快速看趋势时，直接导入目录里的 **DriftSentinel-Beijing.zip**。只想自己从头跑时，使用单独的 CSV 和模型即可。

## 直接看 24 批趋势

1. 登录个人工作区，打开「设置 → 导入备份」，选择 **DriftSentinel-Beijing.zip**，保持「用备份中的规则替换当前监控规则」未勾选，点「恢复备份」。无需解压。`source/uci-501.zip` 是原始数据，不能在这里导入。
2. 打开「漂移趋势」，在「基准、模型与规则」中选择包含「北京空气 · 年度基准」和「北京空气 PM2.5 · 6h」的组，范围选「最近 30 批」。月份写在数据集名里，平台显示的检测时间是生成实验记录的时间。
3. 对照 **2015-08** 和 **2015-12**。两个月的部分气象字段相对全年基准都有较大偏移，但前者 F1 下降，后者上升。再看 **2017-02**，F1 已接近基准。
4. 在趋势页点「真实批次校准 → 全选批次 → 评估已选批次」。复现下方结果时只选原始的 24 个月，保持时间顺序，不混入额外试验。

备份包含 1 份基准、24 份待检测数据、1 个带映射的 ONNX 模型和 24 条已完成的实际对比。没有个人账户信息或自定义监控规则。已在临时工作区导入验证，并核对恢复前后校准结果一致。

**继续运行新实验**时，在「数据集」里把「北京空气 · 年度基准」设为「用作基准」，到「模型」对北京空气模型点「校验输出」，再点「用于实验」。恢复后模型显示「待校验」是平台的正常行为。查看已有结果不需要重新检测。为保留原有时间顺序，可在独立测试工作区做新实验。

## 推荐测试顺序

| 要检查的行为 | 基准与待检测文件 | 此次实测 |
| --- | --- | --- |
| 低漂移与误报 | `control/reference.csv` 对 `control/current.csv` | 最大字段 PSI 0.0067，F1 下降 0.31 个百分点 |
| 漂移伴随性能下降 | `datas/00_reference.csv` 对 `datas/06_current_2015-08.csv` | 基准 F1 0.7458，当月 0.6079 |
| 漂移但性能上升 | 同一年度基准对 `datas/10_current_2015-12.csv` | 当月 F1 0.8970 |
| 性能接近基准 | 同一年度基准对 `datas/24_current_2017-02.csv` | 当月 F1 0.7464 |
| 真实高缺失 | 同一年度基准对 `extras/gap_Tiantan_2014-05.csv` | 天坛站 481 行，SO2 缺失率约 56.55% |
| 地域变化 | 同一年度基准对 `extras/station_*.csv` 中任意一份 | 12 个站点各一份，查看站点类别及污染物分布 |
| 样本不足 | 同一年度基准对 `extras/small_120.csv` | 120 行，低于默认最少 200 行，检查警告及校准排除 |
| 缺少真实结果 | 同一年度基准对 `extras/without_labels.csv` | 4,488 行，待检测标签留空，仍有预测正类率，无 F1、AUC 和性能结论 |
| 同年不同日期 | 同一年度基准对 `extras/control_same_year.csv` | F1 0.7814，日期构成不同，仍可能触发字段告警 |

`control` 两份文件是把 `extras/control_same_year.csv` 用随机种子 501 分成互不交叠的 5,074 行和 5,075 行。两组共用同一批原始记录，不应重复计入独立批次数。`extras` 和 `control` 均在主 ZIP 之外。

## 手动接入

1. 在「数据集」添加 `datas/00_reference.csv`，角色选「基准数据」，标签选 `pm25_high_6h`，设为当前基准。添加一份月度 CSV，角色选「待检测数据」，选择同名标签。测试低漂移时改用上表的成对文件。
2. 「模型」里上传 `model/beijing_pm25_6h.onnx`。正类填 `1`，负类填 `0`。15 个输入分别对应同名列，类别输出 `output_label`，概率输出 `output_probability`，按正类键取值。完整映射见 `model/mapping.json`。保存并校验后用于实验。
3. 在「实验工作台 → 实际数据对比」选定刚才的数据和模型。要测试趋势，保持基准和规则不变，按 `01` 到 `24` 的顺序逐月运行。
4. 本机也可选 `model/beijing_pm25_6h.joblib`。它和 ONNX 是同一套权重，只需导入一种。Joblib 依赖匹配的 Python 环境，只加载自己信任的文件。训练依赖版本见 `reports/build.json`。

## 校准与压力测试的对照结果

默认规则按 F1 相对基准**下降至少 3 个百分点**判定性能受影响。24 个自然月共 204,367 行，9 批达到该条件，15 批未达到。前 12 批选阈值，其中 5 批受影响，后 12 批验证，其中 4 批受影响。

- 全局 PSI、显著性、缺失率、预测正类率变化这四类信号均未在选阈组同时达到检出率和误报率要求。界面没有给出这些推荐值是预期结果。
- 字段级 PSI 性能预警选出风速 `WSPM`，阈值约 0.1614。验证组检出 3 批，漏掉 1 批，误报 1 批，正确排除 7 批。这里只验证了 12 个月，相关性不能证明因果，阈值也不宜直接用于其他项目。
- 模拟压力测试使用年度基准全量数据，种子 501，开启三档强度，关闭组合。配置为 `PM25` 均值偏移 35%、`TEMP` 方差变化 50%、`wd` 中 NE 类别比例 55%、`PM25` 缺失 40%、`PM10` 极端值 10%。加上原始对照共 16 个场景。模拟结果和真实月度批次分开保存。

`reports/metrics.csv` 记录每月指标，`extras.csv`、`control.csv` 和 `stress.csv` 分别记录额外样本、低漂移对照和模拟测试。`f1Drop_pp` 以百分点表示，正数代表下降，其他比率以 0 到 1 表示。`reports/calibration.json` 提供原始校准返回值和规则，`reports/build.json` 记录来源、行数、抽样日期、填充值和依赖版本。

## 数据和模型的来历

[Song Chen (2017), Beijing Multi-Site Air Quality, UCI Machine Learning Repository](https://doi.org/10.24432/C5RK5G) 提供 2013 年 3 月至 2017 年 2 月北京 12 个站点的逐小时数据，共 420,768 行。污染物来自北京市环境监测中心，匹配的气象数据来自中国气象局。[UCI 数据说明](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data) · [下载原始 ZIP](https://archive.ics.uci.edu/static/public/501/beijing+multi+site+air+quality+data.zip)

原始任务为回归。为了测试 DriftSentinel 的二分类功能，本包用相同站点 **6 小时后**的实测 PM2.5 定义标签。达到或超过 75 µg/m³ 时 `pm25_high_6h = 1`，其余为 0。75 是本次练习选定的分界值，不能当作空气质量标准或健康建议。未来测量缺失时不补标签。

| 时间 | 用途 | 处理 |
| --- | --- | --- |
| 2013-03 至 2014-02 | 训练 | 103,295 行，只使用这个时段拟合预处理器和模型 |
| 2014-03 至 2015-02 | 年度基准和额外对照 | 每月抽 3 天作基准，共 10,114 行。另抽 3 天作同年对照。其余可用日期中按站点拆分，另留高缺失和小样本 |
| 2015-03 至 2017-02 | 24 个自然月 | 保留有真实标签且结果也在该月的记录，去掉月末跨月的 6 小时。单独保存未来时刻存在但观测缺失的无标签样本 |

数值输入为 `PM25`、`PM10`、`SO2`、`NO2`、`CO`、`O3`、`TEMP`、`PRES`、`DEWP`、`RAIN`、`WSPM`、`hour`。将原始 `PM2.5` 改名为 `PM25`。分类输入为风向 `wd`、站点 `station` 和日期推导的星期 `weekday`。不输入未来值、流水号和完整日期。数值缺失保留在 CSV 中，模型内部用训练期中位数填补。缺失风向记为 `unknown`，类别使用独热编码。

模型采用开源的 [scikit-learn HistGradientBoostingClassifier](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.HistGradientBoostingClassifier.html)，由 `prepare.py` 本地训练并导出，UCI 仅提供原始观测。原始数据和本包衍生数据、模型权重按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 提供，转载时请保留来源并说明改动。两个脚本使用本目录 `LICENSE` 中的 MIT 许可，scikit-learn 适用其 [BSD 许可](https://github.com/scikit-learn/scikit-learn/blob/main/COPYING)。

## 可选复现

直接导入不需要运行以下命令。在已安装本项目后端及测试依赖的 PowerShell 环境中，从仓库根目录执行。转换器安装在临时依赖目录中。

~~~powershell
$base = 'Test-model-datas/Real-Data/beijing-air-quality'
.venv/Scripts/python.exe -m pip install --target .pytest_cache/aq-converter --no-deps skl2onnx==1.21.0
$env:PYTHONPATH = "$PWD\.pytest_cache\aq-converter"
.venv/Scripts/python.exe "$base/prepare.py"
.venv/Scripts/python.exe "$base/pack.py"
~~~

`prepare.py` 校验随附原始文件的 SHA-256，重新生成 CSV 和模型。`pack.py` 使用项目的接口和临时目录重建备份，在另一个空账户恢复后验证校准结果，并测试额外场景。重建会覆盖本目录生成文件并产生新的记录编号和检测时间。`SHA256SUMS.txt` 只对应最初交付的版本。
