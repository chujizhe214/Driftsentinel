<script setup lang="ts">
import { computed, reactive, ref, shallowReactive, useId } from 'vue'
import type { ChartConfiguration } from 'chart.js'
import { number, percent } from '../api'
import { chartPalette } from '../chartPalette'
import type { Detection, Rules } from '../types'
import { explainRisk } from '../driftRisk'
import Chart from './Chart.vue'
import Icon from './Icon.vue'

const props = defineProps<{
  fields: Detection[]
  referenceDistributions?: Record<string, { labels: string[]; values: number[] }>
  rules: Rules
  comparing: boolean
  compact?: boolean
  pvalueCorrection?: 'benjamini-hochberg'
}>()
const reportId = useId()
const risks = [
  { id: 'critical', label: '严重', color: 'var(--critical)' },
  { id: 'warning', label: '关注', color: 'var(--amber)' },
  { id: 'statistical', label: '仅统计显著', color: 'var(--blue)' },
  { id: 'stable', label: '稳定', color: 'var(--green)' },
] as const
const annotated = computed(() => props.fields.map(field => ({
  field, ...explainRisk(field, props.rules, !!props.pvalueCorrection),
})))
const riskLabels = { statistical: '统计显著', critical: '严重', warning: '关注', stable: '稳定' }
const filter = ref<(typeof risks)[number]['id'] | 'all'>('all')
const sortByMissing = ref(false)
const psiSort = ref<'ascending' | 'descending'>('descending')
const query = ref('')
const expandedField = ref<string | null>(null)
const details = shallowReactive(new Map<string, ReturnType<typeof createDetail>>())
const counts = computed(() => ({
  critical: props.fields.filter((field) => field.risk === 'critical').length,
  warning: annotated.value.filter(row => row.level === 'warning').length,
  statistical: annotated.value.filter(row => row.level === 'statistical').length,
  stable: props.fields.filter((field) => field.risk === 'stable').length,
}))
const flagged = computed(() => props.fields.length - counts.value.stable)
function referenceShares(field: Detection) {
  if (field.distribution.reference) return field.distribution.reference
  const shared = props.referenceDistributions?.[field.name]
  return shared?.labels.join('\u0000') === field.distribution.labels.join('\u0000')
    ? shared.values
    : []
}
const fields = computed(() =>
  annotated.value
    .filter(({ field }) => field.name.toLowerCase().includes(query.value.trim().toLowerCase()))
    .filter(({ level }) => filter.value === 'all' || level === filter.value)
    .sort(({ field: a }, { field: b }) => sortByMissing.value
      ? (b.missing - b.referenceMissing) - (a.missing - a.referenceMissing)
      : psiSort.value === 'descending' ? b.psi - a.psi : a.psi - b.psi)
    .slice(0, props.compact ? 5 : undefined)
    .map(({ field, reason, level }) => ({
      field, reason, level,
      detail: details.get(field.name),
      detailId: reportId + '-detail-' + encodeURIComponent(field.name),
      distributionPeak: Math.max(
        0.001,
        ...referenceShares(field),
        ...field.distribution.current,
      ),
    })),
)
const currentLabel = computed(() => (props.comparing ? '待检测' : '当前场景'))
const series = computed(
  () =>
    [
      { key: 'reference', label: '基准', color: chartPalette.distributionBaseline },
      { key: 'current', label: currentLabel.value, color: chartPalette.distributionScenario },
    ] as const,
)
function createDetail(name: string) {
  const visible = reactive({ reference: true, current: true })
  const chart = computed<ChartConfiguration<'bar'>>(() => {
    const field = props.fields.find((field) => field.name === name)
    const distribution = field?.distribution
    const datasets = series.value.map(({ key, label, color }) => ({
      label,
      data: key === 'reference' && field ? referenceShares(field) : (distribution?.current ?? []),
      backgroundColor: color,
      borderRadius: 4,
      hidden: !visible[key],
    }))
    return {
      type: 'bar',
      data: { labels: distribution?.labels ?? [], datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: { legend: { display: false } },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: chartPalette.text, font: { size: 9 }, maxRotation: 0 },
          },
          y: {
            beginAtZero: true,
            suggestedMax: Math.max(0, ...datasets.flatMap(({ data }) => data)),
            grid: { color: chartPalette.grid },
            ticks: { color: chartPalette.text, font: { size: 9 } },
          },
        },
      },
    }
  })
  return { visible, chart }
}

function setFilter(risk: typeof filter.value) {
  filter.value = risk
  closeHiddenDetails()
}

function togglePsiSort() {
  if (sortByMissing.value) {
    sortByMissing.value = false
    psiSort.value = 'descending'
    closeHiddenDetails()
    return
  }
  psiSort.value = psiSort.value === 'descending' ? 'ascending' : 'descending'
  closeHiddenDetails()
}

function closeHiddenDetails() {
  const shown = new Set(fields.value.map(({ field }) => field.name))
  for (const name of details.keys()) {
    if (!shown.has(name)) details.delete(name)
  }
  if (expandedField.value !== null && !shown.has(expandedField.value)) expandedField.value = null
}

function toggleField(name: string) {
  if (expandedField.value === name) {
    expandedField.value = null
    return
  }
  const detail = details.get(name)
  if (detail) Object.assign(detail.visible, { reference: true, current: true })
  else details.set(name, createDetail(name))
  expandedField.value = name
}
</script>

<template>
  <section class="panel drift-report" :aria-labelledby="reportId + '-title'">
    <header class="panel-head wrap">
      <h2 :id="reportId + '-title'">字段漂移报告</h2>
      <label v-if="!compact" class="form-field">
        <input v-model="query" type="search" placeholder="搜索字段" aria-label="搜索字段" />
      </label>
    </header>
    <div class="drift-overview">
      <div>
        <div class="drift-total">
          <strong
            class="mono"
            :class="counts.critical ? 'text-danger' : flagged ? 'text-amber' : 'green'"
          >
            {{ flagged }} / {{ props.fields.length }}
          </strong>
          <span class="small muted">字段触发检测规则</span>
        </div>
        <p class="small muted">
          PSI 预警 ≥ {{ rules.warning }} · 严重 ≥ {{ rules.critical }}
          ·
          {{ pvalueCorrection ? 'KS / χ² p 值经 BH 校正' : '旧结果使用原始 KS / χ² p 值' }} · p &lt; {{ rules.pvalue }}
        </p>
      </div>
      <div>
        <div class="drift-track" aria-hidden="true">
          <span
            v-for="risk in risks.filter(({ id }) => counts[id])"
            :key="risk.id"
            :style="{ flex: counts[risk.id], backgroundColor: risk.color }"
          ></span>
        </div>
        <div class="drift-filters" role="group" aria-label="字段风险筛选">
          <button v-if="!compact" class="btn sm" type="button" :aria-pressed="sortByMissing"
            @click="sortByMissing = !sortByMissing">缺失率增幅 ↓</button>
          <button
            type="button"
            class="btn sm"
            :aria-pressed="filter === 'all'"
            @click="setFilter('all')"
          >
            全部 {{ props.fields.length }}
          </button>
          <button
            v-for="risk in risks"
            :key="risk.id"
            type="button"
            class="btn sm"
            :style="{ color: risk.color }"
            :aria-pressed="filter === risk.id"
            @click="setFilter(risk.id)"
          >
            <span class="distribution-swatch" :style="{ backgroundColor: risk.color }"></span>
            {{ risk.label }} {{ counts[risk.id] }}
          </button>
        </div>
      </div>
    </div>
    <div class="table-scroll drift-table">
      <table>
        <colgroup>
          <col class="field-col" />
          <col />
          <col />
          <col class="psi-col" />
          <col class="risk-col" />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">字段</th>
            <th v-for="item in series" :key="item.key" scope="col">
              <span class="distribution-swatch" :style="{ backgroundColor: item.color }"></span>
              {{ item.label }}分布
            </th>
            <th scope="col" :aria-sort="sortByMissing ? 'none' : psiSort">
              <button type="button" class="link-button" @click="togglePsiSort">
                PSI
                <span v-if="!sortByMissing" aria-hidden="true">{{ psiSort === 'descending' ? '↓' : '↑' }}</span>
              </button>
            </th>
            <th scope="col">风险</th>
          </tr>
        </thead>
        <tbody>
          <template
            v-for="{ field, level, reason, detail, detailId, distributionPeak } in fields"
            :key="field.name"
          >
            <tr :class="{ 'selected-row': expandedField === field.name }">
              <td>
                <button
                  type="button"
                  class="link-button drift-field"
                  :aria-label="field.name"
                  :aria-expanded="expandedField === field.name"
                  :aria-controls="detail ? detailId : undefined"
                  @click="toggleField(field.name)"
                >
                  <Icon name="right" :size="13" />
                  <span>
                    <strong>{{ field.name }}</strong>
                    <small>
                      {{ field.type === 'numeric' ? '数值' : '类别' }}
                      <template v-if="sortByMissing || field.missing !== field.referenceMissing">
                        · 缺失 {{ percent(field.referenceMissing, 2) }} → {{ percent(field.missing, 2) }}
                      </template>
                    </small>
                  </span>
                </button>
              </td>
              <td v-for="item in series" :key="item.key">
                <span class="mini-distribution" :style="{ color: item.color }" aria-hidden="true">
                  <span
                    v-for="(value, index) in field.distribution[item.key]"
                    :key="index"
                    :style="{ height: (value / distributionPeak) * 100 + '%' }"
                  ></span>
                </span>
              </td>
              <td>
                <div class="table-bar" :class="level">
                  <small class="mono">{{ number(field.psi) }}</small>
                  <span aria-hidden="true">
                    <i
                      :style="{ width: Math.min(100, (field.psi / rules.critical) * 100) + '%' }"
                    ></i>
                  </span>
                </div>
              </td>
              <td>
                <span class="tag" :class="level">{{ riskLabels[level] }}</span>
                <small v-if="reason" class="field-reason">{{ reason }}</small>
                <small v-else-if="field.method === 'psi_only'" class="field-reason">仅 PSI</small>
              </td>
            </tr>
            <tr v-if="detail">
              <td :id="detailId" colspan="5" class="drift-detail-cell">
                <Transition name="drift-detail" appear @after-leave="details.delete(field.name)">
                  <div
                    v-show="expandedField === field.name"
                    :inert="expandedField !== field.name"
                    class="drift-detail-collapse"
                  >
                    <div class="drift-detail-clip">
                      <div class="drift-detail">
                        <div>
                          <div class="drift-chart-heading">
                            <h3>样本分布</h3>
                            <div
                              class="distribution-legend"
                              role="group"
                              aria-label="选择要显示的分布"
                            >
                              <button
                                v-for="item in series"
                                :key="item.key"
                                type="button"
                                class="btn sm"
                                :aria-pressed="detail.visible[item.key]"
                                :aria-controls="detailId + '-chart'"
                                @click="detail.visible[item.key] = !detail.visible[item.key]"
                              >
                                <span
                                  class="distribution-swatch"
                                  :style="{ backgroundColor: item.color }"
                                ></span>
                                {{ item.label }}
                                <Icon
                                  :name="detail.visible[item.key] ? 'eye' : 'eye-off'"
                                  :size="13"
                                />
                              </button>
                            </div>
                          </div>
                          <Chart
                            :id="detailId + '-chart'"
                            :config="detail.chart.value"
                            :label="
                              field.name +
                              (comparing ? '基准和待检测分布柱状图' : '基准和场景分布柱状图')
                            "
                            :height="220"
                          />
                          <p class="small muted">
                            <template v-if="field.type === 'numeric'">
                              纵轴为样本占比。数值字段以基准分位数分箱，两端包含超出基准范围的样本。
                            </template>
                            <template v-else-if="field.distribution.categoryCount != null">
                              全部 {{ field.distribution.categoryCount }} 类参与 PSI 计算。
                              新增 {{ field.distribution.newCategories }} 类，占本批 {{ percent(field.distribution.newCategoryShare, 2) }}，
                              消失 {{ field.distribution.lostCategories }} 类。
                              <template v-if="field.distribution.categoryCount > 12">图中仅列前 12 类，其余合并。稀有类别可能放大 PSI，请核对是否为标识列。</template>
                            </template>
                            <template v-else>历史结果按前 12 类与剩余类别合并计算 PSI。</template>
                          </p>
                        </div>
                        <dl class="drift-facts">
                          <div v-if="!field.methodNote" class="kv">
                            <dt>{{ field.method === 'ks' ? 'KS 统计量' : 'χ² 统计量' }}</dt>
                            <dd>{{ number(field.statistic) }}</dd>
                          </div>
                          <div v-if="field.methodNote" class="kv">
                            <dt>统计说明</dt>
                            <dd>{{ field.methodNote }}</dd>
                          </div>
                          <div v-if="!field.methodNote" class="kv">
                            <dt>原始 p 值</dt>
                            <dd>
                              {{
                                field.pvalue !== null && field.pvalue < 0.001
                                  ? '< 0.001'
                                  : number(field.pvalue)
                              }}
                            </dd>
                          </div>
                          <div v-if="field.adjustedPvalue != null" class="kv">
                            <dt>BH 校正后 p 值</dt>
                            <dd>
                              {{
                                field.adjustedPvalue < 0.001
                                  ? '< 0.001'
                                  : number(field.adjustedPvalue)
                              }}
                            </dd>
                          </div>
                          <div class="kv">
                            <dt>基准缺失率</dt>
                            <dd>{{ percent(field.referenceMissing) }}</dd>
                          </div>
                          <div class="kv">
                            <dt>{{ currentLabel }}缺失率</dt>
                            <dd>{{ percent(field.missing, 4).replace(/\.?0+%$/, '%') }}</dd>
                          </div>
                          <div v-if="field.missingThreshold !== undefined" class="kv">
                            <dt>缺失率规则</dt>
                            <dd>
                              &gt;
                              {{ percent(field.missingThreshold, 4).replace(/\.?0+%$/, '%') }} ·
                              {{ field.missing > field.missingThreshold ? '已触发' : '未触发' }}
                            </dd>
                          </div>
                        </dl>
                        <p v-if="pvalueCorrection && !field.methodNote" class="small muted drift-pvalue-note">
                          同批次各字段的原始 KS / 卡方 p 值经 Benjamini–Hochberg
                          方法校正后，再按校正后 p 值判断统计检验风险。
                        </p>
                      </div>
                    </div>
                  </div>
                </Transition>
              </td>
            </tr>
          </template>
          <tr v-if="!fields.length"><td colspan="5" class="muted">没有符合筛选条件的字段。</td></tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.tag.statistical { color: var(--blue); background: var(--blue-soft) }
.table-bar.statistical { --risk-color: var(--blue) }
.field-reason { display: block; color: var(--muted); margin-top: 3px; white-space: normal; font-size: 11px }
.drift-overview {
  display: grid;
  grid-template-columns: minmax(160px, 0.7fr) minmax(0, 1fr);
  align-items: center;
  gap: 14px 26px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--line);
}
.drift-total {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
}
.drift-total strong {
  font-size: 22px;
}
.drift-total .green {
  color: var(--green);
}
.drift-track {
  display: flex;
  gap: 2px;
  height: 5px;
  margin-bottom: 8px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--raised);
}
.drift-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.drift-filters .btn {
  min-height: 26px;
  padding: 3px 8px;
  border-color: transparent;
  background: transparent;
  border-radius: 999px;
  font-size: 11px;
}
.drift-filters .btn:is(:hover, [aria-pressed='true']) {
  background: var(--raised);
  border-color: var(--control-line);
}
.drift-filters .distribution-swatch,
th .distribution-swatch {
  width: 6px;
  height: 6px;
}
th .distribution-swatch {
  display: inline-block;
  margin-right: 3px;
}
.drift-table table {
  table-layout: fixed;
  min-width: 275px;
}
.drift-table .field-col {
  width: 30%;
}
.drift-table .psi-col {
  width: 14%;
}
.drift-table .risk-col {
  width: 12%;
}
.drift-table td,
.drift-table th {
  padding: 8px 12px;
}
.drift-field {
  width: 100%;
  text-align: left;
  white-space: normal;
  gap: 6px;
}
.drift-field span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.drift-field small {
  display: block;
  color: var(--muted);
  font-size: 10px;
}
.drift-field svg {
  flex: none;
  transition: transform 0.18s ease;
}
.drift-field[aria-expanded='true'] svg {
  transform: rotate(90deg);
}
.mini-distribution {
  display: flex;
  align-items: end;
  gap: 2px;
  width: min(100%, 132px);
  height: 27px;
  border-bottom: 1px solid var(--control-line);
}
.mini-distribution > span {
  flex: 1;
  background: currentColor;
  border-radius: 2px 2px 0 0;
}
.drift-table .table-bar {
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.drift-table .table-bar > span {
  width: min(100%, 55px);
}
.drift-table .drift-detail-cell {
  padding: 0;
  white-space: normal;
  background: var(--field);
}
.drift-detail-collapse {
  display: grid;
  grid-template-rows: 1fr;
}
.drift-detail-enter-active,
.drift-detail-leave-active {
  transition: grid-template-rows 0.26s ease;
}
.drift-detail-enter-from,
.drift-detail-leave-to {
  grid-template-rows: 0fr;
}
.drift-detail-clip {
  min-height: 0;
  overflow: hidden;
}
.drift-detail {
  display: grid;
  grid-template-columns: minmax(0, 1.8fr) minmax(175px, 1fr);
  gap: 18px;
  padding: 14px 16px;
}
.drift-chart-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 7px;
}
.drift-chart-heading h3 {
  font-size: 12px;
}
.drift-chart-heading .distribution-legend {
  margin-bottom: 0;
  gap: 4px;
}
.drift-facts {
  margin: 0;
}
.drift-facts dt {
  color: var(--muted);
}
.drift-facts dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 760px) {
  .drift-overview,
  .drift-detail {
    grid-template-columns: minmax(0, 1fr);
  }
  .drift-table .risk-col {
    width: 16%;
  }
  .drift-table td,
  .drift-table th {
    padding-inline: 5px;
  }
  .drift-table th .distribution-swatch {
    display: none;
  }
  .drift-field {
    gap: 2px;
  }
  .drift-field svg {
    width: 10px;
  }
  .drift-table .tag {
    padding-inline: 4px;
  }
  .mini-distribution {
    height: 22px;
    gap: 1px;
  }
}
</style>
