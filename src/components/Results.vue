<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ChartConfiguration } from 'chart.js'
import type { Experiment, Metrics } from '../types'
import { number, percent, signedPoints } from '../api'
import { chartPalette } from '../chartPalette'
import { experimentConclusion } from '../experimentConclusion'
import Chart from './Chart.vue'
import Sensitivity from './Sensitivity.vue'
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
    const withScores = scenarios.filter(s=>s.f1Drop!=null)
    selectedId.value = (withScores.length
      ? withScores.sort((a,b)=>b.f1Drop!-a.f1Drop!)
      : scenarios.sort((a,b)=>b.maxPsi-a.maxPsi))[0]?.id || ''
  },
  { immediate: true },
)
const current = computed(
  () => result.value.scenarios.find((s) => s.id === selectedId.value) || result.value.scenarios[0]!,
)
const search = ref('')
const alertsOnly = ref(false)
const tests = computed(() => result.value.scenarios.filter(s => s.type !== 'control'))
const impacted = computed(() => tests.value.filter(s => s.impacted))
const sortable = computed(() => tests.value.some(s => s.f1Drop != null))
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
  if (!props.compact) return scenarios.filter(s =>
    (!alertsOnly.value || (sortable.value ? s.impacted : s.fields.some(f => f.risk !== 'stable'))) &&
    (s.name + ' ' + s.field).toLowerCase().includes(search.value.trim().toLowerCase()))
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
const groupScenes = computed(() => {
  const group = result.value.scenarios
    .filter(s => s.type !== 'control' && s.type === current.value.type && s.field === current.value.field)
    .sort((a,b) => a.strength - b.strength)
  return [result.value.scenarios[0]!, ...group]
})
function selectPoint(i: number) {
  const point = groupScenes.value[i]
  if (point) selectedId.value = point.id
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
  const scenarios = groupScenes.value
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
          display: !!baseline.value?.metrics,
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
const showRank = ref(false)
const section=ref(comparing.value?'drift':'overview')
const sections=computed(()=>[
  ...(!comparing.value ? [{id:'overview',name:'场景总览'}]:[]),
  {id:'drift',name:'数据漂移'},
  ...(current.value.evaluation && (baseline.value?.metrics || metrics.value) ? [{id:'model',name:'模型性能'}]:[]),
  ...(current.value.evaluation ? [{id:'prediction',name:'预测分析'}]:[]),
  ...(!comparing.value && sortable.value ? [{id:'sensitivity',name:'字段敏感性'}]:[]),
  {id:'details',name:'实验详情'}
])
const sectionIndex = computed(() => sections.value.findIndex(item => item.id === section.value))
watch(sections,items=>{if(!items.some(item=>item.id===section.value)) section.value='drift'})
</script>
<template>
  <div class="stack">
    <section v-if="!compact" class="panel result-conclusion" :class="{ flagged: conclusion.impacted }">
      <div>
        <strong>{{ conclusion.title }}</strong>
        <p v-if="!comparing && sortable">{{ tests.length }} 个扰动场景中，{{ impacted.length }} 个触发 F1 下降告警。</p>
        <p>{{ conclusion.text }}。{{ conclusion.detail }}</p>
      </div>
      <button v-if="result.calibration.available" type="button" class="link-button" @click="emit('calibrate')">
        下一步：校准告警阈值 →
      </button>
    </section>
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
        <template v-if="current.psiPerformance.fields">监控 {{ current.psiPerformance.fields.join('、') }}，取较大值。</template>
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
              ? `全量样本 · 基准 ${result.rows.toLocaleString()} 行 → 待检测 ${result.currentRows?.toLocaleString()} 行`
              : result.scenarios.length + ' 个场景（含对照） · Seed ' + experiment.request.seed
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
              backgroundColor: !baseline?.metrics ? undefined : chartPalette.f1,
            }"
          ></i>
          {{ !baseline?.metrics ? '基准样本' : '基准 F1' }}
        </div>
        <div
          class="metric-number"
          :style="{ color: !baseline?.metrics ? undefined : chartPalette.f1 }"
        >
          {{
            !baseline?.metrics
              ? result.rows.toLocaleString()
              : number(baseline?.metrics?.f1)
          }}
        </div>
        <p class="metric-caption">
          {{
            !baseline?.metrics
              ? (comparing ? '固定参照，使用全部样本' : '基准数据')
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
            :style="{ backgroundColor: !metrics ? undefined : chartPalette.f1 }"
          ></i>
          {{ comparing ? (metrics ? '待检测 F1' : '待检测样本') : (metrics ? '场景 F1' : '场景样本') }}
        </div>
        <div
          class="metric-number"
          :style="{ color: !metrics ? undefined : chartPalette.f1 }"
        >
          {{ !metrics ? (result.currentRows ?? experiment.request.samples)?.toLocaleString() : number(metrics.f1) }}
          <span
            v-if="current.f1Drop !== null"
            :style="{ color: current.impacted ? 'var(--red)' : undefined }"
          >
            {{ signedPoints(-current.f1Drop) }}
          </span>
        </div>
        <p class="metric-caption">
          {{ metrics ? f1Status(current.f1Drop, current.impacted) : '按字段分布检测漂移' }}
        </p>
      </div>
      <div class="metric">
        <div class="metric-label">
          <i class="metric-dot" :style="{ backgroundColor: chartPalette.psi }"></i>
          最大 PSI
        </div>
        <div class="metric-number" :style="{ color: chartPalette.psi }">
          {{ number(current.maxPsi) }}
        </div>
        <p class="metric-caption">
          {{
            current.maxPsi >= rule.critical
              ? '显著漂移'
              : current.maxPsi >= rule.warning
                ? '达到预警阈值'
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
    <nav v-if="!compact" aria-label="分析分类" class="analysis-nav">
      <button
        v-for="item in sections"
        :key="item.id"
        type="button"
        :aria-pressed="section === item.id"
        @click="section = item.id"
      >
        {{ item.name }}
      </button>
      <span
        aria-hidden="true"
        class="analysis-indicator"
        :data-label="sections[sectionIndex]?.name"
        :style="{ transform: `translateX(${sectionIndex * 100}%)` }"
      ></span>
    </nav>
    <section v-if="!comparing && (compact || section==='overview')" class="panel">

      <header class="panel-head wrap">
        <div>
          <h2>场景影响总览</h2>
          <p>点击表头排序，选择场景查看详情。</p>
        </div>
        <div v-if="!compact" class="flex wrap">
          <label class="form-field">
            <input type="search" v-model="search" aria-label="搜索场景或字段" placeholder="搜索场景或字段" />
          </label>
          <label class="flex small"><input type="checkbox" v-model="alertsOnly" />{{ sortable ? '仅 F1 告警' : '仅异常字段场景' }}</label>
          <span class="tag gray">{{ sortedScenarios.length }} / {{ result.scenarios.length }}</span>
        </div>
      </header>
      <p v-if="!sortedScenarios.length" class="panel-body muted">未找到匹配的场景</p>
      <div v-else class="table-scroll scenario-list">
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
              <th v-if="!sortable" class="num">触发规则字段</th>
              <template v-else>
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
              </template>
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
              <td v-if="!sortable" class="num">{{ s.fields.filter(f=>f.risk!=='stable').length }}</td>
              <template v-else>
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
              </template>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <section v-if="compact || (comparing ? section==='drift' : section==='overview')" class="panel">
      <header class="panel-head">
        <div>
          <h2>{{ comparing ? '实际数据字段漂移' : sortable ? '漂移强度与模型表现' : '扰动强度与字段漂移' }}</h2>
          <p v-if="comparing">
            待检测数据相对于基准的 PSI，按 PSI 降序展示前 {{ Math.min(12, current.fields.length) }} 个字段；预警阈值
            {{ rule.warning }}。
          </p>
          <p v-else>
            {{ current.field || '对照组' }} ·
            {{
              !baseline?.metrics ? '仅展示 PSI 与预警阈值' : experiment.request.sweep
                ? '独立强度梯度实验，左轴为 F1，右轴为 PSI'
                : '单强度实验，与基准对照'
            }}
          </p>
        </div>
        <button v-if="comparing && !compact" class="link-button" :aria-expanded="showRank" @click="showRank = !showRank">
          {{ showRank ? '收起排名' : '展开排名' }}
        </button>
        <Icon v-else name="chart" class="muted" />
      </header>
      <div v-if="compact || !comparing || showRank" class="panel-body">
        <Chart
          :config="trend"
          :point-labels="comparing ? undefined : groupScenes.map(s => s.name)"
          @select="selectPoint"
          :label="comparing ? '实际数据字段 PSI 对比图' : '漂移强度、F1 与 PSI 双轴对比图'"
          :height="compact ? 235 : 280"
        />
      </div>
    </section>
    <FieldDriftReport v-if="compact || section==='drift'"
      :key="experiment.id + ':' + current.id"
      :fields="current.fields"
      :reference-distributions="result.referenceDistributions"
      :rules="rule"
      :comparing="comparing"
      :compact="compact"
      :pvalue-correction="result.pvalueCorrection"
    />
    <template v-if="!compact">
      <Sensitivity v-if="section==='sensitivity'" :scenarios="tests" @inspect="selectedId=$event;section='drift'"/>
      <section v-if="section==='details'" class="panel">
        <header class="panel-head"><h2>运行时配置</h2></header>
        <div class="panel-body">
          <div class="kv"><span>基准数据</span><strong>{{ experiment.datasetName }} · {{ result.rows }} 行</strong></div>
          <div v-if="comparing" class="kv"><span>待检测批次</span><strong>{{experiment.currentDatasetName}} · {{result.currentRows}} 行</strong></div>
          <div class="kv"><span>模型与预测</span><strong>{{experiment.modelName}} {{experiment.modelVersion}}</strong></div>
          <div class="kv"><span>真实标签</span><strong>{{experiment.request.label || '无'}} {{ comparing ? '→ ' + (experiment.request.current_label || '无') : '' }}</strong></div>
          <div v-if="!comparing" class="kv"><span>随机种子</span><strong>{{experiment.request.seed}}</strong></div>
          <div class="kv"><span>PSI 预警 / 严重</span><strong>{{rule.warning}} / {{rule.critical}}</strong></div>
          <div class="kv"><span>F1 下降告警</span><strong>{{(rule.impact*100).toFixed(2)}} 个百分点</strong></div>
          <details class="mt-16"><summary>完整实验参数</summary><pre class="code-block">{{JSON.stringify(experiment.request,null,2)}}</pre></details>
        </div>
      </section>
      <section v-if="section==='prediction' && current.evaluation && baseline" class="panel">
        <header class="panel-head"><h2>正类预测比例</h2><span class="tag" :class="predictionChanged?'amber':'green'">{{predictionChanged?'达到变化阈值':'未达到变化阈值'}}</span></header>
        <div class="panel-body">
          <div class="kv"><span>基准 → {{comparing?'待检测':'当前场景'}}</span><strong>{{percent(baseline.positiveRate)}} → {{percent(current.evaluation.positiveRate)}}</strong></div>
          <div v-if="baselineRates.actualPositive != null && currentRates.actualPositive != null" class="kv">
            <span>实际正类比例</span>
            <strong>{{ percent(baselineRates.actualPositive) }} → {{ percent(currentRates.actualPositive) }}</strong>
          </div>
          <div class="kv"><span>预测变化 / 规则阈值</span><strong>{{signedPoints(current.evaluation.positiveRate-baseline.positiveRate)}} / {{ (rule.prediction_change * 100).toFixed(1) }}pp</strong></div>
        </div>
      </section>
      <div v-if="section==='model' && current.evaluation" class="grid two">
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
                {{ metrics ? f1Status(current.f1Drop, current.impacted) : '按字段分布检测漂移' }}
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
        <section v-if="metrics || baseline?.metrics" class="panel">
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
        <section v-if="metrics && baseline?.metrics" class="panel">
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
        <section v-if="metrics?.roc" class="panel">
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
      <section v-if="section==='prediction' && current.evaluation?.probability" class="panel" >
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
.analysis-nav {
  --tab-width: clamp(78px, 7vw, 96px);
  font-size: 13px;
  position: relative;
  display: flex;
  overflow-x: auto;
  scrollbar-width: none;
}
.analysis-nav button {
  flex: 0 0 var(--tab-width);
  height: 44px;
  padding: 0 0 6px;
  background: transparent;
  border: 0;
  color: var(--muted);
  font-size: inherit;
  font-weight: 500;
  white-space: nowrap;
  transition: color 160ms ease;
}
.analysis-nav button:hover { color: var(--ink) }
.analysis-nav button:focus-visible { outline-offset: -3px }
.analysis-nav button[aria-pressed="true"] {
  color: #fff;
  font-weight: 600;
}
.analysis-indicator {
  position: absolute;
  left: 0;
  bottom: 5px;
  width: var(--tab-width);
  pointer-events: none;
  transition: transform 300ms cubic-bezier(.22, .8, .25, 1);
}
.analysis-indicator::after {
  content: attr(data-label);
  display: block;
  margin: auto;
  width: max-content;
  height: 1px;
  overflow: hidden;
  white-space: nowrap;
  font-weight: 600;
  color: transparent;
  background: linear-gradient(90deg, transparent, #fff 50%, transparent);
  filter: drop-shadow(0 0 2px #ffffff66);
}

.scenario-list {max-height: 320px;}
.scenario-list thead {position:sticky;top:0;background:var(--raised);z-index:1}
.result-conclusion strong {font-size:17px;color:var(--ink)}
.result-conclusion.flagged {border-left-color:var(--amber)}
.result-conclusion {
  display:flex; gap:12px; padding:18px 22px; line-height:1.8;
  border-left:3px solid var(--blue);
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  font-size: 13px;
}
.result-conclusion button {
  flex: none;
}
</style>
