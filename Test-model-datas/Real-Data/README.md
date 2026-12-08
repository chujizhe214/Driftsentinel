# DriftSentinel 真实数据对比

使用两套 GitHub 公开数据、两份重新训练的 `.joblib` 模型和六组按时间划分的真实对比。测试在隔离的本机账号工作区运行，调用 CSV 导入、模型上传和输出校验、实际数据对比及报告导出接口。用 scikit-learn 重新计算混淆矩阵、F1 和 AUC，用 SciPy 独立复核 BH 校正，并逐字段对照缺失率与告警。每组对比使用准备后的完整批次。另用 Chrome 抽查 9 月航班和 2009 年企鹅的 F1、告警提示、BH 校正后 p 值以及字段分布图。

## 数据与模型来源

| 数据 | 原始记录 | 训练与评估划分 | 二分类标签 |
| --- | --- | --- | --- |
| NYC Flights | 美国交通统计局的纽约地区三座机场 2013 年航班记录。原表 336,776 行，其中 327,346 行有实际到达延误时长。 | 1–6 月训练，7 月为固定基准，8–12 月各为一个待检测批次。 | `arrived_15min_late`，实际到达延误至少 15 分钟为 `1`。 |
| Palmer Penguins | Palmer Station LTER 的南极野外观测，公开数据为 CC0，原表 344 行。 | 2007 年训练，2008 年为基准，2009 年为待检测批次。 | `is_adelie`，观测到的物种是阿德利企鹅时为 `1`。 |

- 航班原始来源和 GitHub CSV 镜像。[nycflights13](https://github.com/tidyverse/nycflights13) · [BTS 字段来源](https://vincentarelbundock.github.io/Rdatasets/doc/nycflights13/flights.html) · [Rdatasets CSV](https://github.com/vincentarelbundock/Rdatasets/blob/master/csv/nycflights13/flights.csv)
- 企鹅数据由 Horst、Hill 和 Gorman 整理发布，原始研究观测来自 Gorman 与 Palmer Station LTER。[palmerpenguins](https://github.com/allisonhorst/palmerpenguins) · [数据版本](https://github.com/allisonhorst/palmerpenguins/blob/8957207b78d6ccd1b4654a9dd9c9041b657478ab/inst/extdata/penguins.csv)
- 两个模型都采用 scikit-learn 的混合字段预处理和逻辑回归流程，分别使用 160,678 条航班和 110 条企鹅观测重新训练。预处理也只在训练批次上拟合。航班模型使用计划时刻、星期、航司、机场和距离等起飞前可获得的字段。企鹅模型使用喙长、喙深、鳍长和体重。[scikit-learn 开源训练示例](https://scikit-learn.org/stable/auto_examples/compose/plot_column_transformer_mixed_types.html) · [GitHub 源代码](https://github.com/scikit-learn/scikit-learn/blob/main/examples/compose/plot_column_transformer_mixed_types.py)

## 实际检测结果

默认 PSI 预警为 `≥ 0.20`，严重为 `≥ 0.30`。BH 校正后 p 值 `< 0.05`、缺失率 `> 10%` 触发相应字段检测。F1 下降达到 3 个百分点触发性能告警。

| 基准 → 待检测 | 基准 / 待检测行数 | F1 | 最大 PSI | PSI / BH p 值 / 缺失率触发字段数 |
| --- | ---: | ---: | ---: | ---: |
| 航班 2013-07 → 08 | 28,293 / 28,756 | 0.533 → 0.443 | 0.0423 | 0 / 1 / 0 |
| 航班 2013-07 → 09 | 28,293 / 27,010 | 0.533 → 0.305 | 0.0217 | 0 / 7 / 0 |
| 航班 2013-07 → 10 | 28,293 / 28,618 | 0.533 → 0.363 | 0.0204 | 0 / 7 / 0 |
| 航班 2013-07 → 11 | 28,293 / 26,971 | 0.533 → 0.341 | 0.0251 | 0 / 7 / 0 |
| 航班 2013-07 → 12 | 28,293 / 27,020 | 0.533 → 0.465 | 0.0222 | 0 / 7 / 0 |
| 企鹅 2008 → 2009 | 114 / 120 | 0.980 → 0.981 | 0.3287 | 3 / 0 / 0 |

- 航班五个月均触发 F1 下降告警。9 月下降约 22.7 个百分点，实际延误正类占比从 32.2% 变为 13.7%。五个月都有 BH p 值告警，其中每月均包含 `weekday`。两个月覆盖的星期构成可能不同，告警只能说明字段分布有差异。五个航班批次均为 F1 下降达标批次，因此这组对比无法估计航班正常月份的告警率。
- 企鹅的喙长 PSI `0.3287` 触发严重告警，体重和喙深也触发 PSI 预警。F1 基本持平。两批样本均少于默认的 200 行，结果页面显示小样本提醒。
- 航班 CSV 排除了缺少延误标签的记录。两套数据都没有字段超过默认缺失率阈值，本轮验证了缺失率计算和无告警分支。高缺失率触发分支仍由受控测试覆盖。

## 用真实基准补测模拟校准

仅用 7 月航班数据创建两组各 3,000 行的分层样本，运行预设压力场景。PSI 与 p 值未选出候选。缺失率 `> 30%` 在选阈组检出 1/2 个 F1 下降达标场景，在留出组仅检出 1/3，未通过复测，最终三项都没有推荐值。本轮实际对比继续使用默认规则。8–12 月数据只用于实测。

## 在工作台复现

1. 在支持 `.joblib` 上传的工作区，登记对应目录 `model/` 的文件，正类填 `1`，负类填 `0`。本次使用 Python `3.12.4` 和 scikit-learn `1.9.1`。
2. 将对应目录 `datas/reference_*.csv` 设为基准，将 `datas/current_*.csv` 设为待检测数据，两份都选择上表标签。
3. 用基准数据校验模型输出，打开「实际数据对比」，选择两份数据及该模型并运行。工作台显示性能指标、BH 校正后 p 值和字段分布。Markdown 导出中的 `p 值` 列记录原始值，完整结果 JSON 的 `adjustedPvalue` 为告警使用的校正值。

各模型的 `reports/` 保存接口返回的完整结果及 Markdown 导出。根目录的 `results.json` 汇总各批次结果和 7 月压力校准。实验 ID 来自隔离测试库。手动清空与真实高缺失率的后续测试见[缺失率验证](missing-rate-report.md)。可从项目根目录运行以下命令，重新从数据源训练并运行 API 核对。

```powershell
.venv/Scripts/python.exe Test-model-datas/Real-Data/run_real_data_checks.py
```
