<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ChartConfiguration } from 'chart.js'
import type { Experiment, Metrics } from '../types'
import { number, percent } from '../api'
import { chartPalette } from '../chartPalette'
import { experimentConclusion } from '../experimentConclusion'
import Chart from './Chart.vue'
import FieldDriftReport from './FieldDriftReport.vue'
import HelpTip from './HelpTip.vue'
import Icon from './Icon.vue'
const props = defineProps<{ experiment: Experiment; compact?: boolean }>()
const emit = defineEmits<{ calibrate: [] }>()
const result = computed(() => props.experiment.result!)
const conclusion = computed(() => experimentConclusion(props.experiment))
const demoBaseline = computed(() => Boolean(result.value.baseline?.metrics) &&
  props.experiment.request.dataset_id === 'bank-reference' &&
  props.experiment.request.model_id === 'bank-logistic-v1' &&
  props.experiment.request.label === 'y')
const selectedId = ref('')
const scenarioSort = ref<'f1Drop' | 'maxPsi'>('f1Drop')
const scenarioSortDirection = ref<'ascending' | 'descending'>('descending')
const comparing = computed(() => props.experiment.request.mode === 'compare')
const imported = computed(() => !!props.experiment.request.predictions)
watch(
  () => props.experiment.id,
  () => {
    const scenarios = props.experiment.result?.scenarios.filter((s) => s.type !== 'control') || []
    selectedId.value =
      [...scenarios].sort((a, b) => (b.f1Drop ?? b.maxPsi) - (a.f1Drop ?? a.maxPsi))[0]?.id || ''
  },
  { immediate: true },
)
const current = computed(
  () => result.value.scenarios.find((s) => s.id === selectedId.value) || result.value.scenarios[0]!,
)
const sortedScenarios = computed(() => {
  const key = scenarioSort.value
  const direction = scenarioSortDirection.value === 'descending' ? -1 : 1
  const scenarios = [...result.value.scenarios].sort((a, b) => {
    const first = a[key]
    const second = b[key]
    if (first === null && second === null) return b.maxPsi - a.maxPsi
    if (first === null) return 1
    if (second === null) return -1
    return direction * (first - second)
  })
  if (!props.compact) return scenarios
  const selectedIndex = scenarios.findIndex((scenario) => scenario.id === current.value.id)
  return selectedIndex < 7 ? scenarios.slice(0, 7) : [...scenarios.slice(0, 6), scenarios[selectedIndex]]
})
function sortScenarios(key: typeof scenarioSort.value) {
  scenarioSortDirection.value =
    scenarioSort.value === key && scenarioSortDirection.value === 'descending'
      ? 'ascending'
      : 'descending'
  scenarioSort.value = key
}
const baseline = computed(() => result.value.baseline)
const metrics = computed(() => current.value.evaluation?.metrics)
function classificationRates(metrics: Metrics | null | undefined) {
  const [tn, fp] = metrics?.confusion[0] ?? [0, 0]
  const [fn, tp] = metrics?.confusion[1] ?? [0, 0]
  const negatives = tn + fp
  const positives = fn + tp
  const total = negatives + positives
  return {
    actualPositive: total ? positives / total : null,
    falsePositive: negatives ? fp / negatives : null,
    falseNegative: positives ? fn / positives : null,
  }
}
const baselineRates = computed(() => classificationRates(baseline.value?.metrics))
const currentRates = computed(() => classificationRates(metrics.value))
const errorRates = [
  {
    key: 'falsePositive',
    label: '模型误报率',
    detail: '实际负类中，被模型误判为正类的比例。',
    color: chartPalette.falseAlarm,
  },
  {
    key: 'falseNegative',
    label: '模型漏报率',
    detail: '实际正类中，被模型漏判为负类的比例。',
    color: chartPalette.missRate,
  },
] as const
const modelMetricColors = {
  accuracy: undefined,
  precision: undefined,
  recall: chartPalette.recall,
  f1: chartPalette.f1,
  auc: chartPalette.auc,
}
const changed = computed(() => current.value.fields.filter((f) => f.risk !== 'stable').length)
const rule = computed(() => props.experiment.request.rules)
function f1Status(drop: number | null, impacted: boolean | null) {
  if (drop === null) return '无法确认'
  if (impacted) return '触发 F1 下降告警'
  if (-drop >= rule.value.impact) return 'F1 上升达到变化阈值'
  return 'F1 变化未达阈值'
}
function signedPoints(change: number, digits = 1) {
  const points = Number((change * 100).toFixed(digits))
  return `${points > 0 ? '+' : ''}${points.toFixed(digits)}pp`
}
const predictionChanged = computed(() =>
  current.value.evaluation && baseline.value
    ? Math.abs(current.value.evaluation.positiveRate - baseline.value.positiveRate) >=
      rule.value.prediction_change
    : false,
)
const chartOptions = {
  responsive: true,
  maintainAspectRatio: false,
  animation: false as const,
  plugins: {
    legend: {
      position: 'top' as const,
      align: 'end' as const,
      labels: {
        usePointStyle: true,
        pointStyle: 'circle',
        boxHeight: 5,
        boxWidth: 5,
        padding: 17,
        color: chartPalette.text,
        font: { size: 10 },
      },
    },
  },
  scales: {
    x: {
      grid: { display: false },
      ticks: { color: chartPalette.text, font: { size: 9 }, maxRotation: 0 },
    },
    y: {
      grid: { color: chartPalette.grid },
      ticks: { color: chartPalette.text, font: { size: 9 } },
    },
  },
}
const trend = computed<ChartConfiguration>(() => {
  if (comparing.value)
    return {
      type: 'bar',
      data: {
        labels: current.value.fields.slice(0, 12).map((f) => f.name),
        datasets: [
          {
            label: '字段 PSI',
            data: current.value.fields.slice(0, 12).map((f) => f.psi),
            backgroundColor: chartPalette.psi,
            borderRadius: 3,
          },
        ],
      },
      options: chartOptions,
    }
  const group = result.value.scenarios
    .filter((s) => s.type === current.value.type && s.field === current.value.field)
    .sort((a, b) => a.strength - b.strength)
  const scenarios = [result.value.scenarios[0]!, ...group.filter((s) => s.type !== 'control')]
  return {
    type: 'line',
    data: {
      labels: scenarios.map((s) => `${s.strength}%`),
      datasets: [
        ...(baseline.value?.metrics
          ? [
              {
                label: '模型 F1',
                data: scenarios.map((s) => s.evaluation?.metrics?.f1 ?? null),
                borderColor: chartPalette.f1,
                backgroundColor: chartPalette.f1Fill,
                fill: true,
                tension: 0.25,
                borderWidth: 2,
                pointRadius: 3,
                yAxisID: 'y',
              },
            ]
          : []),
        {
          label: '最大 PSI',
          data: scenarios.map((s) => s.maxPsi),
          borderColor: chartPalette.psi,
          borderDash: [5, 4],
          tension: 0.25,
          borderWidth: 2,
          pointRadius: 3,
          yAxisID: 'y1',
        },
        {
          label: 'PSI 预警阈值',
          data: scenarios.map(() => rule.value.warning),
          borderColor: chartPalette.threshold,
          borderDash: [3, 4],
          borderWidth: 1.5,
          pointRadius: 0,
          yAxisID: 'y1',
        },
      ],
    },
    options: {
      ...chartOptions,
      plugins: {
        legend: {
          ...chartOptions.plugins.legend,
          labels: { ...chartOptions.plugins.legend.labels, color: chartPalette.lineText },
        },
      },
      scales: {
        x: {
          ...chartOptions.scales.x,
          ticks: { ...chartOptions.scales.x.ticks, color: chartPalette.lineText },
        },
        y: {
          ...chartOptions.scales.y,
          min: 0,
          max: 1,
          grid: { color: chartPalette.lineGrid },
          ticks: { ...chartOptions.scales.y.ticks, color: chartPalette.f1 },
          title: { display: true, text: 'F1', color: chartPalette.f1, font: { size: 9 } },
        },
        y1: {
          position: 'right',
          min: 0,
          grid: { drawOnChartArea: false },
          title: { display: true, text: 'PSI', color: chartPalette.psi, font: { size: 9 } },
          ticks: { color: chartPalette.psi, font: { size: 9 } },
        },
      },
    },
  }
})
const roc = computed<ChartConfiguration>(() => ({
  type: 'line',
  data: {
    datasets: [
      {
        label: `基准 AUC ${number(baseline.value?.metrics?.auc)}`,
        data: baseline.value?.metrics?.roc || [],
        borderColor: chartPalette.auc,
        backgroundColor: chartPalette.auc,
        pointStyle: 'circle',
        pointRadius: 0,
        borderWidth: 2,
      },
      {
        label: `${comparing.value ? '待检测' : '场景'} AUC ${number(metrics.value?.auc)}`,
        data: metrics.value?.roc || [],
        borderColor: chartPalette.auc,
        backgroundColor: chartPalette.auc,
        borderDash: [6, 4],
        pointStyle: 'rectRot',
        pointRadius: 0,
        borderWidth: 2,
      },
    ],
  },
  options: {
    ...chartOptions,
    plugins: {
      tooltip: { enabled: false },
      legend: {
        ...chartOptions.plugins.legend,
        labels: {
          ...chartOptions.plugins.legend.labels,
          pointStyle: undefined,
          color: chartPalette.auc,
        },
      },
    },
    scales: {
      x: {
        type: 'linear',
        min: 0,
        max: 1,
        grid: { color: chartPalette.grid },
        title: {
          display: true,
          text: 'False positive rate',
          color: chartPalette.text,
          font: { size: 9 },
        },
        ticks: { color: chartPalette.text, font: { size: 9 } },
      },
      y: {
        ...chartOptions.scales.y,
        min: 0,
        max: 1,
        title: {
          display: true,
          text: 'True positive rate',
          color: chartPalette.text,
          font: { size: 9 },
        },
      },
    },
  },
}))
const probabilities = computed<ChartConfiguration>(() => ({
  type: 'bar',
  data: {
    labels: Array.from(
      { length: 10 },
      (_, i) => `${(i / 10).toFixed(1)}–${((i + 1) / 10).toFixed(1)}`,
    ),
    datasets: [
      {
        label: '基准概率分布',
        data: baseline.value?.probability || [],
        backgroundColor: chartPalette.distributionBaseline,
        borderRadius: 4,
      },
      {
        label: comparing.value ? '待检测概率分布' : '场景概率分布',
        data: current.value.evaluation?.probability || [],
        backgroundColor: chartPalette.distributionScenario,
        borderRadius: 4,
      },
    ],
  },
  options: chartOptions,
}))
</script>
<template>
  <div class="stack">
    <div v-for="warning in result.warnings || []" :key="warning" class="info-strip amber">
      {{ warning }}
    </div>
    <div
      v-if="current.psiPerformance"
      class="info-strip"
      :class="current.psiPerformance.triggered ? 'amber' : 'blue'"
    >
      <Icon :name="current.psiPerformance.triggered ? 'warning' : 'info'" />
      <span>
        PSI 性能预警{{ current.psiPerformance.triggered ? '已触发' : '未触发' }}。
        {{ current.psiPerformance.field }} 的 PSI 为 {{ number(current.psiPerformance.psi, 4) }}，
        预警阈值为 {{ number(current.psiPerformance.threshold, 4) }}。
      </span>
    </div>
    <div class="flex between wrap">
      <div class="flex">
        <span class="tag completed">
          <Icon name="checks" :size="11" />
          已完成
        </span>
        <span class="small muted">
          {{
            comparing
              ? '实际数据对比 · 全量样本'
              : result.scenarios.length + ' 个场景 · Seed ' + experiment.request.seed
          }}
          ·
          <span :style="{ color: chartPalette.duration }">{{ result.duration.toFixed(2) }}s</span>
        </span>
      </div>
      <div v-if="!comparing" class="form-field" style="min-width: 210px; max-width: 330px">
        <label class="screen-reader" for="result-scenario">分析场景</label>
        <select id="result-scenario" v-model="selectedId">
          <option v-for="s in result.scenarios" :key="s.id" :value="s.id">{{ s.name }}</option>
        </select>
      </div>
    </div>
    <div class="metrics-row">
      <div class="metric">
        <div class="metric-label">
          <i
            class="metric-dot"
            :style="{
              backgroundColor: comparing && !baseline?.metrics ? undefined : chartPalette.f1,
            }"
          ></i>
          {{ comparing && !baseline?.metrics ? '基准样本' : '基准 F1' }}
        </div>
        <div
          class="metric-number"
          :style="{ color: comparing && !baseline?.metrics ? undefined : chartPalette.f1 }"
        >
          {{
            comparing && !baseline?.metrics
              ? result.rows.toLocaleString()
              : number(baseline?.metrics?.f1)
          }}
        </div>
        <p class="metric-caption">
          {{
            comparing && !baseline?.metrics
              ? '固定参照，使用全部样本'
              : baseline?.metrics
                ? demoBaseline ? '基准数据 · 内置示例 F1 约为 0.52' : '基准数据'
                : '需提供预测与有效真实标签'
          }}
        </p>
      </div>
      <div class="metric">
        <div class="metric-label">
          <i
            class="metric-dot"
            :style="{ backgroundColor: comparing && !metrics ? undefined : chartPalette.f1 }"
          ></i>
          {{ comparing ? (metrics ? '待检测 F1' : '待检测样本') : '场景 F1' }}
        </div>
        <div
          class="metric-number"
          :style="{ color: comparing && !metrics ? undefined : chartPalette.f1 }"
        >
          {{ comparing && !metrics ? result.currentRows?.toLocaleString() : number(metrics?.f1) }}
          <span
            v-if="current.f1Drop !== null"
            :style="{ color: current.impacted ? 'var(--red)' : undefined }"
          >
            {{ signedPoints(-current.f1Drop) }}
          </span>
        </div>
        <p class="metric-caption">
          {{ f1Status(current.f1Drop, current.impacted) }}
        </p>
      </div>
      <div class="metric">
        <div class="metric-label">
          <i class="metric-dot" :style="{ backgroundColor: chartPalette.psi }"></i>
          最大 PSI
        </div>
        <div class="metric-number" :style="{ color: chartPalette.psi }">
          {{ number(current.maxPsi, 2) }}
        </div>
        <p class="metric-caption">
          {{
            current.maxPsi >= rule.critical
              ? '显著漂移'
              : current.maxPsi >= rule.warning
                ? '超过预警阈值'
                : '低于 PSI 预警阈值'
          }}
        </p>
      </div>
      <div class="metric">
        <div class="metric-label">
          <i class="metric-dot" style="background-color: var(--amber)"></i>
          触发规则字段
        </div>
        <div class="metric-number" style="color: var(--amber)">
          {{ changed }} / {{ current.fields.length }}
        </div>
        <p class="metric-caption">PSI · p 值 · 缺失率</p>
      </div>
    </div>
    <div v-if="!compact" class="info-strip result-conclusion">
      <span><strong>{{ conclusion.title }}：</strong>{{ conclusion.text }}。</span>
      <button type="button" class="link-button" @click="emit('calibrate')">
        下一步：校准告警阈值 →
      </button>
    </div>
    <section v-if="!comparing" class="panel">
      <header class="panel-head">
        <div>
          <h2>场景影响总览</h2>
          <p>按 F1 下降排序，点击表头切换；点击场景查看详细分析。</p>
        </div>
        <span class="tag gray">{{ result.scenarios.length }} 个场景</span>
      </header>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>场景</th>
              <th
                class="num"
                scope="col"
                :aria-sort="scenarioSort === 'maxPsi' ? scenarioSortDirection : undefined"
              >
                <button type="button" class="link-button" @click="sortScenarios('maxPsi')">
                  最大 PSI
                  <span aria-hidden="true">
                    {{ scenarioSort !== 'maxPsi' ? '↕' : scenarioSortDirection === 'descending' ? '↓' : '↑' }}
                  </span>
                </button>
              </th>
              <th class="num">F1</th>
              <th class="num">Recall</th>
              <th
                class="num"
                scope="col"
                :aria-sort="scenarioSort === 'f1Drop' ? scenarioSortDirection : undefined"
              >
                <button
                  type="button"
                  class="link-button"
                  title="按 F1 下降幅度排序"
                  @click="sortScenarios('f1Drop')"
                >
                  F1 变化
                  <span aria-hidden="true">
                    {{ scenarioSort !== 'f1Drop' ? '↕' : scenarioSortDirection === 'descending' ? '↓' : '↑' }}
                  </span>
                </button>
              </th>
              <th>F1 判定</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="s in sortedScenarios"
              :key="s.id"
              :class="{ 'selected-row': s.id === current.id }"
            >
              <td>
                <button class="link-button" @click="selectedId = s.id">{{ s.name }}</button>
              </td>
              <td class="num mono" :style="{ color: chartPalette.psi }">{{ number(s.maxPsi) }}</td>
              <td class="num mono" :style="{ color: chartPalette.f1 }">
                {{ number(s.evaluation?.metrics?.f1) }}
              </td>
              <td class="num mono" :style="{ color: chartPalette.recall }">
                {{ number(s.evaluation?.metrics?.recall) }}
              </td>
              <td class="num" :class="{ 'text-danger': s.impacted }">
                {{ s.f1Drop === null ? '—' : signedPoints(-s.f1Drop) }}
              </td>
              <td>
                <span
                  class="tag"
                  :class="
                    s.f1Drop === null
                      ? 'gray'
                      : s.impacted
                        ? 'red'
                        : -s.f1Drop >= rule.impact
                          ? 'amber'
                          : 'green'
                  "
                >
                  {{ f1Status(s.f1Drop, s.impacted) }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <section class="panel">
      <header class="panel-head">
        <div>
          <h2>{{ comparing ? '实际数据字段漂移' : '漂移强度与模型表现' }}</h2>
          <p v-if="comparing">
            待检测数据相对于基准的 PSI，展示变化最大的 12 个字段；预警阈值
            {{ number(rule.warning, 2) }}。
          </p>
          <p v-else>
            {{ current.field || '对照组' }} ·
            {{
              experiment.request.sweep
                ? '独立强度梯度实验，左轴为 F1，右轴为 PSI'
                : '单强度实验，与基准对照'
            }}
          </p>
        </div>
        <Icon name="chart" class="muted" />
      </header>
      <div class="panel-body">
        <Chart
          :config="trend"
          :label="comparing ? '实际数据字段 PSI 对比图' : '漂移强度、F1 与 PSI 双轴对比图'"
          :height="compact ? 235 : 280"
        />
      </div>
    </section>
    <FieldDriftReport
      :key="experiment.id + ':' + current.id"
      :fields="current.fields"
      :reference-distributions="result.referenceDistributions"
      :rules="rule"
      :comparing="comparing"
      :compact="compact"
      :pvalue-correction="result.pvalueCorrection"
    />
    <template v-if="!compact">
      <div class="grid two">
        <section class="panel">
          <header class="panel-head"><h2>分层结论</h2></header>
          <div class="panel-body">
            <div class="verdict" :class="changed ? '' : 'green'">
              <h4>01 · 数据漂移 {{ changed ? '已检测到' : '未超过当前规则' }}</h4>
              <p>
                {{ changed }} 个字段触发规则；最大 PSI
                <span :style="{ color: chartPalette.psi }">{{ number(current.maxPsi) }}</span>
                。统计检验显著表示分布有变化，不等于模型失效。
              </p>
            </div>
            <div class="verdict" :class="predictionChanged ? '' : 'green'">
              <h4>
                02 · 预测分布
                {{
                  !current.evaluation
                    ? '未评估'
                    : predictionChanged
                      ? '变化超过阈值'
                      : '未超过变化阈值'
                }}
              </h4>
              <p v-if="current.evaluation && baseline">
                预测正类比例 {{ percent(baseline.positiveRate) }} →
                {{ percent(current.evaluation.positiveRate) }}，阈值
                {{ percent(rule.prediction_change) }}。
              </p>
              <p v-else>当前实验仅分析数据分布，未调用模型。</p>
              <p
                v-if="baselineRates.actualPositive !== null || currentRates.actualPositive !== null"
              >
                实际正类比例 {{ percent(baselineRates.actualPositive) }} →
                {{ percent(currentRates.actualPositive) }}
                <template
                  v-if="
                    baselineRates.actualPositive !== null && currentRates.actualPositive !== null
                  "
                >
                  （{{ signedPoints(currentRates.actualPositive - baselineRates.actualPositive) }}）
                </template>
              </p>
            </div>
            <div
              class="verdict"
              :class="
                current.f1Drop === null
                  ? 'blue'
                  : current.impacted
                    ? 'red'
                    : -current.f1Drop >= rule.impact
                      ? ''
                      : 'green'
              "
            >
              <h4>
                03 · 性能变化
                {{ f1Status(current.f1Drop, current.impacted) }}
              </h4>
              <p v-if="current.f1Drop !== null">
                <span :class="{ 'text-danger': current.impacted }">
                  {{
                    current.f1Drop === 0
                      ? 'F1 持平'
                      : `F1 ${current.f1Drop > 0 ? '下降' : '上升'} ${Math.abs(current.f1Drop * 100).toFixed(2)} 个百分点`
                  }}
                </span>
                ，变化阈值为 {{ (rule.impact * 100).toFixed(1) }} 个百分点。{{
                  comparing
                    ? '这是两批已标注数据的性能差异，不能单独认定由漂移导致。'
                    : '此结论只针对本次保留标签的受控场景。'
                }}
              </p>
              <p v-else>两批数据都需要有预测和有效真实标签，才能比较 F1。</p>
            </div>
          </div>
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2>{{ imported ? '导入预测指标对照' : '模型指标对照' }}</h2>
            <span class="tag gray">{{ comparing ? '基准 → 待检测' : '基准 → 场景' }}</span>
          </header>
          <div class="panel-body">
            <div
              v-for="key in ['accuracy', 'precision', 'recall', 'f1', 'auc'] as const"
              :key="key"
              class="kv"
            >
              <span>
                {{
                  {
                    accuracy: 'Accuracy',
                    precision: 'Precision',
                    recall: 'Recall',
                    f1: 'F1',
                    auc: 'ROC-AUC',
                  }[key]
                }}
              </span>
              <strong class="mono" :style="{ color: modelMetricColors[key] }">
                {{ number(baseline?.metrics?.[key]) }}
                <span class="muted">→</span>
                {{ number(metrics?.[key]) }}
              </strong>
            </div>
            <div v-for="rate in errorRates" :key="rate.key" class="kv">
              <span class="flex">
                {{ rate.label }}
                <HelpTip :label="rate.label" :text="rate.detail" />
              </span>
              <strong class="mono" :style="{ color: rate.color }">
                {{ percent(baselineRates[rate.key]) }}
                <span class="muted">→</span>
                {{ percent(currentRates[rate.key]) }}
              </strong>
            </div>
            <div class="info-strip blue mt-16">
              <Icon name="info" :size="13" />
              <span>
                {{
                  metrics
                    ? '只有带有效真实标签的实验才显示性能指标。未提供概率输出时，AUC 留空。'
                    : '暂无可比较的真实性能指标；页面只呈现可以确认的数据与输出变化。'
                }}
              </span>
            </div>
          </div>
        </section>
        <section class="panel">
          <header class="panel-head"><h2>混淆矩阵</h2></header>
          <div v-if="metrics && baseline?.metrics" class="panel-body grid two">
            <div v-for="(m, index) in [baseline.metrics, metrics]" :key="index">
              <p class="small muted mb-16">
                {{ index === 0 ? '基准数据' : comparing ? '待检测数据' : '场景数据' }}
              </p>
              <div class="confusion-grid">
                <span></span>
                <span>预测负类</span>
                <span>预测正类</span>
                <template v-for="(row, i) in m.confusion" :key="i">
                  <span>实际{{ i ? '正' : '负' }}类</span>
                  <span v-for="(value, j) in row" :key="j" class="cell" :class="{ error: i !== j }">
                    <strong>{{ value }}</strong>
                    <small>{{ i === 0 ? (j === 0 ? 'TN' : 'FP') : j === 0 ? 'FN' : 'TP' }}</small>
                  </span>
                </template>
              </div>
            </div>
          </div>
          <div v-else class="empty-state">
            <Icon name="layers" :size="25" />
            <p>需要预测类别与有效真实标签</p>
          </div>
        </section>
        <section class="panel">
          <header class="panel-head">
            <h2>ROC 曲线</h2>
            <span class="tag gray">真实标签 + 概率输出</span>
          </header>
          <div v-if="metrics?.roc" class="panel-body">
            <Chart :config="roc" label="基准与场景 ROC 曲线" :height="240" curve-hover />
          </div>
          <div v-else class="empty-state">
            <Icon name="chart" :size="25" />
            <p>需要有效真实标签及正类概率</p>
          </div>
        </section>
      </div>
      <section v-if="current.evaluation?.probability" class="panel">
        <header class="panel-head">
          <div>
            <h2>预测概率分布</h2>
            <p>横轴为正类概率，纵轴为样本占比。</p>
          </div>
          <span class="tag blue">predict_proba</span>
        </header>
        <div class="panel-body">
          <Chart :config="probabilities" label="基准与场景预测正类概率分布" :height="250" />
        </div>
      </section>
      <div class="info-strip blue">
        <Icon name="info" :size="14" />
        <span>{{ result.assumption }}</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.result-conclusion {
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  font-size: 13px;
}
.result-conclusion button {
  flex: none;
}
</style>
