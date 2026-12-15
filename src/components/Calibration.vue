<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { ChartConfiguration } from 'chart.js'
import type { CalibrationBatch, CalibrationResult, Experiment, Rules } from '../types'
import { defaultRules, guest, online, store, run, saveRules, notify } from '../store'
import { api, date, number, percent, post } from '../api'
import { chartPalette } from '../chartPalette'
import Icon from './Icon.vue'
import Chart from './Chart.vue'
const props = defineProps<{ experiment: Experiment }>()
const router = useRouter()
const calibrationId = useId()
const guideOpen = ref(false)
const thresholdsExpanded = ref(false)
const reasonExpanded = ref(false)
const adopted = ref(false)
const performanceAdopted = ref(false)
let viewVersion = 0
const family = ref<'psi' | 'pvalue' | 'missing'>('psi')
const missingField = ref<string | null>(null)
const source = ref<'stress' | 'batches'>('stress')
const batches = ref<CalibrationBatch[] | null>(null)
const chosenBatches = ref<string[]>([])
const batchCalibration = ref<CalibrationResult | null>(null)
const batchBusy = ref(false)
const batchError = ref('')
const canUseBatches = computed(
  () => !guest.value && !!props.experiment.request.model_id && !!props.experiment.request.label,
)
const batchPath = computed(() => `/experiments/${props.experiment.id}/calibration-batches`)
const selectedBatchCounts = computed(() => {
  const chosen = new Set(chosenBatches.value)
  const rows = (batches.value || []).filter((batch) => chosen.has(batch.id))
  const affected = rows.filter(
    (batch) => batch.f1Drop >= props.experiment.request.rules.impact,
  ).length
  return { affected, other: rows.length - affected }
})
async function showBatches() {
  missingField.value = null
  source.value = 'batches'
  if (batches.value || batchBusy.value) return
  batchBusy.value = true
  batchError.value = ''
  try {
    batches.value = await api<CalibrationBatch[]>(batchPath.value)
  } catch (error) {
    batchError.value = (error as Error).message
  } finally {
    batchBusy.value = false
  }
}
function showStress() {
  source.value = 'stress'
  missingField.value = null
}
async function runBatchCalibration() {
  batchBusy.value = true
  batchError.value = ''
  try {
    batchCalibration.value = await post<CalibrationResult>(batchPath.value, {
      experiment_ids: chosenBatches.value,
    })
    missingField.value = null
  } catch (error) {
    batchError.value = (error as Error).message
  } finally {
    batchBusy.value = false
  }
}
const hasPvalueCorrection = computed(
  () =>
    source.value === 'batches' ||
    props.experiment.result?.pvalueCorrection === 'benjamini-hochberg',
)
const familyLabels = {
  psi: 'PSI',
  pvalue: 'KS / 卡方 p 值',
  missing: '缺失率',
} as const
const currentFamilyLabel = computed(() =>
  family.value === 'pvalue'
    ? hasPvalueCorrection.value
      ? 'BH 校正后 KS / 卡方 p 值'
      : 'KS / 卡方原始 p 值'
    : familyLabels[family.value],
)
const pvaluePrefix = computed(() => (hasPvalueCorrection.value ? 'BH 校正后 p < ' : '原始 p < '))
const cal = computed(() =>
  source.value === 'batches' ? batchCalibration.value : props.experiment.result!.calibration,
)
const missingFields = computed(() => Object.entries(cal.value?.missingFields || {}))
const field = computed(() =>
  family.value === 'missing'
    ? missingFields.value.find(([name]) => name === missingField.value)?.[0]
    : undefined,
)
const current = computed(() =>
  field.value === undefined
    ? cal.value?.families[family.value]
    : cal.value?.missingFields?.[field.value],
)
watch(
  [family, source, field, current],
  () => {
    viewVersion += 1
    adopted.value = false
    performanceAdopted.value = false
    thresholdsExpanded.value = false
    reasonExpanded.value = false
  },
  { flush: 'sync' },
)
const screening = computed(() => cal.value?.screening)
const performance = computed(() => cal.value?.psiPerformance)
const legacyNotice = '历史实验未经过留出复测。重新运行压力测试即可验证候选阈值。'
const matter = computed(() => (screening.value?.source === 'batches' ? '批次' : '场景'))
const selected = computed(() => screening.value && current.value?.candidate)
const verified = computed(() => selected.value && current.value?.validation && current.value.best)
const stabilityNotice = computed(() => {
  const minimum = screening.value?.minScenariosPerClass
  const validation = current.value?.validation
  if (!verified.value || !selected.value || !minimum || !validation) return ''
  const evidence = [selected.value, validation]
  const barelyMeets = evidence.some(
    (score) => score.tp + score.fn === minimum || score.fp + score.tn === minimum,
  )
  return barelyMeets ? '场景数刚达最低要求，建议增加场景或强度后再确认。' : ''
})
const performanceStabilityNotice = computed(() => {
  const minimum = screening.value?.minScenariosPerClass
  const candidate = performance.value?.candidate
  const validation = performance.value?.validation
  if (!performance.value?.best || !minimum || !candidate || !validation) return ''
  const barelyMeets = [candidate, validation].some(
    (score) => score.tp + score.fn === minimum || score.fp + score.tn === minimum,
  )
  return barelyMeets ? '场景数刚达最低要求，建议增加场景或强度后再确认。' : ''
})
const diagnostics = computed(() => {
  const criteria = screening.value
  const validation = current.value?.validation
  const rows = selected.value ? (validation ? [validation] : []) : (current.value?.rows ?? [])
  const first = rows[0]
  if (!criteria?.tuningSamples || !first) return null
  const affected = first.tp + first.fn
  const other = first.fp + first.tn
  const scored = rows.filter((row) => row.falseAlarm !== null && row.recall !== null)
  const qualifyingRecall = scored.filter((row) => row.recall! >= criteria.minRecall)
  const qualifyingAlarm = scored.filter((row) => row.falseAlarm! <= criteria.maxFalseAlarm)
  return {
    group: validation ? '复测组' : '选阈组',
    affected,
    other,
    lowestAlert: qualifyingRecall.length ? Math.min(...qualifyingRecall.map((row) => row.falseAlarm!)) : null,
    maxRecall: scored.length ? Math.max(...scored.map((row) => row.recall!)) : null,
    maxRecallAtLowAlert: qualifyingAlarm.length ? Math.max(...qualifyingAlarm.map((row) => row.recall!)) : null,
  }
})
const failureReason = computed(() => {
  const report = current.value
  if (!report) return { message: `当前实验没有适用于此检测器的${matter.value}。` }
  const criteria = screening.value
  if (!criteria) return { message: legacyNotice }
  const scores = diagnostics.value
  if (scores && !report.reason?.includes('无法计算有效 F1')) {
    const { minScenariosPerClass: minimum, minRecall, maxFalseAlarm } = criteria
    const { group, affected, other, lowestAlert, maxRecall, maxRecallAtLowAlert } = scores
    if (Math.min(affected, other) < minimum) {
      const next = source.value === 'batches' ? '请增加批次' : '请增加场景或调整强度'
      return { message: `${group}达标${matter.value} ${affected}/${minimum}、未达标 ${other}/${minimum}，${next}。` }
    }
    const alert = report.validation?.falseAlarm ?? lowestAlert
    if (alert !== null && alert > maxFalseAlarm) {
      return {
        label: report.validation ? `${group}正常${matter.value}告警率` : `正常${matter.value}告警率最低`,
        value: percent(alert),
        requirement: `≤ ${percent(maxFalseAlarm, 0)}`,
      }
    }
    const recall = maxRecallAtLowAlert ?? maxRecall
    if (recall !== null && recall < minRecall) {
      return {
        label: `${group}检出率${report.validation ? '' : '最高'}`,
        value: percent(recall, 0),
        requirement: `≥ ${percent(minRecall, 0)}`,
      }
    }
  }
  return { message: report.reason || '候选阈值尚未完成留出复测。' }
})
const thresholdPrefix = computed(() => {
  if (family.value === 'pvalue') return pvaluePrefix.value
  return family.value === 'missing' && screening.value ? '> ' : '≥ '
})
const trialPoint = computed(() => {
  if (
    verified.value ||
    (!screening.value && family.value === 'missing') ||
    (family.value === 'pvalue' && !hasPvalueCorrection.value)
  )
    return undefined
  const minRecall = screening.value?.minRecall ?? 0.5
  const maxAlarm = screening.value?.maxFalseAlarm ?? 0.25
  // Keep a locked candidate if it was tested. Other rows only describe selection data.
  const rows = selected.value ? [selected.value] : (current.value?.rows ?? [])
  const informative = rows.filter(
    (row) =>
      row.tp > 0 &&
      row.fp + row.tn > 0 &&
      row.recall != null &&
      row.falseAlarm != null &&
      (family.value !== 'psi' || row.tn > 0),
  )
  const recallQualified = informative.filter((row) => row.recall! >= minRecall)
  const direction = family.value === 'pvalue' ? -1 : 1
  const strictest = (a: number, b: number) => direction * (b - a)
  if (recallQualified.length) {
    return recallQualified.sort(
      (a, b) =>
        a.falseAlarm! - b.falseAlarm! ||
        b.recall! - a.recall! ||
        strictest(a.threshold, b.threshold),
    )[0]
  }
  return informative
    .filter((row) => row.falseAlarm! <= maxAlarm)
    .sort(
      (a, b) =>
        b.recall! - a.recall! ||
        a.falseAlarm! - b.falseAlarm! ||
        strictest(a.threshold, b.threshold),
    )[0]
})
const currentThreshold = computed(() => {
  if (family.value === 'psi') return store.rules.warning
  if (family.value === 'pvalue') return store.rules.pvalue
  const { dataset_id, model_id } = props.experiment.request
  const fieldRule = store.rules.field_missing?.find(
    (entry) =>
      entry.dataset_id === dataset_id && entry.model_id === model_id && entry.field === field.value,
  )
  return fieldRule?.threshold ?? store.rules.missing
})
const collapsedRows = computed(() => {
  const rows = current.value?.rows ?? []
  const keyRows = rows.filter(
    (row, index) =>
      index === 0 ||
      row.threshold === selected.value?.threshold ||
      row.threshold === trialPoint.value?.threshold ||
      row.threshold === currentThreshold.value,
  )
  for (const row of rows) {
    if (keyRows.length >= 3) break
    if (!keyRows.includes(row)) keyRows.push(row)
  }
  return rows.filter((row) => keyRows.includes(row))
})
const trialThreshold = computed(
  () =>
    trialPoint.value?.threshold ??
    (family.value === 'psi' ? defaultRules.warning : defaultRules[family.value]),
)
const trialComparison = computed(() => {
  const threshold = currentThreshold.value
  const currentLabel = threshold.toLocaleString('en-US', {
    minimumFractionDigits: family.value === 'pvalue' ? 3 : 2,
    maximumFractionDigits: 15,
  })
  if (trialThreshold.value === threshold) return `与当前 ${currentLabel} 相同`
  const stricter = family.value === 'pvalue'
    ? trialThreshold.value < threshold
    : trialThreshold.value > threshold
  return `比当前 ${currentLabel} ${stricter ? '更严格' : '更宽松'}`
})
const trialPrefix = computed(
  () => ({ psi: 'PSI ≥ ', pvalue: 'BH p < ', missing: '缺失率 > ' })[family.value],
)
const canTrial = computed(() => {
  const request = props.experiment.request
  return (
    store.datasets.some((item) => item.id === request.dataset_id) &&
    (!request.current_dataset_id ||
      store.datasets.some((item) => item.id === request.current_dataset_id)) &&
    (!request.model_id || store.models.some((item) => item.id === request.model_id))
  )
})
const trialCritical = computed(() => {
  if (family.value !== 'psi') return undefined
  const critical = props.experiment.request.rules.critical
  return trialThreshold.value >= critical
    ? Math.round((trialThreshold.value + 0.1) * 100) / 100
    : undefined
})
const psiConflict = computed(
  () =>
    family.value === 'psi' && verified.value && verified.value.threshold >= store.rules.critical,
)
const evidence = computed(() => {
  if (!selected.value) return []
  const groups = [{ name: '选阈组', score: selected.value }]
  if (current.value?.validation) groups.push({ name: '复测组', score: current.value.validation })
  return groups
})
const busy = ref(false)
const config = computed<ChartConfiguration>(() => ({
  type: 'line',
  data: {
    labels: current.value?.rows.map((r) => String(r.threshold)) || [],
    datasets: [
      {
        label: `影响${matter.value}检出率`,
        data: current.value?.rows.map((r) => r.recall) || [],
        borderColor: chartPalette.recall,
        borderWidth: 2,
        pointRadius: 3,
        tension: 0.2,
      },
      {
        label: `未达影响标准${matter.value}告警率`,
        data: current.value?.rows.map((r) => r.falseAlarm) || [],
        borderColor: chartPalette.falseAlarm,
        borderDash: [6, 4],
        borderWidth: 2,
        pointRadius: 3,
        tension: 0.2,
      },
      {
        label: '漏报率',
        data: current.value?.rows.map((r) => r.missRate) || [],
        borderColor: chartPalette.missRate,
        borderDash: [2, 4],
        borderWidth: 2,
        pointRadius: 3,
        tension: 0.2,
      },
    ],
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    plugins: {
      legend: {
        position: 'top',
        align: 'end',
        labels: {
          usePointStyle: true,
          boxWidth: 5,
          boxHeight: 5,
          font: { size: 10 },
          color: chartPalette.lineText,
        },
      },
    },
    scales: {
      x: { grid: { display: false }, ticks: { font: { size: 10 }, color: chartPalette.lineText } },
      y: {
        min: 0,
        max: 1,
        grid: { color: chartPalette.lineGrid },
        ticks: { font: { size: 10 }, color: chartPalette.lineText },
      },
    },
  },
}))
function rulesWithThreshold(base: Rules, value: number) {
  const rules = { ...base }
  if (family.value === 'psi') rules.warning = value
  if (family.value === 'pvalue') rules.pvalue = value
  if (family.value === 'missing') {
    const { dataset_id, model_id } = props.experiment.request
    if (field.value !== undefined) {
      if (!model_id) return rules
      const name = field.value
      rules.field_missing = [
        ...(rules.field_missing || []).filter(
          (entry) =>
            entry.dataset_id !== dataset_id || entry.model_id !== model_id || entry.field !== name,
        ),
        { dataset_id, model_id, field: name, threshold: value },
      ]
    } else rules.missing = value
  }
  return rules
}
async function runTrial() {
  if (store.running || !canTrial.value || verified.value || guest.value) return
  const request = props.experiment.request
  const rules = rulesWithThreshold(request.rules, trialThreshold.value)
  if (trialCritical.value !== undefined) rules.critical = trialCritical.value
  const name = `${request.name.slice(0, 84)} · 阈值试跑`
  await router.replace({ query: { tab: 'results' } })
  await run({ ...request, name, rules })
}
async function apply() {
  const value = verified.value?.threshold
  if (value === undefined || psiConflict.value || busy.value || guest.value || adopted.value) return
  const version = viewVersion
  busy.value = true
  try {
    await saveRules(rulesWithThreshold(store.rules, value))
    if (version === viewVersion) adopted.value = true
  } catch (e) {
    notify(String(e), true)
  } finally {
    busy.value = false
  }
}
async function applyPerformance() {
  const report = performance.value
  const { dataset_id, model_id } = props.experiment.request
  if (!report?.best || !model_id || busy.value || guest.value || performanceAdopted.value) return
  const version = viewVersion
  busy.value = true
  const rules = { ...store.rules }
  rules.psi_performance = [
    ...(rules.psi_performance || []).filter(
      (entry) => entry.dataset_id !== dataset_id || entry.model_id !== model_id,
    ),
    { dataset_id, model_id, field: report.field, threshold: report.best.threshold },
  ]
  try {
    await saveRules(rules)
    if (version === viewVersion) performanceAdopted.value = true
  } catch (error) {
    notify(String(error), true)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="mb-20">
    <div class="calibration-guide-row">
      <p class="small muted">
        数据监控起点：PSI ≥ {{ number(defaultRules.warning, 2) }} · BH p &lt;
        {{ defaultRules.pvalue }} · 缺失率 &gt; {{ percent(defaultRules.missing, 0) }}
      </p>
      <button
        type="button"
        class="link-button"
        :aria-expanded="guideOpen"
        :aria-controls="calibrationId + '-guide'"
        @click="guideOpen = !guideOpen"
      >
        校准说明
        <Icon name="chevron" :size="13" />
      </button>
    </div>
    <div v-show="guideOpen" :id="calibrationId + '-guide'" class="info-strip mt-12">
      <Icon name="info" :size="15" />
      <div class="calibration-guide-text">
        <p>
          F1 下降 ≥
          <strong>{{ (experiment.request.rules.impact * 100).toFixed(1) }}pp</strong>
          记为受影响。{{
            source === 'batches' ? '适用于本次基准和模型。' : '适用于本次数据、模型、样本量和场景。'
          }}
        </p>
        <template v-if="screening">
          <p v-if="screening.source === 'batches'">
            选阈组 {{ screening.tuningSamples }} 批，复测组 {{ screening.validationSamples }} 批。
            影响达标 {{ screening.affectedBatches }} 批，未达标 {{ screening.otherBatches }} 批。
          </p>
          <p v-else-if="screening.tuningSamples && screening.validationSamples">
            选阈组 {{ screening.tuningSamples }} 行，复测组
            {{ screening.validationSamples }} 行，样本互不重叠。
          </p>
          <p>
            两组各需至少 {{ screening.minScenariosPerClass }} 个达标{{ matter }}、
            {{ screening.minScenariosPerClass }} 个未达标{{ matter }}。检出率 ≥
            {{ percent(screening.minRecall, 0) }}，告警率 ≤
            {{ percent(screening.maxFalseAlarm, 0) }}。
          </p>
          <p v-if="source === 'stress'">
            无变化对照组和重复配置不计入筛选。缺失率校准使用含缺失扰动的场景，p
            值校准跳过单独的缺失扰动。
          </p>
        </template>
        <p v-if="cal?.available">
          KS / 卡方检验的敏感度随样本量变化。{{
            hasPvalueCorrection
              ? `p 值校准使用每个${matter}中最小的 BH 校正后 p 值。`
              : '此历史实验的 p 值校准使用原始检验 p 值。'
          }}
        </p>
      </div>
    </div>
  </div>
  <div v-if="canUseBatches" class="pill-row mb-20">
    <button class="pill" :class="{ active: source === 'stress' }" @click="showStress">
      模拟压力校准
    </button>
    <button class="pill" :class="{ active: source === 'batches' }" @click="showBatches">
      真实批次校准
    </button>
  </div>
  <section v-if="source === 'batches'" class="panel mb-20">
    <header class="panel-head"><h2>选择用于校准的真实批次</h2></header>
    <div class="panel-body stack">
      <p class="small muted">
        选择同一基准、模型和标签下的独立批次，覆盖正常与 F1
        下降情况。系统会按影响标准分组并拆分选阈组、复测组。
      </p>
      <p v-if="batchError" class="error-box" role="alert">{{ batchError }}</p>
      <p v-if="batchBusy" class="muted" role="status">正在读取批次或计算阈值…</p>
      <div v-if="batches?.length" class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>选择</th>
              <th>待检测批次 / 实验</th>
              <th>实验时间</th>
              <th class="num">行数</th>
              <th class="num">F1 下降</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="batch in batches" :key="batch.id">
              <td>
                <input
                  v-model="chosenBatches"
                  type="checkbox"
                  :value="batch.id"
                  :aria-label="`选择 ${batch.name}`"
                  :disabled="
                    batchBusy || (chosenBatches.length >= 40 && !chosenBatches.includes(batch.id))
                  "
                  @change="batchCalibration = null"
                />
              </td>
              <td>
                {{ batch.datasetName || batch.name }}
                <small class="muted">· {{ batch.name }}</small>
              </td>
              <td>{{ date(batch.createdAt) }}</td>
              <td class="num">{{ batch.rows }}</td>
              <td class="num">{{ (100 * batch.f1Drop).toFixed(2) }}pp</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="batches && !batchBusy" class="muted">
        暂无符合条件的真实批次。请先用相同基准和模型，运行带真实标签的实际数据对比。
      </p>
      <div v-if="batches?.length" class="pill-row">
        <button
          class="btn primary"
          type="button"
          :disabled="batchBusy || !chosenBatches.length"
          @click="runBatchCalibration"
        >
          评估已选批次
        </button>
        <span class="small muted">
          已选 {{ selectedBatchCounts.affected }} 个 F1 下降达标、{{ selectedBatchCounts.other }}
          个未达标批次。两类各至少需要 4 个。
        </span>
      </div>
    </div>
  </section>
  <section v-if="cal && !cal.available" class="panel">
    <div class="empty-state">
      <div class="empty-symbol"><Icon name="target" :size="23" /></div>
      <h3>当前实验无法校准阈值</h3>
      <p>{{ cal.reason }}</p>
      <RouterLink v-if="experiment.request.mode === 'compare'" to="/rules" class="btn">
        查看监控规则
        <Icon name="arrow" />
      </RouterLink>
      <RouterLink v-else-if="!online" to="/models" class="btn">
        接入模型
        <Icon name="arrow" />
      </RouterLink>
    </div>
  </section>
  <div v-else-if="cal" class="stack">
    <div v-if="family === 'missing' && missingFields.length" class="form-field">
      <label for="calibration-missing-field">缺失率校准范围</label>
      <select id="calibration-missing-field" v-model="missingField">
        <option :value="null">整批 · 任意字段超过阈值</option>
        <option v-for="[name] in missingFields" :key="name" :value="name">{{ name }}</option>
      </select>
      <small v-if="field !== undefined && source === 'stress'">
        使用此字段单独缺失的场景。可在场景配置中为该字段试不同强度。
      </small>
      <small v-if="field !== undefined && source === 'batches'">
        用所选真实批次的字段缺失率检验候选值。
      </small>
    </div>
    <div class="pill-row">
      <button
        v-for="(label, key) in familyLabels"
        :key="key"
        class="pill"
        :class="{ active: family === key }"
        @click="family = key"
      >
        {{ label }}
      </button>
    </div>
    <section class="panel" :class="{ 'trial-card': !verified }">
      <header v-if="verified" class="panel-head">
        <h2>{{ source === 'batches' ? '真实批次候选阈值' : '模拟候选阈值' }}</h2>
        <span class="small muted">
          {{ field === undefined ? currentFamilyLabel : `缺失率 · ${field}` }}
        </span>
      </header>
      <div v-if="verified && selected" class="panel-body">
        <div class="candidate-layout">
          <div class="recommendation candidate-threshold">
            <span>已通过留出复测</span>
            <strong>
              {{ family === 'pvalue' ? '' : familyLabels[family] + ' ' }}{{ thresholdPrefix
              }}{{ selected.threshold }}
            </strong>
          </div>
          <div class="table-scroll candidate-evidence">
            <table>
              <thead>
                <tr>
                  <th scope="col">样本组</th>
                  <th scope="col" class="num" :title="`达到影响标准的${matter}检出`">检出</th>
                  <th scope="col" class="num" :title="`未达影响标准的${matter}告警`">告警</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="{ name, score } in evidence" :key="name">
                  <th scope="row">{{ name }}</th>
                  <td class="num">
                    {{ score.tp }}/{{ score.tp + score.fn }} · {{ percent(score.recall, 0) }}
                  </td>
                  <td class="num">
                    {{ score.fp }}/{{ score.fp + score.tn }} · {{ percent(score.falseAlarm, 0) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="candidate-action">
            <p v-if="stabilityNotice" class="small text-amber">{{ stabilityNotice }}</p>
            <p v-if="psiConflict" class="small text-amber">
              此候选值须低于当前 PSI 严重阈值 {{ store.rules.critical }} 才能采用。
            </p>
            <RouterLink
              v-else-if="guest"
              :to="{ path: '/login', query: { next: '/rules' } }"
              class="btn"
            >
              登录后保存阈值
            </RouterLink>
            <div v-else class="calibration-actions">
              <button type="button" class="btn success" :disabled="busy || adopted" @click="apply">
                <Icon name="check" />
                {{ adopted ? '已采用' : '采用候选阈值' }}
              </button>
              <RouterLink v-if="adopted" to="/rules" class="link-button">查看监控规则</RouterLink>
            </div>
            <p v-if="field !== undefined" class="small muted">
              保存到 {{ experiment.datasetName }} · {{ experiment.modelName }} 的
              {{ field }} 字段规则。
            </p>
            <p v-else class="small muted">保存到全局监控规则。</p>
          </div>
        </div>
      </div>
      <div v-else class="trial-body">
        <div class="trial-layout">
          <div class="trial-summary">
            <span class="trial-status-icon" aria-hidden="true">
              <Icon name="warning" :size="18" />
            </span>
            <div class="trial-status">
              <h2>没有通过复测的候选</h2>
              <p v-if="failureReason.value" class="trial-failure">
                <span>{{ failureReason.label }}</span>
                <strong>{{ failureReason.value }}</strong>
                <span class="trial-limit">要求 {{ failureReason.requirement }}</span>
              </p>
              <p v-else class="trial-message">{{ failureReason.message }}</p>
              <button
                type="button"
                class="link-button trial-reason-toggle"
                :aria-controls="`${calibrationId}-trial-reason`"
                :aria-expanded="reasonExpanded"
                @click="reasonExpanded = !reasonExpanded"
              >
                {{ reasonExpanded ? '收起原因' : '展开原因' }}
                <Icon name="chevron" :size="14" />
              </button>
            </div>
          </div>
          <div class="trial-option">
            <div class="trial-option-head">
              <div class="trial-value">
                <span class="small muted">试跑起点（未验证）</span>
                <span v-if="field !== undefined" class="small muted"> · {{ field }}</span>
                <strong>{{ trialPrefix }}{{ trialThreshold }}</strong>
              </div>
              <div v-if="!guest && canTrial" class="trial-action">
                <button type="button" class="btn trial-button" :disabled="store.running" @click="runTrial">
                  <Icon name="play" :size="14" />
                  用此阈值试跑
                </button>
                <span class="small muted">仅本次生效</span>
              </div>
            </div>
            <ul class="trial-metrics small muted" aria-label="试跑数据">
              <li v-if="trialPoint" :title="screening?.tuningSamples ? '选阈组结果' : '本次实验结果'">
                检出 {{ trialPoint.tp }}/{{ trialPoint.tp + trialPoint.fn }}
              </li>
              <li v-if="trialPoint">
                正常{{ matter }}告警 {{ trialPoint.fp }}/{{ trialPoint.fp + trialPoint.tn }}
              </li>
              <li>{{ trialComparison }}</li>
            </ul>
          </div>
        </div>
        <div v-show="reasonExpanded" :id="`${calibrationId}-trial-reason`" class="trial-details small muted">
          <p v-if="diagnostics">
            {{ diagnostics.group }}有 {{ diagnostics.affected }} 个 F1 下降达标{{ matter }}和
            {{ diagnostics.other }} 个未达标{{ matter }}。未达标的{{ matter }}计入正常{{ matter }}。
          </p>
          <p v-if="screening">
            每组每类至少 {{ screening.minScenariosPerClass }} 个{{ matter }}，检出率 ≥
            {{ percent(screening.minRecall, 0) }}，正常{{ matter }}告警率 ≤ {{ percent(screening.maxFalseAlarm, 0) }}。
          </p>
          <p v-else>候选阈值须用独立样本检验检出率和正常{{ matter }}告警率。</p>
          <p v-if="!selected && diagnostics?.lowestAlert != null && screening && diagnostics.lowestAlert > screening.maxFalseAlarm">
            最低告警率取自检出率达标的阈值。
          </p>
          <p v-if="current?.validation && selected">
            复测组检出 {{ current.validation.tp }}/{{ current.validation.tp + current.validation.fn }}，
            正常{{ matter }}告警 {{ current.validation.fp }}/{{ current.validation.fp + current.validation.tn }}。
          </p>
          <p v-if="!guest && canTrial">
            试跑复用当前实验的数据和参数。
            <template v-if="trialCritical !== undefined">
              试跑时 PSI 严重阈值自动调到 {{ trialCritical }}。
            </template>
          </p>
        </div>
      </div>
    </section>
    <div v-if="current" class="grid two">
      <section class="panel">
        <header class="panel-head">
          <div>
            <h2>阈值权衡曲线</h2>
            <p>
              {{ screening?.tuningSamples ? '选阈组' : '实验结果' }} ·
              {{ current.count }} 个可评分{{ matter }}
            </p>
          </div>
          <Icon name="chart" class="muted" />
        </header>
        <div class="panel-body">
          <Chart
            :config="config"
            :label="`各阈值的${matter}检出率、告警率与漏报率`"
            :height="295"
          />
        </div>
      </section>
      <section class="panel threshold-table">
        <header class="panel-head">
          <h2>{{ source === 'batches' ? '各阈值的真实批次检测结果' : '各阈值的模拟检测结果' }}</h2>
          <span class="small muted">
            {{ screening?.tuningSamples ? '选阈组' : '实验结果' }} · 正例为 F1 下降达到影响标准的{{
              matter
            }}
          </span>
        </header>
        <div class="table-scroll" tabindex="0" role="region" aria-label="阈值检测结果表">
          <table :id="calibrationId + '-thresholds'">
            <thead>
              <tr>
                <th>阈值</th>
                <th class="num">TP</th>
                <th class="num">FP</th>
                <th class="num">FN</th>
                <th class="num">TN</th>
                <th class="num">召回</th>
                <th class="num">精确率</th>
                <th class="num" :title="`未达影响标准的${matter}告警率`">告警率</th>
                <th class="num">漏报率</th>
                <th>建议</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in thresholdsExpanded ? current.rows : collapsedRows"
                :key="r.threshold"
                :class="{ 'selected-row': r.threshold === (selected ?? trialPoint)?.threshold }"
              >
                <td class="mono">
                  {{ thresholdPrefix }}{{ number(r.threshold, family === 'pvalue' ? 3 : 2) }}
                </td>
                <td class="num">{{ r.tp }}</td>
                <td class="num">{{ r.fp }}</td>
                <td class="num">{{ r.fn }}</td>
                <td class="num">{{ r.tn }}</td>
                <td class="num" :style="{ color: chartPalette.recall }">
                  {{ percent(r.recall, 0) }}
                </td>
                <td class="num">{{ percent(r.precision, 0) }}</td>
                <td class="num" :style="{ color: chartPalette.falseAlarm }">
                  {{ percent(r.falseAlarm, 0) }}
                </td>
                <td class="num" :style="{ color: chartPalette.missRate }">
                  {{ percent(r.missRate, 0) }}
                </td>
                <td>
                  <span v-if="r.threshold === currentThreshold" class="tag gray">当前</span>
                  <span
                    v-if="r.threshold === selected?.threshold"
                    class="tag"
                    :class="{ green: verified }"
                  >
                    {{ verified ? '复测通过' : current.validation ? '复测未通过' : '复测未完成' }}
                  </span>
                  <span v-else-if="r.threshold === trialPoint?.threshold" class="tag">
                    试跑参考
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="collapsedRows.length < current.rows.length" class="threshold-table-footer">
          <button
            type="button"
            class="link-button"
            :aria-expanded="thresholdsExpanded"
            :aria-controls="calibrationId + '-thresholds'"
            @click="thresholdsExpanded = !thresholdsExpanded"
          >
            {{ thresholdsExpanded ? '收起阈值' : `展开全部 ${current.rows.length} 个阈值` }}
          </button>
        </div>
      </section>
    </div>
    <section v-if="family === 'psi' && performance?.candidate" class="panel">
      <header class="panel-head"><h2>单字段 PSI 性能预警</h2></header>
      <div class="panel-body stack">
        <p>
          <strong>
            {{ performance.field }} · PSI ≥
            {{ Number(performance.candidate.threshold.toPrecision(8)) }}
          </strong>
        </p>
        <p>
          选阈组检出 {{ performance.candidate.tp }}/{{
            performance.candidate.tp + performance.candidate.fn
          }}， 未达影响标准仍告警 {{ performance.candidate.fp }}/{{
            performance.candidate.fp + performance.candidate.tn
          }}。
        </p>
        <p v-if="performance.validation">
          复测组检出 {{ performance.validation.tp }}/{{
            performance.validation.tp + performance.validation.fn
          }}， 未达影响标准仍告警 {{ performance.validation.fp }}/{{
            performance.validation.fp + performance.validation.tn
          }}。
        </p>
        <p v-if="performanceStabilityNotice" class="small text-amber">
          {{ performanceStabilityNotice }}
        </p>
        <p v-if="performance.reason" class="info-strip amber">{{ performance.reason }}</p>
        <p v-if="performance.best" class="small muted">
          通过留出复测。采用后应用于当前基准和模型的性能预警。
        </p>
        <div v-if="performance.best && !guest" class="calibration-actions">
          <button
            class="btn success"
            type="button"
            :disabled="busy || performanceAdopted"
            @click="applyPerformance"
          >
            {{ performanceAdopted ? '已采用' : '采用单字段 PSI 阈值' }}
          </button>
          <RouterLink v-if="performanceAdopted" to="/rules" class="link-button">
            查看监控规则
          </RouterLink>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.calibration-guide-row,
.calibration-actions {
  display: flex;
  align-items: center;
  gap: 8px 12px;
}
.calibration-guide-row {
  justify-content: space-between;
}
.calibration-guide-row button {
  flex-shrink: 0;
}
.calibration-guide-row button[aria-expanded='true'] svg {
  transform: rotate(180deg);
}
.calibration-guide-text {
  display: grid;
  gap: 4px;
}
.candidate-layout {
  display: grid;
  grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.4fr) minmax(0, 1fr);
  align-items: center;
  gap: 16px 24px;
}
.candidate-threshold strong {
  overflow-wrap: anywhere;
}
.trial-card {
  border-color: var(--amber-line);
  border-inline-start: 3px solid var(--amber);
  background: linear-gradient(105deg, var(--amber-soft), var(--surface) 60%);
}
.trial-body {
  padding: 14px 16px;
}
.trial-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr);
  align-items: center;
  gap: 16px 24px;
}
.trial-summary {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}
.trial-status {
  min-width: 0;
}
.trial-status h2 {
  color: var(--ink);
  font-size: 15px;
  font-weight: 650;
}
.trial-status-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 34px;
  height: 34px;
  border: 1px solid var(--amber-line);
  border-radius: 8px;
  background: var(--amber-soft);
  color: var(--amber);
}
.trial-failure {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 3px 9px;
  margin: 3px 0;
  color: var(--text);
  font-size: 12px;
}
.trial-failure strong {
  color: var(--amber);
  font-size: 28px;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.trial-limit {
  padding: 0 7px;
  border: 1px solid var(--amber-line);
  border-radius: 4px;
  white-space: nowrap;
}
.trial-message {
  margin: 5px 0 3px;
  color: var(--text);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.trial-reason-toggle[aria-expanded='true'] svg {
  transform: rotate(180deg);
}
.trial-option {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface);
}
.trial-option-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  flex-wrap: wrap;
}
.trial-value {
  min-width: 0;
  overflow-wrap: anywhere;
}
.trial-value strong {
  display: block;
  color: var(--ink);
  font-size: 21px;
  font-weight: 650;
  line-height: 1.25;
}
.trial-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 0 8px;
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
}
.trial-metrics li + li::before {
  content: '·';
  margin-right: 8px;
}
.trial-action {
  display: grid;
  justify-items: center;
  gap: 1px;
}
.btn.trial-button {
  --trial-button-fill: color-mix(in srgb, var(--primary) 78%, var(--raised));
  background: var(--trial-button-fill);
  border-color: var(--trial-button-fill);
  color: var(--field);
  padding: 8px 14px;
  font-size: 12px;
  font-weight: 650;
}
.btn.trial-button:hover:not(:disabled) {
  --trial-button-fill: color-mix(in srgb, var(--primary) 92%, var(--raised));
}
.trial-details {
  display: grid;
  gap: 4px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
.candidate-evidence :is(th, td),
.threshold-table :is(th, td) {
  padding: 8px 10px;
}
.candidate-evidence tbody th {
  background: transparent;
  color: var(--text);
  font-size: inherit;
}
.candidate-action {
  display: grid;
  justify-items: start;
  gap: 8px;
}
.calibration-actions {
  flex-wrap: wrap;
}
.threshold-table :is(th, td):last-child {
  position: sticky;
  right: 0;
  background: var(--surface);
  box-shadow: -1px 0 var(--line);
}
.threshold-table th:last-child {
  background: var(--raised);
}
.threshold-table .selected-row td:last-child {
  background: var(--primary-soft);
}
.threshold-table td:last-child .tag + .tag {
  margin-left: 4px;
}
.threshold-table-footer {
  padding: 10px 12px;
  border-top: 1px solid var(--line);
}
@media (max-width: 900px) {
  .candidate-layout {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr);
  }
  .candidate-action {
    grid-column: 1 / -1;
  }
}
@media (max-width: 580px) {
  .candidate-layout,
  .trial-layout {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
