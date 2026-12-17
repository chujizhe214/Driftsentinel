<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, date } from '../api'
import Chart from '../components/Chart.vue'
import Icon from '../components/Icon.vue'
import { chartPalette } from '../chartPalette'
import type { ChartConfiguration } from 'chart.js'
import { store } from '../store'
import type { Experiment, ScenarioResult, RunRequest } from '../types'
const route = useRoute()
const choices = computed(() => store.experiments.filter((e) => e.status === 'completed'))
const a = ref(choices.value.find((e) => e.id === route.query.a)?.id ?? choices.value[0]?.id ?? '')
const b = ref(
  choices.value.find(
    (e) =>
      e.id !== a.value &&
      e.request.mode === choices.value.find((x) => x.id === a.value)?.request.mode,
  )?.id ?? '',
)
const pair = ref<Experiment[]>([])
const error = ref('')
watch(
  [a, b],
  async (ids, _, cleanup) => {
    pair.value = []
    error.value = ''
    if (!a.value || !b.value || a.value === b.value) return
    let active = true
    cleanup(() => {
      active = false
    })
    try {
      const data = await Promise.all(ids.map((id) => api<Experiment>('/experiments/' + id)))
      if (active) pair.value = data
    } catch (e) {
      if (active) error.value = String(e)
    }
  },
  { immediate: true },
)
function sceneConfig(p: RunRequest) {
  return p.scenarios.filter((s) => s.enabled).map((s) => [s.type, s.field, s.strength, s.category])
}
const differences = computed(() => {
  const [left, right] = pair.value
  if (!left || !right) return []
  const x = left.request,
    y = right.request
  const checks: [string, unknown, unknown][] = [
    ['实验类型', x.mode ?? 'stress', y.mode ?? 'stress'],
    ['字段设置',x.field_settings ?? {}, y.field_settings ?? {}],
    ['基准数据', x.dataset_id, y.dataset_id],
    ['基准标签', x.label, y.label],
    ['待检测标签', x.current_label, y.current_label],
    ['监控规则', x.rules, y.rules],
    ['类别 PSI 口径', left.result?.categoricalPsi, right.result?.categoricalPsi],
    ['p 值校正', left.result?.pvalueCorrection, right.result?.pvalueCorrection],
    [
      '预测来源',
      x.predictions ? 'csv' : x.model_id ? 'model' : 'none',
      y.predictions ? 'csv' : y.model_id ? 'model' : 'none',
    ],
    [
      '预测业务键',
      x.predictions?.reference.data_id_column,
      y.predictions?.reference.data_id_column,
    ],
    ['待检测业务键', x.predictions?.current.data_id_column, y.predictions?.current.data_id_column],
    [
      '有效性能场景',
      scenes(left).map((s) => s.f1Drop != null),
      scenes(right).map((s) => s.f1Drop != null),
    ],
    ['正类定义', x.predictions?.positive_class, y.predictions?.positive_class],
  ]
  if (x.mode === 'compare') checks.push(['待检测批次', x.current_dataset_id, y.current_dataset_id])
  else
    checks.push(
      ['样本量', x.samples, y.samples],
      ['随机种子', x.seed, y.seed],
      ['扰动场景', sceneConfig(x), sceneConfig(y)],
      ['梯度', x.sweep, y.sweep],
      ['组合', !!x.combine, !!y.combine],
    )
  return checks
    .filter(([, l, r]) => JSON.stringify(l) !== JSON.stringify(r))
    .map(([label]) => label)
})
function scenes(e: Experiment) {
  return e.result!.scenarios.filter((s) => s.type !== 'control')
}
function metrics(e: Experiment) {
  const all = scenes(e)
  const scores = all.flatMap((s) => (s.evaluation?.metrics ? [s.evaluation.metrics.f1] : []))
  const drops = all.flatMap((s) => (s.f1Drop == null ? [] : [s.f1Drop * 100]))
  return [
    e.result!.baseline?.metrics?.f1,
    scores.length ? Math.min(...scores) : null,
    drops.length ? Math.max(0, ...drops) : null,
    drops.length === all.length && drops.length ? all.filter((s) => s.impacted).length : null,
    all.length ? Math.max(...all.map((s) => s.maxPsi)) : null,
    new Set(all.flatMap((s) => s.fields.filter((f) => f.risk !== 'stable').map((f) => f.name)))
      .size,
  ]
}
function display(n: number | null | undefined) {
  return n == null ? '—' : Number(n.toFixed(4)).toString()
}
function delta(x: number | null | undefined, y: number | null | undefined) {
  if (x == null || y == null || differences.value.length) return '—'
  const d = Number((y - x).toFixed(4))
  return (d > 0 ? '+' : '') + d
}
const rows = computed(() => {
  if (pair.value.length !== 2) return []
  const [x, y] = pair.value.map(metrics)
  const observed = pair.value.every((e) => e.request.mode === 'compare')
  return [
    '基准 F1',
    observed ? '待检测 F1' : '最低 F1',
    '最大 F1 降幅（百分点）',
    'F1 告警数',
    '最大 PSI',
    '触发规则字段数（去重）',
  ]
    .map((label, i) => ({ label, x: x[i], y: y[i] }))
    .filter((row) => row.x != null || row.y != null)
})
function sceneKey(s: ScenarioResult) {
  return JSON.stringify([s.type, s.field, s.name, s.strength])
}
const matched = computed(() => {
  if (!pair.value.length || differences.value.length || pair.value[0].request.mode === 'compare')
    return []
  const index = new Map(scenes(pair.value[1]).map((s) => [sceneKey(s), s]))
  return scenes(pair.value[0]).flatMap((x) => {
    const y = index.get(sceneKey(x))
    return y ? [{ x, y }] : []
  })
})
const selectedRow = ref(-1)
watch([a, b], () => {
  selectedRow.value = -1
})
function highlight(index: number) {
  selectedRow.value = index
  document.getElementById('comparison-row-' + index)?.scrollIntoView({ block: 'center' })
}
const hasF1 = computed(() =>
  matched.value.some(({ x, y }) => x.evaluation?.metrics && y.evaluation?.metrics),
)
const chart = computed<ChartConfiguration>(() => {
  const metric = hasF1.value ? 'F1' : '最大 PSI'
  return {
    type: 'bar',
    data: {
      labels: matched.value.map((_, i) => String(i + 1)),
      datasets: (['x', 'y'] as const).map((side, i) => ({
        label: (i ? '实验 B · ' : '实验 A · ') + metric,
        data: matched.value.map((row) =>
          hasF1.value ? (row[side].evaluation?.metrics?.f1 ?? null) : row[side].maxPsi,
        ),
        backgroundColor: i ? chartPalette.f1 : chartPalette.psi,
        borderRadius: 3,
      })),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: { y: { beginAtZero: true, max: hasF1.value ? 1 : undefined } },
      plugins: { legend: { labels: { color: chartPalette.text } } },
    },
  }
})
</script>
<template>
  <div class="page-header">
    <div>
      <h1>实验对比</h1>
      <p>选择两次已完成的实验，查看 B 相对 A 的变化。统计不含对照组。</p>
    </div>
    <RouterLink to="/history" class="header-tool">
      <Icon name="history" />实验历史
    </RouterLink>
  </div>
  <div class="stack">
    <div class="grid two">
      <section v-for="(id, i) in [a, b]" :key="i" class="panel panel-body">
        <label class="form-field">
          实验 {{ i ? 'B' : 'A' }}
          <select
            :value="id"
            @change="
              i
                ? (b = ($event.target as HTMLSelectElement).value)
                : (a = ($event.target as HTMLSelectElement).value)
            "
          >
            <button type="button"><component :is="'selectedcontent'" /></button>
            <option value="">选择实验</option>
            <option v-for="e in choices" :key="e.id" :value="e.id" :disabled="e.id === (i ? a : b)">
              <span>{{ e.name }} <small>{{ date(e.createdAt) }} · {{ e.id.slice(-5) }}</small></span>
            </option>
          </select>
        </label>
        <p v-if="pair[i]" class="small muted">
          {{ pair[i].datasetName }}
          {{ pair[i].currentDatasetName ? '→ ' + pair[i].currentDatasetName : '' }} ·
          {{ pair[i].modelName }} {{ pair[i].modelVersion }} · {{ scenes(pair[i]).length }} 个场景
        </p>
      </section>
    </div>
    <div v-if="error" class="error-box">{{ error }}</div>
    <div v-else-if="!a || !b" class="info-strip">
      请选择两个不同的已完成实验。
      <RouterLink to="/" class="link-button">前往工作台 →</RouterLink>
    </div>
    <p v-else-if="!pair.length" role="status">正在读取实验结果…</p>
    <template v-else>
      <div v-if="differences.length" class="info-strip amber">
        以下设置不同，仅并列展示，隐藏差值。{{ differences.join('、') }}
      </div>
      <div v-else class="info-strip">
        已核对基准、标签、规则和实验条件。差值为 B − A，缺失指标显示为 —。
      </div>
      <section class="panel table-scroll">
        <table>
          <thead>
            <tr>
              <th>指标</th>
              <th class="num">实验 A</th>
              <th class="num">实验 B</th>
              <th class="num">变化</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in rows" :key="r.label">
              <td>{{ r.label }}</td>
              <td class="num mono">{{ display(r.x) }}</td>
              <td class="num mono">{{ display(r.y) }}</td>
              <td class="num mono">{{ delta(r.x, r.y) }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <section v-if="matched.length" class="panel">
        <header class="panel-head">
          <h2>相同场景的表现</h2>
          <span class="tag gray">{{ matched.length }} 个场景</span>
        </header>
        <div class="panel-body">
          <Chart
            :config="chart"
            :height="215"
            :point-labels="matched.map((row) => row.x.name)"
            label="相同扰动场景的指标对比"
            @select="highlight"
          />
        </div>
        <div class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>场景</th>
                <th>F1 · A → B</th>
                <th>最大 PSI · A → B</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="({ x, y }, i) in matched"
                :key="x.id"
                :id="'comparison-row-' + i"
                :class="{ 'selected-row': i === selectedRow }"
              >
                <td>{{ i + 1 }} · {{ x.name }}</td>
                <td>
                  {{ display(x.evaluation?.metrics?.f1) }} →
                  {{ display(y.evaluation?.metrics?.f1) }}
                </td>
                <td>{{ display(x.maxPsi) }} → {{ display(y.maxPsi) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>
<style scoped>
.panel {
  min-width: 0;
}
select {
  width: 100%;
  min-width: 0;
}
.panel-body p {
  overflow-wrap: anywhere;
  margin-top: 10px;
}
</style>
