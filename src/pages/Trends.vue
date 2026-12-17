<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, date, number, percent, signedPoints } from '../api'
import { store, openExperiment, notify, refreshExperiments, guest } from '../store'
import type { BatchSignals, Experiment } from '../types'
import { explainRisk, type RiskInput } from '../driftRisk'
import Chart from '../components/Chart.vue'
import Icon from '../components/Icon.vue'
import type { ChartConfiguration } from 'chart.js'
import { chartPalette as palette } from '../chartPalette'
type Cell = RiskInput & { name: string }
type Batch = BatchSignals & {
  id: string
  correction: string | null
  categoricalPsi: 'all' | 'top12'
  f1: number | null
  baselineF1: number | null
  f1Drop: number | null
  fields: Cell[]
}
const router = useRouter()
const loading = ref(true),
  error = ref(''),
  data = ref<Batch[]>([])
const groupId = ref(0),
  limit = ref(30),
  field = ref(''),
  search = ref('')
const selected = ref('')
const alertOnly = ref(false)
async function load() {
  loading.value = true
  error.value = ''
  try {
    await refreshExperiments()
    data.value = await api<Batch[]>('/batch-trends')
  } catch (e) {
    error.value = String(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)
function scope(e: Experiment, b: Batch) {
  const r = e.request,
    p = r.predictions
  return JSON.stringify([
    r.dataset_id,
    r.label,
    r.current_label,
    r.model_id,
    e.modelVersion,
    p && [p.positive_class, p.negative_class, p.reference, p.current.data_id_column],
    r.field_settings ?? {},
    r.rules,
    b.correction,
    b.categoricalPsi,
    b.fields.map((f) => f.name).sort(),
  ])
}
const groups = computed(() => {
  const lookup = new Map(store.experiments.map((e) => [e.id, e]))
  const map = new Map<
    string,
    Map<string, Batch & { experiment: Experiment; cells: Map<string, Cell> }>
  >()
  for (const b of data.value) {
    const e = lookup.get(b.id)
    if (!e?.request.current_dataset_id) continue
    const key = scope(e, b)
    let batches = map.get(key)
    if (!batches) {
      batches = new Map()
      map.set(key, batches)
    }
    const id = e.request.current_dataset_id
    const prior = batches.get(id)
    if (!prior || prior.experiment.createdAt < e.createdAt)
      batches.set(id, { ...b, experiment: e, cells: new Map(b.fields.map((f) => [f.name, f])) })
  }
  return [...map.values()].map((batch) =>
    [...batch.values()].sort((a, b) =>
      a.experiment.createdAt.localeCompare(b.experiment.createdAt),
    ),
  )
})
watch(groupId, () => {
  field.value = ''
  search.value = ''
  selected.value = ''
})
const batches = computed(() => groups.value[groupId.value]?.slice(-limit.value) ?? [])
const latest = computed(() => batches.value.at(-1))
const focus = computed(() => batches.value.find((b) => b.id === selected.value) ?? latest.value)
const predictionStatus = computed(() => {
  const row = focus.value
  if (!row || row.predictionDelta == null) return ''
  const rules = row.experiment.request.rules
  const changed = Math.abs(row.predictionDelta) >= rules.prediction_change
  if (row.f1Drop == null) return '缺少可比较的 F1，暂时无法判断性能变化。'
  if (row.f1Drop >= rules.impact) {
    return changed ? '预测比例与 F1 下降均触发告警。' : 'F1 下降已触发告警，仅看预测正类占比会漏报这批。'
  }
  return changed ? '预测正类占比触发告警，F1 下降未达影响标准。' : ''
})
const fields = computed(() => latest.value?.fields.map((f) => f.name) ?? [])
const rows = computed(() =>
  fields.value
    .map((name) => {
      const cells = batches.value.map((b) => {
        const cell = b.cells.get(name)!
        return { ...cell, ...explainRisk(cell, b.experiment.request.rules, !!b.correction) }
      })
      let streak = 0
      for (let i = cells.length - 1; i >= 0 && cells[i].risk !== 'stable'; i--) streak++
      return { name, cells, streak, alerts: cells.filter((c) => c.risk !== 'stable').length }
    })
    .sort((a, b) => b.streak - a.streak || b.alerts - a.alerts),
)
const peak = computed(() =>
  rows.value.reduce((max, row) => Math.max(max, row.cells[0].psi), 0.001),
)
const visible = computed(() =>
  rows.value.filter(
    (r) =>
      (!alertOnly.value || r.alerts > 0) &&
      r.name.toLowerCase().includes(search.value.trim().toLowerCase()),
  ),
)
const scored = computed(() => batches.value.filter(b => b.f1Drop != null))
const worst = computed(() => scored.value.filter(b => b.f1Drop! > 0)
  .sort((a, b) => b.f1Drop! - a.f1Drop!)[0])
const performanceAlerts = computed(() => scored.value.filter(
  b => b.f1Drop! >= b.experiment.request.rules.impact,
).length)
function f1Change(drop: number) {
  if (drop === 0) return '与基准持平'
  return `${drop > 0 ? '下降' : '上升'} ${(Math.abs(drop) * 100).toFixed(2)} 个百分点`
}
const chart = computed<ChartConfiguration>(() => {
  const list = batches.value
  const f1 = list.some((b) => b.f1 != null)
  return {
    type: 'line',
    data: {
      labels: list.map((b, i) => b.experiment.currentDatasetName?.slice(0, 16) || '#' + (i + 1)),
      datasets: [
        {
          label: field.value ? field.value + ' PSI' : '最大 PSI',
          data: list.map((b) =>
            field.value
              ? (b.cells.get(field.value)?.psi ?? null)
              : Math.max(...b.fields.map((f) => f.psi)),
          ),
          borderColor: palette.psi,
          backgroundColor: palette.psi,
          yAxisID: 'y',
        },
        {
          label: 'PSI 预警',
          hidden: list.every(b => b.fields.every(f => f.psi < b.experiment.request.rules.warning / 4)),
          data: list.map((b) => b.experiment.request.rules.warning),
          borderColor: palette.threshold,
          borderDash: [5, 5],
          pointRadius: 0,
          yAxisID: 'y',
        },
        ...(f1
          ? [
              {
                label: 'F1',
                data: list.map((b) => b.f1),
                borderColor: palette.f1,
                backgroundColor: palette.f1,
                pointRadius: list.map(b => b.id === worst.value?.id ? 6 : 3),
                pointBackgroundColor: list.map(b => b.id === worst.value?.id ? palette.missRate : palette.f1),
                yAxisID: 'score',
              },
            ]
          : []),
        ...(scored.value.length > 0 ? [
          {
            label: '基准 F1',
            data: list.map(b => b.baselineF1),
            pointRadius: 0,
            borderDash: [4, 4],
            borderColor: palette.text,
            yAxisID: 'score',
          },
          {
            label: 'F1 告警线',
            data: list.map(b => b.baselineF1 == null ? null : b.baselineF1 - b.experiment.request.rules.impact),
            pointRadius: 0,
            borderDash: [6, 4],
            borderColor: palette.missRate,
            yAxisID: 'score',
          },
        ] : []),
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: { legend: { labels: { color: palette.text, usePointStyle: true } } },
      scales: {
        x: { ticks: { color: palette.text } },
        y: {
          beginAtZero: true,
          title: { display: true, text: 'PSI', color: palette.psi },
          grid: { color: palette.grid },
          ticks: { color: palette.psi },
        },
        score: {
          display: f1,
          position: 'right',
          min: 0,
          max: 1,
          title: { display: true, text: 'F1', color: palette.f1 },
          ticks: { color: palette.f1 },
          grid: { drawOnChartArea: false },
        },
      },
    },
  }
})
const risk = { statistical: '统计显著', stable: '正常', warning: '关注', critical: '严重' }
function choose(i: number, name?: string) {
  if (name) field.value = name
  selected.value = batches.value[i]?.id ?? ''
}
async function inspect(tab: 'results' | 'calibration') {
  if (!focus.value) return
  try {
    await openExperiment(focus.value.id)
    await router.push({ path: '/', query: { tab } })
  } catch (e) {
    notify(String(e), true)
  }
}
</script>
<template>
  <div class="page-header">
    <div>
      <h1>漂移趋势</h1>
      <p>按检测时间排列实际批次。同一待检测数据集重复运行时保留组内最新结果。</p>
    </div>
    <RouterLink to="/history" class="header-tool">
      <Icon name="history" />实验历史
    </RouterLink>
  </div>
  <div v-if="loading" role="status">正在读取实际批次…</div>
  <div v-else-if="error" class="error-box">
    {{ error }}
    <button class="btn" @click="load">重试</button>
  </div>
  <section v-else-if="!latest" class="panel empty-state">
    <h2>还没有完成的实际检测</h2>
    <p>先在工作台用固定基准对比两份 CSV，模拟实验不会计入趋势。</p>
    <RouterLink to="/" class="btn primary">前往工作台</RouterLink>
  </section>
  <div v-else class="stack">
    <section class="panel panel-body">
      <div class="filters">
        <label class="form-field">
          基准、模型与规则
          <select v-model="groupId">
            <option v-for="(g, i) in groups" :key="i" :value="i">
              {{ i + 1 }} · {{ g[0].experiment.datasetName }} / {{ g[0].experiment.modelName }}
              {{ g[0].experiment.modelVersion }} · {{ g.length }} 批{{ g[0].categoricalPsi === 'all' ? '' : ' · 历史口径' }}
            </option>
          </select>
        </label>
        <label class="form-field">
          显示范围
          <select v-model="limit">
            <option v-for="n in [10, 30, 60, 100]" :key="n" :value="n">最近 {{ n }} 批</option>
          </select>
        </label>
        <label class="form-field">
          趋势字段
          <select v-model="field">
            <option value="">全部字段最大 PSI</option>
            <option v-for="name in fields" :key="name">{{ name }}</option>
          </select>
        </label>
      </div>
      <p class="small muted mt-12">
        {{ latest.categoricalPsi === 'all' ? '按全部类别计算 PSI' : '历史实验按前 12 类和其余类别合并计算 PSI' }}。实验 PSI 预警
        {{ latest.experiment.request.rules.warning }}，严重
        {{ latest.experiment.request.rules.critical }}。{{
          batches.length === 1 ? '当前只有一个批次，继续检测新批次即可形成趋势。' : ''
        }}
      </p>
    </section>
    <div class="metrics-row">
      <div class="metric">
        <span>检测批次</span>
        <div class="metric-number">{{ batches.length }}</div>
      </div>
      <div class="metric">
        <span v-if="scored.length">F1 告警 / 可评估批次</span>
        <div v-if="scored.length" class="metric-number" :class="{ 'text-danger': performanceAlerts }">
          {{ performanceAlerts }} / {{ scored.length }}
        </div>
        <span v-if="!scored.length">有异常字段的批次</span>
        <div v-if="!scored.length" class="metric-number">
          {{ batches.filter((b) => b.fields.some((f) => f.risk !== 'stable')).length }}
        </div>
      </div>
      <div class="metric">
        <template v-if="worst">
          <span>F1 最大下降</span>
          <div class="metric-number">{{ (worst.f1Drop! * 100).toFixed(2) }} pp</div>
          <button class="link-button" @click="selected = worst.id">{{ worst.experiment.currentDatasetName }}</button>
        </template>
        <span v-if="!worst">最近连续异常 ≥ 2 批</span>
        <div v-if="!worst" class="metric-number">{{ rows.filter((r) => r.streak >= 2).length }} 个字段</div>
      </div>
      <div class="metric">
        <span>{{ latest.f1 == null ? '最新批次最大 PSI' : '最新批次 F1' }}</span>
        <div class="metric-number">
          {{ number(latest.f1 ?? Math.max(...latest.fields.map((f) => f.psi))) }}
        </div>
        <span v-if="latest.f1Drop != null" class="small muted">较基准{{ f1Change(latest.f1Drop) }}</span>
      </div>
    </div>
    <section class="panel">
      <header class="panel-head wrap">
        <h2>批次变化</h2>
        <span class="small muted">选择数据点或热力图单元格查看批次</span>
      </header>
      <div class="panel-body">
        <Chart
          :config="chart"
          :height="240"
          :point-labels="batches.map((b) => b.experiment.currentDatasetName || b.experiment.name)"
          label="批次漂移趋势图"
          @select="choose"
        />
        <div v-if="focus" class="info-strip mt-12 wrap">
          <strong>{{ focus.experiment.currentDatasetName }}</strong>
          {{ date(focus.experiment.createdAt) }}
          <span v-if="focus.f1 != null">F1 {{ number(focus.f1) }}</span>
          <span v-if="focus.f1Drop != null">
            基准 {{ number(focus.baselineF1) }} · {{ f1Change(focus.f1Drop) }}
          </span>
          <span>{{ focus.fields.filter(f => f.risk !== 'stable').length }} / {{ focus.fields.length }} 个字段触发规则</span>
          <button class="link-button" :disabled="store.running" @click="inspect('results')">
            查看该批实验 →
          </button>
          <button v-if="!guest && focus.experiment.request.model_id && focus.experiment.request.label"
            class="link-button" :disabled="store.running" @click="inspect('calibration')">真实批次校准 →</button>
          <div v-if="focus.predictionDelta != null" class="flex wrap batch-signals">
            <span>较基准 · 预测正类占比 {{ signedPoints(focus.predictionDelta, 2) }}</span>
            <span>真实正类占比 {{ signedPoints(focus.actualDelta, 2) }}</span>
            <span v-if="focus.probabilityDistance != null" title="预测概率分箱的总变差距离，0% 表示一致">
              概率分布差异 {{ percent(focus.probabilityDistance, 2) }}
            </span>
            <span v-if="predictionStatus" class="muted">{{ predictionStatus }}</span>
          </div>
        </div>
      </div>
    </section>
    <section class="panel">
      <header class="panel-head wrap">
        <div>
          <h2>字段漂移热力图</h2>
          <p>数值为 PSI，灰蓝色仅表示统计检验显著。最近连续触发 ≥ 2 批的字段有 {{ rows.filter(r => r.streak >= 2).length }} 个。</p>
        </div>
        <label class="flex">
          <input v-model="alertOnly" type="checkbox" />
          仅异常字段
        </label>
        <label class="form-field">
          <input type="search" v-model="search" aria-label="搜索趋势字段" placeholder="搜索字段" />
        </label>
      </header>
      <div class="table-scroll heat" :class="{ single: batches.length === 1 }">
        <table>
          <thead>
            <tr>
              <th>{{ batches.length === 1 ? '字段' : '字段 / 异常批次' }}</th>
              <th v-for="(b, i) in batches" :key="b.id" :title="b.experiment.currentDatasetName">
                #{{ i + 1 }} · {{ b.experiment.currentDatasetName?.slice(0, 10) }}
              </th>
              <th v-if="batches.length === 1" class="distribution">PSI 相对大小</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in visible" :key="r.name">
              <th>
                <button class="link-button" @click="field = r.name">{{ r.name }}</button>
                <span v-if="batches.length > 1"> · {{ r.alerts }}/{{ batches.length }}</span>
              </th>
              <td v-for="(cell, i) in r.cells" :key="i">
                <button
                  :class="cell.level"
                  :aria-pressed="focus?.id === batches[i].id && field === r.name"
                  @click="choose(i, r.name)"
                  :title="[r.name, batches[i].experiment.currentDatasetName, cell.reason].filter(Boolean).join(' · ')"
                >
                  {{ risk[cell.level] }} {{ number(cell.psi) }}
                </button>
              </td>
              <td v-if="batches.length === 1" class="distribution">
                <div class="psi-track" aria-hidden="true">
                  <div :style="{ width: (r.cells[0].psi / peak) * 100 + '%' }"></div>
                </div>
              </td>
            </tr>
            <tr v-if="!visible.length"><td>没有匹配的字段</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
<style scoped>
.batch-signals { flex-basis: 100%; column-gap: 16px; }
.filters {
  display: grid;
  grid-template-columns: 2fr 1fr 1fr;
  gap: 16px;
}
.stack,
.panel {
  min-width: 0;
}
.heat {
  max-height: 480px;
}
.heat th {
  position: sticky;
  left: 0;
  background: var(--surface);
  z-index: 1;
  white-space: nowrap;
}
.heat thead th {
  top: 0;
  z-index: 2;
}
.heat thead th:first-child {
  z-index: 3;
}
.heat td {
  padding: 3px;
  text-align: center;
}
.heat td button {
  padding: 10px 8px;
  border: 0;
  border-radius: 5px;
  width: 100%;
  max-width: 142px;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.heat thead th:not(:first-child) {text-align:center}
.heat.single td button {width:116px;padding:6px 10px;border-radius:8px}
.heat.single .distribution {width:48%;padding-inline:20px;text-align:left}
.psi-track {height:5px;background:var(--line);border-radius:4px}
.psi-track div {height:100%;background:#92a7db;border-radius:inherit}
@media(max-width:760px){
  .heat.single .distribution {display:none}
  .heat.single th:nth-child(2) {max-width:140px;overflow:hidden;text-overflow:ellipsis}
}
.heat button[aria-pressed='true'] {
  outline: 2px solid currentColor;
}
.statistical { background: var(--blue-soft); color: var(--blue) }
.stable {
  background: var(--green-soft);
  color: var(--green);
}
.warning {
  background: var(--amber-soft);
  color: var(--amber);
}
.critical {
  background: #3c202c;
  color: var(--critical);
}
@media (max-width: 760px) {
  .filters {
    grid-template-columns: 1fr;
  }
  .heat th:first-child {
    max-width: 145px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
}
</style>
