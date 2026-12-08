<script setup lang="ts">
import { computed, ref } from 'vue'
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
const screening = computed(() => cal.value?.screening)
const performance = computed(() => cal.value?.psiPerformance)
const legacyNotice = '历史实验未经过留出复测。重新运行压力测试即可验证候选阈值。'
const matter = computed(() => (screening.value?.source === 'batches' ? '批次' : '场景'))
const selected = computed(() => screening.value && current.value?.candidate)
const verified = computed(() => selected.value && current.value?.validation && current.value.best)
const diagnostics = computed(() => {
  const criteria = screening.value
  const rows = current.value?.rows || []
  const first = rows[0]
  if (selected.value || !criteria?.tuningSamples || !first) return null
  const affected = first.tp + first.fn
  const other = first.fp + first.tn
  const missingAffected = Math.max(0, criteria.minScenariosPerClass - affected)
  const missingOther = Math.max(0, criteria.minScenariosPerClass - other)
  const both = rows.filter((row) => row.falseAlarm !== null && row.recall !== null)
  const lowAlert = both.filter((row) => row.falseAlarm! <= criteria.maxFalseAlarm)
  const highRecall = both.filter((row) => row.recall! >= criteria.minRecall)
  highRecall.sort((a, b) => a.falseAlarm! - b.falseAlarm! || b.recall! - a.recall!)
  const lowestAlert = highRecall[0]
  return {
    affected,
    other,
    missingAffected,
    missingOther,
    maxRecall: both.length ? Math.max(...both.map((row) => row.recall!)) : null,
    maxRecallAtLowAlert: lowAlert.length ? Math.max(...lowAlert.map((row) => row.recall!)) : null,
    lowestAlert,
    meetsBoth: lowestAlert !== undefined && lowestAlert.falseAlarm! <= criteria.maxFalseAlarm,
  }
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
const trialThreshold = computed(
  () =>
    trialPoint.value?.threshold ??
    (family.value === 'psi' ? defaultRules.warning : defaultRules[family.value]),
)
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
  if (value === undefined || psiConflict.value || busy.value || guest.value) return
  busy.value = true
  try {
    await saveRules(rulesWithThreshold(store.rules, value))
  } catch (e) {
    notify(String(e), true)
  } finally {
    busy.value = false
  }
}
async function applyPerformance() {
  const report = performance.value
  const { dataset_id, model_id } = props.experiment.request
  if (!report?.best || !model_id || busy.value || guest.value) return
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
  } catch (error) {
    notify(String(error), true)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <p class="small muted mb-20">
    数据监控起点：PSI ≥ {{ number(defaultRules.warning, 2) }} · BH p &lt; {{ defaultRules.pvalue }} ·
    缺失率 &gt; {{ percent(defaultRules.missing, 0) }}。F1 下降阈值按模型校准。
    <RouterLink to="/rules" class="link-button">查看监控规则</RouterLink>
  </p>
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
        选择同一基准、模型和标签下的独立批次，覆盖正常与 F1 下降情况。系统会按影响标准分组并拆分选阈组、复测组。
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
    <div class="info-strip mb-20">
      <Icon name="info" :size="15" />
      <span>
        F1 下降 ≥ <strong>{{ (experiment.request.rules.impact * 100).toFixed(1) }}pp</strong>
        视为受影响 · {{ source === 'batches' ? '本次基准和模型' : '本次数据、模型、样本量和场景' }}。
        <template v-if="screening">
          · 选阈 {{ screening.tuningSamples }}{{ matter }} / 复测 {{ screening.validationSamples }}{{ matter }}
          <template v-if="screening.source === 'batches'">
            · 达标 {{ screening.affectedBatches }} / 未达标 {{ screening.otherBatches }}
          </template>
          · 每类至少 {{ screening.minScenariosPerClass }} 个 · 检出率 ≥ {{ percent(screening.minRecall, 0) }}
          · 告警率 ≤ {{ percent(screening.maxFalseAlarm, 0) }}
        </template>
      </span>
    </div>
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
        <p v-if="performance.reason" class="info-strip amber">{{ performance.reason }}</p>
        <p v-if="performance.best" class="small muted">
          通过留出复测。采用后应用于当前基准和模型的性能预警。
        </p>
        <div v-if="performance.best && !guest">
          <button class="btn success" type="button" :disabled="busy" @click="applyPerformance">
            采用单字段 PSI 阈值
          </button>
        </div>
      </div>
    </section>
    <div class="grid two">
      <section v-if="current" class="panel">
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
      <section class="panel" :class="{ 'span-all': !current }">
        <header class="panel-head">
          <h2>
            {{
              selected
                ? source === 'batches'
                  ? '真实批次候选阈值'
                  : '模拟候选阈值'
                : '暂无可靠候选'
            }}
          </h2>
          <span class="small muted">
            {{ field === undefined ? currentFamilyLabel : `缺失率 · ${field}` }}
          </span>
        </header>
        <div class="panel-body">
          <template v-if="selected && current">
            <div class="recommendation">
              <span>
                {{
                  verified
                    ? '已通过留出复测'
                    : current.validation
                      ? '留出复测未通过'
                      : '留出复测未完成'
                }}
              </span>
              <strong>{{ thresholdPrefix }}{{ selected.threshold }}</strong>
            </div>
            <div class="table-scroll mt-16">
              <table>
                <thead>
                  <tr>
                    <th>样本组</th>
                    <th class="num">影响{{ matter }}检出</th>
                    <th class="num">未达影响标准{{ matter }}告警</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="{ name, score } in evidence" :key="name">
                    <td>{{ name }}</td>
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
          </template>
          <div v-if="!current || !screening || current.reason" class="info-strip amber mt-16">
            <Icon name="warning" />
            <span>
              {{
                current
                  ? screening
                    ? current.reason
                    : legacyNotice
                  : '当前实验没有适用于此检测器的场景。'
              }}
            </span>
          </div>
          <div v-if="!verified" class="recommendation mt-16">
            <span>{{ trialPoint ? '试跑参考 · 待独立验证' : '数据监控默认起点' }}</span>
            <strong>{{ trialPrefix }}{{ trialThreshold }}</strong>
            <p v-if="trialPoint">
              {{ screening?.tuningSamples ? '选阈组' : '本次实验' }}检出 {{ trialPoint.tp }}/{{
                trialPoint.tp + trialPoint.fn
              }}， 未达影响标准仍告警 {{ trialPoint.fp }}/{{ trialPoint.fp + trialPoint.tn }}。
            </p>
            <p v-else>可先用默认值监控数据变化。性能预警需要可验证的影响和未达影响样本。</p>
          </div>
          <div v-if="diagnostics && screening" class="mt-16 stack small">
            <p>
              选阈组有
              <strong>{{ diagnostics.affected }}</strong>
              个 F1 下降达标{{ matter }}，
              <strong>{{ diagnostics.other }}</strong>
              个未达标{{ matter }}。
            </p>
            <p v-if="diagnostics.missingAffected || diagnostics.missingOther">
              选阈组还需至少 {{ diagnostics.missingAffected }} 个达标、{{
                diagnostics.missingOther
              }}
              个未达标{{ matter }}。
            </p>
            <template v-else-if="!diagnostics.meetsBoth">
              <p v-if="diagnostics.lowestAlert">
                检出率达标的阈值中，最低告警率为
                <strong>{{ percent(diagnostics.lowestAlert.falseAlarm, 1) }}</strong>
                ，上限为 {{ percent(screening.maxFalseAlarm, 0) }}。该阈值的检出率为
                <strong>{{ percent(diagnostics.lowestAlert.recall, 1) }}</strong>
                。
              </p>
              <p v-else-if="diagnostics.maxRecall !== null">
                检出率最高为
                <strong>{{ percent(diagnostics.maxRecall, 1) }}</strong>
                ，要求至少 {{ percent(screening.minRecall, 0) }}。
              </p>
              <p v-if="diagnostics.maxRecallAtLowAlert !== null">
                告警率达标时，检出率最高为 {{ percent(diagnostics.maxRecallAtLowAlert, 1) }}。
              </p>
            </template>
          </div>
          <template v-if="verified">
            <div v-if="psiConflict" class="info-strip amber mt-16">
              <Icon name="warning" />
              <span>此候选值须低于当前 PSI 严重阈值 {{ store.rules.critical }} 才能采用。</span>
            </div>
            <RouterLink
              v-else-if="guest"
              :to="{ path: '/login', query: { next: '/rules' } }"
              class="btn full mt-20"
            >
              登录后保存阈值
            </RouterLink>
            <button v-else class="btn success full mt-20" :disabled="busy" @click="apply">
              <Icon name="check" />
              采用候选阈值
            </button>
            <p v-if="field !== undefined" class="small muted mt-16">
              保存到 {{ experiment.datasetName }} · {{ experiment.modelName }} 的
              {{ field }} 字段规则。
            </p>
          </template>
          <template v-else-if="!guest && canTrial">
            <button
              type="button"
              class="btn full mt-16"
              :disabled="store.running"
              @click="runTrial"
            >
              <Icon name="play" />
              用此阈值试跑
            </button>
            <p class="small muted mt-12">
              试跑会复用当前实验的数据和参数，新阈值仅用于这次试跑。
              <template v-if="trialCritical !== undefined">
                本次 PSI 严重阈值设为 {{ trialCritical }}，以高于预警阈值。
              </template>
            </p>
          </template>
        </div>
      </section>
      <section v-if="current" class="panel span-all">
        <header class="panel-head">
          <h2>{{ source === 'batches' ? '各阈值的真实批次检测结果' : '各阈值的模拟检测结果' }}</h2>
          <span class="small muted">
            {{ screening?.tuningSamples ? '选阈组' : '实验结果' }} · 正例为 F1 下降达到影响标准的{{
              matter
            }}
          </span>
        </header>
        <div class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>阈值</th>
                <th class="num">TP</th>
                <th class="num">FP</th>
                <th class="num">FN</th>
                <th class="num">TN</th>
                <th class="num">召回</th>
                <th class="num">精确率</th>
                <th class="num">未达影响标准{{ matter }}告警率</th>
                <th class="num">漏报率</th>
                <th>建议</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in current.rows"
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
      </section>
    </div>
    <div class="info-strip blue">
      <Icon name="info" />
      <span>
        KS / 卡方检验的敏感度随样本量变化。
        {{
          hasPvalueCorrection
            ? 'p 值校准使用每个场景中最小的 BH 校正后 p 值。'
            : '此历史实验的 p 值校准使用原始检验 p 值。'
        }}
        <template v-if="screening && source === 'stress'">
          无变化对照组和重复配置不计入筛选。缺失率校准使用含缺失扰动的场景，p
          值校准跳过单独的缺失扰动。
        </template>
      </span>
    </div>
  </div>
</template>
