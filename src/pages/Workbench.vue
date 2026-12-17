<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  store, detectionFields as fields, draftRequest, restoreDraft, openExperiment,
  dataset,
  datasetRole,
  referenceDatasets,
  actualDatasets,
  currentDataset,
  model,
  compatible,
  modelInputProblem,
  scenarioMeta,
  deduplicateScenarios,
  loadDemo,
  run,
  cancel,
  selectDataset,
  selectCurrentDataset,
  setMode,
  notify,
  guest,
  online,
} from '../store'
import { api, date, percent } from '../api'
import type { Dataset, ImportedPredictions, PredictionBatch, PredictionTable, Scenario } from '../types'
import Icon from '../components/Icon.vue'
import HelpTip from '../components/HelpTip.vue'
import Modal from '../components/Modal.vue'
import WorkflowLinks from '../components/WorkflowLinks.vue'
import Results from '../components/Results.vue'
import Calibration from '../components/Calibration.vue'
import ExperimentTemplates from '../components/ExperimentTemplates.vue'
import Report from '../components/Report.vue'
import { captureModalOrigin, type ModalOrigin } from '../modalOrigin'
const route = useRoute(),
  router = useRouter()
const tab = ref(String(route.query.tab || 'config'))
watch(
  () => route.query.tab,
  (value) => {
    tab.value = String(value || 'config')
  },
)
const tabs = [
  { id: 'config', label: '场景配置', icon: 'sliders' },
  { id: 'results', label: '结果分析', icon: 'chart' },
  { id: 'calibration', label: '阈值校准', icon: 'target' },
  { id: 'report', label: '报告与导出', icon: 'file' },
]
const activeTabIndex = computed(() => tabs.findIndex((item) => item.id === tab.value))
const completed = computed(() =>
  store.current?.status === 'completed' && store.current.result ? store.current : null,
)
const completedModel = computed(() => {
  const experiment = completed.value
  if (!experiment) return ''
  const name = experiment.request.model_id === 'bank-logistic-v1' ? '逻辑回归' : experiment.modelName
  return experiment.modelVersion ? `${name} v${experiment.modelVersion}` : name
})
const completedSummary = computed(() => {
  const experiment = completed.value
  if (!experiment?.result) return ''
  const { request, result } = experiment
  const lines = [`基准数据：${experiment.datasetName}（${result.rows.toLocaleString()} 行）`]
  if (experiment.currentDatasetName) {
    lines.push(
      `待检测数据：${experiment.currentDatasetName}（${result.currentRows?.toLocaleString() ?? '—'} 行）`,
    )
  }
  lines.push(
    `特征：${result.fields} 个`,
    `目标字段：${request.label || '未选择标签'}${request.label ? ' · 二分类' : ''}`,
    `模型：${completedModel.value}`,
  )
  if (!experiment.currentDatasetName) lines.push(`随机种子：${request.seed}`)
  return lines.join('\n')
})
const progressPercent = computed(() => Math.floor(store.progress))
const runMessage = computed(() => store.current?.message || '正在提交实验…')
const canCancel = computed(
  () => store.current?.status === 'queued' || store.current?.status === 'running',
)
const selectedCount = computed(() => store.scenarios.filter((s) => s.enabled).length)
const canAddMissingScenario = computed(
  () => !guest.value && fields.value.length > 0 && store.scenarios.length < 20,
)
function addPeer(source:Scenario){
  const other = candidates(source).find(f=>f.name!==source.field && !store.scenarios.some(s=>
    s.enabled && s.field===f.name && s.type===source.type && s.strength===source.strength))
  if(!other) return notify('该强度下没有更多可对比字段',true)
  const peer={...source, id:'peer-'+crypto.randomUUID(),field:other.name}
  changeField(peer)
  store.scenarios.splice(store.scenarios.indexOf(source)+1,0,peer)
}
function addMissingScenario() {
  if (!canAddMissingScenario.value) return
  const missing = new Map<string, number[]>()
  for (const scenario of store.scenarios) {
    if (scenario.type !== 'missing') continue
    const strengths = missing.get(scenario.field) ?? []
    strengths.push(scenario.strength)
    missing.set(scenario.field, strengths)
  }
  const count = (field: string) => missing.get(field)?.length ?? 0
  const field = fields.value.reduce((first, candidate) =>
    count(candidate.name) < count(first.name) ? candidate : first,
  )
  const strengths = missing.get(field.name) ?? []
  const limit = scenarioMeta.missing.max
  const preferred = Math.min(limit, Math.max(0, ...strengths) + 25)
  let strength = strengths.includes(preferred)
    ? [25, 50, 75, limit].find((value) => !strengths.includes(value)) ?? limit
    : preferred
  while (strengths.includes(strength)) strength -= 1
  store.scenarios.push({
    id: 'missing-' + crypto.randomUUID(),
    type: 'missing',
    field: field.name,
    strength,
    category: null,
    enabled: true,
  })
}
const scenarioCount = computed(() => {
  const unique = deduplicateScenarios(store.scenarios).filter((scenario) => scenario.enabled).length
  return 1 + unique * (store.sweep ? 3 : 1) + (store.combine ? 1 : 0)
})
const comparing = computed(() => store.mode === 'compare')
const imported = computed(() => comparing.value ? store.importedPredictions : null)
const maxSamples = computed(() => (guest.value ? 3000 : 50000))
const alignmentError = computed(() => {
  if (!currentDataset.value) return '请选择或导入本次采集的待检测数据。'
  if (currentDataset.value.id === dataset.value?.id)
    return '待检测数据不能与基准相同，请选择另一份采集数据。'
  if (datasetRole(currentDataset.value) !== 'current') return '请从实际数据集中选择待检测数据。'
  const missing = fields.value.filter(
    (f) =>
      f.name !== imported.value?.reference.data_id_column &&
      (f.name === store.currentLabel || f.name === imported.value?.current.data_id_column ||
        !currentDataset.value!.profile.fields.some((c) => c.name === f.name)),
  )
  if (missing.length) return '待检测数据缺少基准特征字段：' + missing.map((f) => f.name).join('、')
  return ''
})
type FieldCheck = {matched:number; extras:string[]; excluded:string[]}
const check = ref<FieldCheck>()
const checkError = ref('')
const checking = ref(false)
const checkRequest = computed(() => comparing.value && !guest.value && dataset.value && !alignmentError.value
  ? JSON.stringify({mode:'compare', name:'字段检查', dataset_id:dataset.value.id, label:dataset.value.label,
      current_dataset_id:store.currentDatasetId, current_label:store.currentLabel, model_id:store.activeModelId,
      predictions: imported.value, field_settings:dataset.value.field_settings}) : '')
watch(checkRequest, async (body, _, cleanup) => {
  check.value = undefined
  checkError.value = ''
  checking.value = !!body
  if (!body) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const result = await api<FieldCheck>('/comparison-check', {method:'POST',body,signal:controller.signal})
    if (!controller.signal.aborted) check.value = result
  } catch (e) {
    if (!controller.signal.aborted) checkError.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!controller.signal.aborted) checking.value=false
  }
},{immediate:true})
const comparisonProblem = computed(() => alignmentError.value || checkError.value || (checking.value ? '正在检查字段兼容性…' : ''))
const baselineInput = ref<HTMLInputElement>()
const currentInput = ref<HTMLInputElement>()
const uploading = ref(false)
const updatingLabel = ref(false)
const importError = ref('')
const configLabels = {
  baseline: '基准数据',
  observed: '待检测数据',
  model: '模型适配器',
  predictions: '预测 CSV',
  scenarios: '漂移场景',
}
type ConfigPanel = keyof typeof configLabels
const configPanel = ref<ConfigPanel | null>(null)
const modalOrigin = shallowRef<ModalOrigin>()
const modelPage = { path: '/models', query: { add: 'onnx' } }
const predictionTables = ref<PredictionTable[]>([])
const predictionLoading = ref(false)
const predictionUpload = ref('')
const predictionSides = computed(() => [
  { key: 'reference' as const, name: '基准', dataset: dataset.value, label: dataset.value?.label },
  { key: 'current' as const, name: '待检测', dataset: currentDataset.value, label: store.currentLabel },
])
function emptyBatch(): PredictionBatch {
  return { table_id: '', data_id_column: '', prediction_id_column: '', class_column: '', probability_column: null }
}
const predictionDraft = ref<ImportedPredictions>({
  reference: emptyBatch(), current: emptyBatch(), positive_class: '1', negative_class: '0',
})
const predictionReady = computed(() => {
  const draft = predictionDraft.value
  return !!draft.positive_class.trim() && !!draft.negative_class.trim() &&
    draft.positive_class !== draft.negative_class && predictionSides.value.every(({ key, dataset, label }) => {
      const batch = draft[key]
      const table = predictionTables.value.find((entry) => entry.id === batch.table_id)
      const columns = [batch.prediction_id_column, batch.class_column]
      if (batch.probability_column) columns.push(batch.probability_column)
      return !!dataset?.profile.fields.some((entry) => entry.name === batch.data_id_column && entry.name !== label) &&
        !!table && columns.every((name) => table.columns.includes(name)) && new Set(columns).size === columns.length
    })
})
async function openPredictions(event: MouseEvent) {
  const prior = imported.value ?? store.batchMapping
  predictionDraft.value = prior ? JSON.parse(JSON.stringify(prior)) : {
    reference: emptyBatch(), current: emptyBatch(), positive_class: '1', negative_class: '0',
  }
  if (!imported.value && store.batchMapping) predictionDraft.value.current.table_id = ''
  openConfig('predictions', event)
  predictionLoading.value = true
  try {
    predictionTables.value = await api<PredictionTable[]>('/predictions')
  } catch (e) {
    importError.value = e instanceof Error ? e.message : String(e)
  } finally {
    predictionLoading.value = false
  }
}
function choosePredictionTable(batch: PredictionBatch, id: string) {
  const columns = predictionTables.value.find(table => table.id === id)?.columns ?? []
  batch.table_id = id
  if (!columns.includes(batch.prediction_id_column)) batch.prediction_id_column = ''
  if (!columns.includes(batch.class_column)) batch.class_column = ''
  if (!columns.includes(batch.probability_column ?? '')) batch.probability_column = null
}
async function importPredictionTable(event: Event, side: 'reference' | 'current') {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  predictionUpload.value = side
  importError.value = ''
  try {
    const body = new FormData()
    body.append('file', file)
    const table = await api<PredictionTable>('/predictions', { method: 'POST', body })
    predictionTables.value.unshift(table)
    choosePredictionTable(predictionDraft.value[side], table.id)
  } catch (e) {
    importError.value = e instanceof Error ? e.message : String(e)
  } finally {
    predictionUpload.value = ''
    input.value = ''
  }
}
function applyPredictions() {
  if (!predictionReady.value) return
  store.batchMapping = null
  store.importedPredictions = predictionDraft.value
  store.activeModelId = null
  closeConfig()
}

const canUseDemoLabel = computed(
  () =>
    model.value?.id === 'bank-logistic-v1' &&
    !!dataset.value?.label &&
    model.value.features.includes(dataset.value.label) &&
    fields.value.some((field) => field.name === 'y'),
)
const runProblem = computed<{ message: string; panel: ConfigPanel } | null>(() => {
  if (!dataset.value || datasetRole(dataset.value) !== 'reference')
    return { message: '请选择基准数据。', panel: 'baseline' }
  if (!fields.value.length) return {message:'请在数据集设置中保留至少一个检测字段',panel:'baseline'}
  if (!compatible.value) return { message: modelInputProblem.value, panel: 'model' }
  if (comparing.value && currentDataset.value && store.batchMapping && !imported.value && !model.value)
    return { message: '请重新关联新批次预测文件，或选择仅检测数据。', panel: 'model' }
  if (imported.value && (imported.value.reference.data_id_column === dataset.value.label ||
    imported.value.current.data_id_column === store.currentLabel))
    return { message: '业务 ID 与真实标签须选择不同的列。', panel: 'model' }
  if (comparing.value && comparisonProblem.value)
    return { message: comparisonProblem.value, panel: 'observed' }
  if (!comparing.value) {
    if(store.scenarios.some(s=>s.enabled && !candidates(s).some(f=>f.name===s.field)))
      return {message:'场景字段与当前基准设置不匹配，请重新选择。',panel:'scenarios'}
    const invalid = store.scenarios.find(s => s.enabled && (!Number.isFinite(s.strength) ||
      s.strength < scenarioMeta[s.type].min || s.strength > scenarioMeta[s.type].max))
    if (invalid) return { message: scenarioMeta[invalid.type].name + '强度超出范围', panel:'scenarios' }
    if (!selectedCount.value) return { message: '请启用至少一个漂移场景。', panel: 'scenarios' }
    if (!Number.isInteger(store.samples) || store.samples < 30 || store.samples > maxSamples.value)
      return {
        message: `场景样本数须为 30 到 ${maxSamples.value.toLocaleString()} 之间的整数。`,
        panel: 'scenarios',
      }
    if (!Number.isInteger(store.seed) || store.seed < 0 || store.seed > 4294967295)
      return { message: '随机种子须为 0 到 4,294,967,295 之间的整数。', panel: 'scenarios' }
  }
  return null
})
const canRun = computed(
  () => !store.running && !uploading.value && !updatingLabel.value && !runProblem.value,
)
const runLabel = computed(() => (comparing.value ? '运行实际检测' : '运行压力测试'))
const modelSummary = computed(() => {
  if (imported.value) return '按业务 ID 对齐两批预测'
  if (!model.value) return '无需接入模型'
  if (!compatible.value) return '模型与基准配置冲突'
  const status = { ready: '可用', unvalidated: '待校验', error: '校验失败' }[model.value.status]
  return (
    { builtin: '内置模型', adapter: '本地适配器', joblib: '模型文件', onnx: 'ONNX 模型' }[model.value.kind] +
    ' · ' +
    status
  )
})
const nodes = computed(() => {
  const baseline = {
    id: 'baseline' as const,
    icon: 'database',
    value: dataset.value?.name ?? '选择或导入 CSV',
    detail: dataset.value
      ? dataset.value.profile.rows.toLocaleString() +
        ' 行 · ' + fields.value.length + ' 个特征 · ' +
        (dataset.value.label ? dataset.value.label + ' · 二分类' : '无真实标签')
      : '',
  }
  const observed = {
    id: 'observed' as const,
    icon: 'csv',
    value: currentDataset.value?.name ?? '选择或导入 CSV',
    detail: currentDataset.value
      ? currentDataset.value.profile.rows.toLocaleString() +
        ' 行 · ' +
        (store.currentLabel ? '标签 ' + store.currentLabel : '无真实标签')
      : '',
  }
  const adapter = {
    id: 'model' as const,
    icon: 'cable',
    value: imported.value ? '导入预测 CSV' : model.value?.name ?? '仅分析数据漂移',
    detail: modelSummary.value,
  }
  const scenarios = {
    id: 'scenarios' as const,
    icon: 'sliders',
    value: selectedCount.value + ' / ' + store.scenarios.length + ' 项已启用',
    detail: [store.sweep ? '三档强度' : '单档强度', store.combine ? '含组合场景' : '']
      .filter(Boolean)
      .join(' · '),
  }
  return comparing.value ? [baseline, observed, adapter] : [baseline, adapter, scenarios]
})
function openConfig(panel: ConfigPanel, event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event, configPanel.value ? modalOrigin.value : undefined)
  importError.value = ''
  configPanel.value = panel
}
function closeConfig() {
  if (predictionUpload.value) return
  configPanel.value = null
}
function openModelPage(event: MouseEvent) {
  if (event.metaKey || event.altKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
  event.preventDefault()
  const origin = captureModalOrigin(event)
  closeConfig()
  void router.push({ ...modelPage, state: { modelDialogBounds: origin?.bounds ?? null } })
}
function changeMode(mode: 'stress' | 'compare') {
  if (mode === 'compare' && guest.value) {
    void router.push({ path: '/login', query: { next: '/' } })
    return
  }
  if (store.mode !== mode) setMode(mode)
  activate('config')
}
function chooseCsv(input?: HTMLInputElement) {
  if (guest.value) void router.push({ path: '/login', query: { next: '/datasets' } })
  else input?.click()
}
async function importDataset(event: Event, role: 'reference' | 'current') {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  await uploadDataset(file, role)
}
async function uploadDataset(file:File|undefined, role:'reference'|'current'){
  if (!file || uploading.value || updatingLabel.value || store.running || guest.value) return
  uploading.value = true
  importError.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    const item = await api<Dataset>(`/datasets?role=${role}`, { method: 'POST', body: form })
    store.datasets.unshift(item)
    if (role === 'reference') selectDataset(item.id)
    else selectCurrentDataset(item.id)
    notify(role === 'reference' ? '已导入并选择基准数据' : '已导入待检测数据，基准保持不变')
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e)
    if (configPanel.value) importError.value = message
    else notify(message, true)
  } finally {
    uploading.value = false
  }
}
function candidates(s: Scenario) {
  return fields.value.filter((f) =>
    s.type === 'categorical'
      ? f.type === 'categorical' && f.unique > 1 && f.unique <= 50
      : s.type === 'missing'
        ? true
        : f.type === 'numeric',
  )
}
function categories(s: Scenario) {
  return fields.value.find((f) => f.name === s.field)?.categories || []
}
const previewNumber = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 4 })
function scenarioPreview(s: Scenario) {
  const field = fields.value.find((item) => item.name === s.field)
  if (!field) return ''
  const ratio = s.strength / 100
  const samples = Number(store.samples)
  const rows = Number.isInteger(samples) && samples > 0 ? samples : null
  const format = (value: number) => previewNumber.format(value)
  switch (s.type) {
    case 'mean_shift': {
      const mean = field.mean
      if (mean == null) return ''
      const shifted = mean + (Math.abs(mean) || field.std || 1) * ratio
      return `均值约 ${format(mean)} → ${format(shifted)}`
    }
    case 'variance':
      return field.std == null
        ? ''
        : `标准差约 ${format(field.std)} → ${format(field.std * Math.sqrt(1 + ratio))}`
    case 'missing': {
      const share = percent(Math.max(field.missing, ratio))
      const change = `缺失率约 ${percent(field.missing)} → ${share}`
      if (rows === null) return change
      const added = Math.max(0, Math.round(rows * ratio) - Math.round(rows * field.missing))
      return `${change}，约新增 ${added.toLocaleString()} 行缺失`
    }
    case 'categorical': {
      const category = field.categories?.find((item) => item.name === s.category)
      return category
        ? `${category.name} 约 ${percent(category.share)} → ${percent(ratio)}，整行重采样，保持字段配对`
        : ''
    }
    case 'outlier': {
      const spread = field.std === 0 ? '5–10 个单位' : '5–10 个标准差'
      return rows === null
        ? ''
        : `约 ${Math.round(rows * ratio).toLocaleString()} 行注入偏离均值 ${spread}的值`
    }
  }
}
const scenarioPreviews = computed(() =>
  Object.fromEntries(store.scenarios.map((s) => [s.id, s.enabled ? scenarioPreview(s) : ''])),
)
function changeField(s: Scenario) {
  if (s.type === 'categorical') s.category = categories(s)[0]?.name || null
}
async function setLabel(label: string | null) {
  if (!dataset.value || updatingLabel.value) return
  updatingLabel.value = true
  try {
    const updated = await api<Dataset>(`/datasets/${dataset.value.id}`, {
      method: 'PATCH',
      body: JSON.stringify({
        name: dataset.value.name,
        label,
      }),
    })
    store.datasets = store.datasets.map((d) => (d.id === updated.id ? updated : d))
    store.scenarios.forEach((s) => {
      if (s.field === updated.label) {
        s.enabled = false
        s.field = candidates(s)[0]?.name || ''
      }
    })
  } catch (e) {
    notify(String(e), true)
  } finally {
    updatingLabel.value = false
  }
}
const templates = ref(false)
const busy = computed(() => store.running || uploading.value || updatingLabel.value)
const viewCompare = computed(() => tab.value === 'config' ? comparing.value : store.current?.request.mode === 'compare')
const savedExperiments = computed(() => store.experiments.filter(e => e.status === 'completed'))
const recent = computed(() => savedExperiments.value.slice(0, 3))
const switching = ref(false)
async function switchExperiment(event: Event) {
  const select = event.target as HTMLSelectElement
  const id = select.value
  select.value = completed.value?.id ?? ''
  if (!id || switching.value || id === completed.value?.id) return
  switching.value = true
  try {
    await openExperiment(id)
  } catch (error) {
    notify(String(error), true)
  } finally {
    switching.value = false
  }
}

async function inspect(id: string) {
  try {
    await openExperiment(id)
    if (store.current?.id === id) activate('results')
  } catch(e) { notify(String(e), true) }
}
function copyExperiment() {
  if (completed.value && restoreDraft(completed.value.request)) activate('config')
}
function nextBatch(event: MouseEvent) {
  const p = completed.value?.request
  if (!p || !restoreDraft(p, true)) return
  activate('config')
  openConfig('observed', event)
}
function activate(id: string) {
  tab.value = id
  router.replace({ query: id === 'config' ? {} : { tab: id } })
}
</script>
<template>
  <div class="page-header workbench-header">
    <div>
      <h1>{{ viewCompare ? '实际数据漂移检测' : '漂移压力测试' }}</h1>
      <p v-if="tab === 'config'">{{ comparing ? '固定基准，选择新批次即可检测。模型与真实标签可选。' : '调整数据分布，观察模型表现与告警变化。' }}</p>
      <p v-else-if="completed" class="experiment-summary" :title="completedSummary">
        基准 {{ completed.datasetName }}<template v-if="completed.currentDatasetName"> → 待检测 {{ completed.currentDatasetName }}</template>
      </p>
      <p v-else>{{ store.running ? '实验正在运行' : '完成实验后可查看结果。' }}</p>
    </div>
    <div class="header-actions" role="group" aria-label="实验操作">
      <button v-if="!guest && (tab === 'config' || completed)" class="header-tool" :disabled="busy" @click="templates=true">
        <Icon name="template" />实验模板
      </button>
      <button v-if="tab === 'config'" class="header-tool" :disabled="busy" @click="loadDemo">
        <Icon name="reset" />加载示例
      </button>
      <template v-if="tab !== 'config' && completed">
        <button class="header-tool" title="前往报告与导出" @click="activate('report')">
          <Icon name="file" />查看导出
        </button>
        <button v-if="viewCompare" class="header-primary" :disabled="busy" @click="nextBatch($event)">
          检测下一批数据<Icon name="arrow" class="action-arrow" />
        </button>
        <button v-else class="header-primary" :disabled="busy" @click="copyExperiment">
          <Icon name="copy" />复制配置
        </button>
      </template>
    </div>
  </div>
  <div class="experiment-controls">
  <section v-if="tab === 'config'" class="mode-selector" aria-label="检测模式">
    <div>
      <div
        class="segmented-control"
        :style="{ '--selected-segment': comparing ? 1 : 0 }"
        role="group"
        aria-label="选择检测模式"
      >
        <button
          type="button"
          :aria-pressed="!comparing"
          :disabled="store.running || uploading || updatingLabel"
          @click="changeMode('stress')"
        >
          模拟压力测试
        </button>
        <button
          type="button"
          :aria-pressed="comparing"
          :disabled="store.running || uploading || updatingLabel"
          @click="changeMode('compare')"
        >
          实际数据对比
        </button>
      </div>
    </div>
  </section>
  <div v-else class="experiment-picker form-field">
    <select
      aria-label="切换实验"
      :title="completedSummary"
      :value="completed?.id ?? ''"
      :disabled="busy || switching || !savedExperiments.length"
      @change="switchExperiment"
    >
      <button type="button"><component :is="'selectedcontent'" /></button>
      <option v-if="!completed" disabled value="">
        {{ savedExperiments.length ? '选择已完成的实验' : '暂无已完成的实验' }}
      </option>
      <option v-for="item in savedExperiments" :key="item.id" :value="item.id">
        <span>{{ item.name }} <small>{{ date(item.createdAt) }} · {{ item.id.slice(-5) }}</small></span>
      </option>
    </select>
    <HelpTip v-if="completed" label="实验详情" :text="completedSummary" />
  </div>
  <nav class="work-tabs" aria-label="实验流程">
    <div
      class="segmented-control"
      :style="{ '--segment-count': tabs.length, '--selected-segment': activeTabIndex }"
    >
      <button
        v-for="t in tabs"
        :key="t.id"
        type="button"
        class="work-tab"
        :aria-pressed="tab === t.id"
        @click="activate(t.id)"
      >
        <Icon :name="t.icon" :size="14" aria-hidden="true" />
        {{ viewCompare && t.id === 'config' ? '检测配置' : t.label }}
      </button>
    </div>
  </nav>
  </div>
  <div v-if="tab === 'config' && store.draftRules" class="info-strip amber mb-16 wrap">
    <span>沿用保存的规则 · PSI {{ store.draftRules.warning }} / {{ store.draftRules.critical }} · F1 下降 {{ (store.draftRules.impact*100).toFixed(2) }} 个百分点</span>
    <button class="link-button" :disabled="busy" @click="store.draftRules=null">使用工作区规则</button>
  </div>

  <div v-if="store.running && tab !== 'config'" class="experiment-banner">
    <Icon
      :name="completed ? 'success' : 'loader'"
      class="text-primary"
      :class="{ spin: !completed }"
      :size="20"
    />
    <div class="progress-content">
      <div class="flex between">
        <strong>{{ store.current?.name || '准备运行实验' }}</strong>
        <span class="small text-primary" aria-hidden="true">{{ progressPercent }}%</span>
      </div>
      <div
        class="progress-track"
        role="progressbar"
        aria-label="实验进度"
        :aria-valuenow="progressPercent"
      >
        <span :style="{ width: store.progress + '%' }"></span>
      </div>
      <p class="progress-message" aria-live="polite">{{ runMessage }}</p>
    </div>
    <button class="btn sm" :disabled="!canCancel" @click="cancel">
      <Icon name="pause" :size="12" />
      取消
    </button>
  </div>
  <div v-if="store.current?.status === 'failed'" class="error-box mb-20">
    <strong>实验未能完成</strong>
    <p>{{ store.current.error }}</p>
    <button class="link-button mt-8" :disabled="busy" @click="run(store.current.request)">
      按失败实验原配置重试
      <Icon name="refresh" :size="12" />
    </button>
  </div>
  <section
    v-if="tab === 'config'"
    class="config-workflow"
    :aria-label="comparing ? '实际数据对比工作流' : '模拟压力测试工作流'"
  >
    <div class="workflow-diagram">
      <div class="workflow-inputs">
        <button
          v-for="node in nodes"
          :key="node.id"
          type="button"
          class="workflow-node"
          :aria-label="'配置' + configLabels[node.id]"
          aria-haspopup="dialog"
          :disabled="store.running || uploading || updatingLabel"
          @click="openConfig(node.id, $event)"
        >
          <span class="workflow-icon"><Icon :name="node.icon" :size="20" /></span>
          <span class="workflow-node-copy">
            <span class="workflow-node-label">{{ configLabels[node.id] }}</span>
            <strong class="workflow-node-value" :title="node.value">{{ node.value }}</strong>
            <span v-if="node.detail" class="workflow-node-detail" :title="node.detail">
              {{ node.detail }}
            </span>
          </span>
          <Icon name="right" :size="15" class="workflow-node-arrow" />
        </button>
      </div>

      <WorkflowLinks :active="canRun || store.running" />

      <section class="workflow-run" aria-labelledby="workflow-run-title">
        <div class="workflow-run-heading">
          <span class="workflow-icon"><Icon name="play" :size="19" /></span>
          <h2 id="workflow-run-title">运行预览</h2>
        </div>
        <template v-if="store.running">
          <div class="stack workflow-progress">
            <div class="flex between">
              <strong>{{ completed ? '实验已完成' : '正在运行' }}</strong>
              <span class="mono" aria-hidden="true">{{ progressPercent }}%</span>
            </div>
            <div
              class="progress-track"
              role="progressbar"
              aria-label="实验进度"
              :aria-valuenow="progressPercent"
            >
              <span :style="{ width: store.progress + '%' }"></span>
            </div>
            <p class="small muted" aria-live="polite">{{ runMessage }}</p>
          </div>
          <button class="btn full" :disabled="!canCancel" @click="cancel">取消运行</button>
        </template>
        <template v-else>
          <dl class="workflow-run-stats">
            <template v-if="comparing">
              <div>
                <dt>基准样本</dt>
                <dd>{{ dataset?.profile.rows.toLocaleString() ?? '—' }}</dd>
              </div>
              <div>
                <dt>待检测样本</dt>
                <dd>{{ currentDataset?.profile.rows.toLocaleString() ?? '—' }}</dd>
              </div>
            </template>
            <template v-else>
              <div>
                <dt>预计场景（含对照）</dt>
                <dd>{{ dataset ? scenarioCount : '—' }}</dd>
              </div>
              <div>
                <dt>每个场景的样本</dt>
                <dd>{{ dataset ? store.samples?.toLocaleString() || '—' : '—' }}</dd>
              </div>
            </template>
          </dl>
          <p
            v-if="runProblem"
            class="workflow-run-issue"
            :role="runProblem.panel === 'model' && !configPanel ? 'alert' : undefined"
          >
            {{ runProblem.message }}
          </p>
          <p v-else class="workflow-run-ready" aria-live="polite">
            <Icon name="success" :size="14" />
            {{ uploading ? '正在导入数据' : updatingLabel ? '正在更新真实标签' : '配置就绪' }}
          </p>
          <button
            v-if="runProblem && canUseDemoLabel"
            class="link-button workflow-run-fix"
            :disabled="updatingLabel"
            @click="setLabel('y')"
          >
            改用示例标签 y
          </button>
          <button
            v-else-if="runProblem"
            class="link-button workflow-run-fix"
            :disabled="uploading || updatingLabel"
            @click="openConfig(runProblem.panel, $event)"
          >
            打开{{ configLabels[runProblem.panel] }}设置
            <Icon name="arrow" :size="12" />
          </button>
          <button class="btn success full workflow-run-button" :disabled="!canRun" @click="run()">
            <Icon name="play" :size="14" />
            {{ runLabel }}
          </button>
          <button
            v-if="completed"
            class="link-button workflow-result-link"
            @click="activate('results')"
          >
            查看已保存结果
            <Icon name="arrow" :size="12" />
          </button>
        </template>
      </section>
    </div>
  </section>
  <section v-if="tab === 'config' && recent.length" class="panel recent">
    <header class="panel-head"><h2>最近实验</h2><RouterLink to="/history" class="link-button">查看全部 →</RouterLink></header>
    <button v-for="e in recent" :key="e.id" class="recent-item" :disabled="busy" @click="inspect(e.id)">
      <span>{{ e.name }}</span><span class="muted">{{ e.request.mode==='compare' ? '实际检测' : '模拟压力' }}</span>
      <span>{{ e.request.mode==='compare' ? (e.summary?.driftFields ?? '—')+' 个异常字段' : (e.summary?.impacted ?? '—')+' 个告警场景' }}</span>
    </button>
  </section>
  <ExperimentTemplates v-if="templates" :request="tab==='config' ? (canRun && dataset ? draftRequest(dataset.id) : null) : completed?.request ?? null" @close="templates=false" @loaded="templates=false; activate('config')" />
  <template v-if="tab !== 'config' && completed">
    <Results :key="completed.id" v-if="tab === 'results'" :experiment="completed" @calibrate="activate('calibration')" />
    <Calibration v-else-if="tab === 'calibration'" :key="completed.id" :experiment="completed" />
    <Report v-else :key="completed.id" :experiment="completed" />
  </template>
  <section v-else-if="tab !== 'config'" class="panel">
    <div class="empty-state">
      <div class="empty-symbol">
        <Icon
          :name="store.running ? 'loader' : 'flask'"
          :size="24"
          :class="{ spin: store.running }"
        />
      </div>
      <h3>{{ store.running ? '实验正在运行' : '还没有可分析的实验' }}</h3>
      <p>完成一次压力测试后，结果分析、阈值校准和配置导出将在这里呈现。</p>
      <button class="btn primary" @click="activate('config')">
        返回场景配置
        <Icon name="arrow" :size="13" />
      </button>
    </div>
  </section>
  <Modal
    v-if="configPanel"
    :key="configPanel"
    :title="'配置' + configLabels[configPanel]"
    :wide="configPanel === 'predictions'"
    :origin="modalOrigin"
    @close="closeConfig"
  >
    <template v-if="configPanel === 'baseline'">
      <div class="flex between">
        <div class="field-label field-label-with-help">
          基准数据说明
          <HelpTip
            label="基准数据"
            text="用作比较参照的数据。模拟测试在副本上生成变化；实际检测将新数据与它对比。"
          />
        </div>
        <RouterLink to="/datasets" class="link-button">
          管理数据集
          <Icon name="right" :size="12" />
        </RouterLink>
      </div>
      <p v-if="comparing" class="small muted mt-12 mb-12">正常时期的数据，作为固定参照。</p>
      <div v-if="dataset" class="data-file mt-12">
        <div class="file-tile"><Icon name="csv" :size="20" /></div>
        <div style="min-width: 0">
          <strong>{{ dataset?.name }}</strong>
          <small>{{ dataset?.source }} · {{ dataset?.profile.rows.toLocaleString() }} 行</small>
        </div>
        <Icon name="success" :size="14" class="file-arrow" />
      </div>
      <div class="form-field mt-12">
        <label for="dataset-select">基准数据集</label>
        <select
          id="dataset-select"
          :disabled="uploading || updatingLabel"
          :value="dataset && datasetRole(dataset) === 'reference' ? store.activeDatasetId : ''"
          @change="selectDataset(($event.target as HTMLSelectElement).value)"
        >
          <option value="" disabled>请选择基准数据</option>
          <option v-for="d in referenceDatasets" :key="d.id" :value="d.id">{{ d.name }}</option>
        </select>
      </div>
      <button
        class="btn sm mt-12"
        :disabled="uploading || updatingLabel || store.running"
        @dragover.prevent
        @drop.prevent="uploadDataset($event.dataTransfer?.files[0], 'reference')"
        @click="chooseCsv(baselineInput)"
      >
        <Icon name="upload" :size="13" />
        {{ guest ? '登录后导入基准 CSV' : '导入基准 CSV' }}
      </button>
      <span v-if="!guest" class="small muted">　或拖放 CSV 到导入按钮</span>
      <input
        ref="baselineInput"
        type="file"
        accept=".csv"
        hidden
        aria-label="导入基准 CSV"
        @change="importDataset($event, 'reference')"
      />
      <div v-if="dataset" class="form-field mt-12">
        <div class="field-label field-label-with-help">
          <label for="label-select">真实标签列</label>
          <HelpTip label="真实标签列" text="选择模型要预测的实际结果列，用于计算模型表现。" />
        </div>
        <select
          id="label-select"
          :disabled="updatingLabel || (online && dataset.id === 'bank-reference')"
          :value="dataset?.label || ''"
          @change="setLabel(($event.target as HTMLSelectElement).value || null)"
        >
          <option value="">不使用标签 · 不计算真实性能</option>
          <option v-for="f in dataset?.profile.fields" :key="f.name" :value="f.name">
            {{ f.name
            }}{{ dataset?.profile.labelCandidates.includes(f.name) ? ' · 二分类候选' : '' }}
          </option>
        </select>
        <small v-if="!dataset.label && dataset.profile.labelCandidates.length">二分类候选仅供参考。未指定标签时，这些字段仍参与漂移检测。</small>
        <small v-if="model?.id === 'bank-logistic-v1'">
          示例模型的真实标签为 y；job 等字段用于模型输入。
        </small>
      </div>
    </template>
    <template v-else-if="configPanel === 'observed'">
      <p class="small muted">从实际数据集中选一批，与基准数据对比。</p>
      <div class="form-field mt-12">
        <label for="current-dataset-select">待检测数据集</label>
        <select
          id="current-dataset-select"
          :disabled="uploading"
          :value="
            currentDataset && datasetRole(currentDataset) === 'current'
              ? store.currentDatasetId
              : ''
          "
          @change="selectCurrentDataset(($event.target as HTMLSelectElement).value)"
        >
          <option value="">请选择待检测数据</option>
          <option v-for="d in actualDatasets" :key="d.id" :value="d.id">
            {{ d.name }} · {{ d.profile.rows.toLocaleString() }} 行
          </option>
        </select>
      </div>
      <button
        class="btn sm mt-12"
        :disabled="uploading || store.running"
        @dragover.prevent
        @drop.prevent="uploadDataset($event.dataTransfer?.files[0], 'current')"
        @click="chooseCsv(currentInput)"
      >
        <Icon name="upload" :size="13" />
        {{ uploading ? '正在导入…' : '导入待检测 CSV' }}
      </button>
      <span v-if="!guest" class="small muted">　或拖放 CSV 到导入按钮</span>
      <input
        ref="currentInput"
        type="file"
        accept=".csv"
        hidden
        aria-label="导入待检测 CSV"
        @change="importDataset($event, 'current')"
      />
      <div v-if="currentDataset" class="form-field mt-12">
        <label for="current-label-select">待检测数据的真实标签列</label>
        <select id="current-label-select" v-model="store.currentLabel">
          <option :value="null">无 · 尚未获得真实结果</option>
          <option v-for="f in currentDataset.profile.fields" :key="f.name" :value="f.name">
            {{ f.name }}
          </option>
        </select>
        <button v-if="store.batchLabel && !store.currentLabel && currentDataset.profile.fields.some(f => f.name === store.batchLabel)" class="link-button" @click="store.currentLabel=store.batchLabel">确认沿用上批标签 {{ store.batchLabel }}</button>
        <small>只有已获得的实际结果才能作为标签。没有标签仍可检测数据漂移。</small>
      </div>
      <div v-if="comparisonProblem" class="info-strip amber mt-12">
        {{ comparisonProblem }}
      </div>
      <div v-else class="info-strip mt-12">
        {{ dataset?.profile.rows.toLocaleString() }} 行基准 →
        {{ currentDataset?.profile.rows.toLocaleString() }}
        行待检测数据
        <span v-if="check"> · {{check.matched}} 个检测字段匹配
          <template v-if="check.excluded.length"> · 已排除 {{check.excluded.join('、')}}</template>
          <template v-if="check.extras.length"> · 额外字段 {{check.extras.join('、')}}</template>
        </span>
      </div>
      <div class="form-field mt-12">
        <label for="comparison-name">检测名称</label>
        <input
          id="comparison-name"
          v-model="store.experimentName"
          maxlength="100"
          placeholder="留空时按运行时间自动命名"
        />
      </div>
    </template>
    <template v-else-if="configPanel === 'model'">
      <button v-if="store.batchMapping" class="link-button" @click="store.batchMapping=null; store.activeModelId=null; store.importedPredictions=null; closeConfig()">本批仅检测数据</button>
      <div class="form-field">
        <label class="screen-reader" for="model-select">选择模型</label>
        <select id="model-select" v-model="store.activeModelId" @change="store.importedPredictions = null">
          <option :value="null">仅分析数据漂移</option>
          <option v-for="m in store.models" :key="m.id" :value="m.id">
            {{ m.name }} · v{{ m.version }}
          </option>
        </select>
      </div>
      <div v-if="model" class="mt-12">
        <div class="kv">
          <span>预测接口</span>
          <strong class="mono">{{ model.kind === 'onnx' ? 'ONNX' : 'predict' }}{{ model.hasProba ? ' · 正类概率' : '' }}</strong>
        </div>
        <div class="kv">
          <span>运行环境</span>
          <strong>{{ model.kind === 'onnx' ? '服务端 CPU' : model.kind === 'builtin' ? '平台内置' : '本机 Python' }}</strong>
        </div>
        <div class="kv">
          <span>状态</span>
          <span class="tag" :class="model.status">
            {{ { ready: '可用', unvalidated: '待校验', error: '校验失败' }[model.status] }}
          </span>
        </div>
      </div>
      <p v-if="modelInputProblem" class="error-box">{{ modelInputProblem }}</p>
      <div v-if="comparing && !guest" class="mt-12">
        <button class="btn" :disabled="!dataset || !currentDataset" @click="openPredictions">
          <Icon name="csv" :size="14" />
          {{ imported ? '修改预测 CSV 配置' : '导入预测 CSV' }}
        </button>
        <button v-if="imported" class="btn subtle" @click="store.importedPredictions = null">移除预测配置</button>
        <p class="small muted mt-12">已有预测时，上传基准和待检测两批预测，按业务 ID 对齐。请先选好两份数据。</p>
      </div>
    </template>
    <template v-else-if="configPanel === 'predictions'">
      <p class="small muted">每行对应一条业务数据。两份预测必须分别覆盖各自数据中的全部 ID，正类概率选填。</p>
      <div class="grid two mt-12">
        <label class="form-field">
          <span>正类值</span>
          <input v-model="predictionDraft.positive_class" maxlength="512" />
        </label>
        <label class="form-field">
          <span>负类值</span>
          <input v-model="predictionDraft.negative_class" maxlength="512" />
        </label>
      </div>
      <div v-for="side in predictionSides" :key="side.key" class="mt-20">
        <strong>{{ side.name }} · {{ side.dataset?.name }}</strong>
        <div class="grid two mt-12">
          <label class="form-field">
            <span>{{ side.name }}数据的业务 ID 列</span>
            <select v-model="predictionDraft[side.key].data_id_column">
              <option value="">请选择</option>
              <option v-for="field in side.dataset?.profile.fields.filter((field) => field.name !== side.label)" :key="field.name">{{ field.name }}</option>
            </select>
          </label>
          <label class="form-field">
            <span>上传{{ side.name }}预测 CSV</span>
            <input type="file" accept=".csv" :disabled="predictionLoading || !!predictionUpload" @change="importPredictionTable($event, side.key)" />
          </label>
        </div>
        <label class="form-field mt-12">
          <span>{{ side.name }}预测文件</span>
          <select :value="predictionDraft[side.key].table_id" :disabled="predictionLoading || !!predictionUpload"
            @change="choosePredictionTable(predictionDraft[side.key], ($event.target as HTMLSelectElement).value)">
            <option value="">请选择已上传文件</option>
            <option v-for="table in predictionTables" :key="table.id" :value="table.id">{{ table.name }}（{{ table.rows }} 行）</option>
          </select>
        </label>
        <div v-if="predictionDraft[side.key].table_id" class="grid three mt-12">
          <label class="form-field">
            <span>{{ side.name }}预测的业务 ID 列</span>
            <select v-model="predictionDraft[side.key].prediction_id_column">
              <option value="">请选择</option>
              <option v-for="column in predictionTables.find((table) => table.id === predictionDraft[side.key].table_id)?.columns" :key="column">{{ column }}</option>
            </select>
          </label>
          <label class="form-field">
            <span>{{ side.name }}预测类别列</span>
            <select v-model="predictionDraft[side.key].class_column">
              <option value="">请选择</option>
              <option v-for="column in predictionTables.find((table) => table.id === predictionDraft[side.key].table_id)?.columns" :key="column">{{ column }}</option>
            </select>
          </label>
          <label class="form-field">
            <span>{{ side.name }}正类概率列</span>
            <select v-model="predictionDraft[side.key].probability_column">
              <option :value="null">无概率</option>
              <option v-for="column in predictionTables.find((table) => table.id === predictionDraft[side.key].table_id)?.columns" :key="column">{{ column }}</option>
            </select>
          </label>
        </div>
      </div>
      <p v-if="predictionUpload" role="status" class="small muted mt-12">正在导入预测 CSV…</p>
    </template>
    <template v-else>
      <div
        v-for="s in store.scenarios"
        :key="s.id"
        class="scenario-row"
        :class="{ 'disabled-scenario': !s.enabled }"
      >
        <div class="scenario-heading">
          <Icon :name="scenarioMeta[s.type].icon" :size="14" class="scenario-icon" />
          <strong>{{ scenarioMeta[s.type].name }}</strong>
          <button
            class="switch"
            :class="{ on: s.enabled }"
            role="switch"
            :aria-checked="s.enabled"
            :aria-label="scenarioMeta[s.type].name"
            :disabled="!candidates(s).length"
            @click="s.enabled = !s.enabled"
          >
            <span></span>
          </button>
          <button v-if="!guest && s.enabled && candidates(s).length>1" class="link-button"
            :disabled="store.scenarios.length>=20" :aria-label="scenarioMeta[s.type].name+'添加同强度字段'" @click="addPeer(s)">+ 同强度字段</button>
          <button
            v-if="s.id.startsWith('peer-') || (s.id.startsWith('missing-') && s.type === 'missing')"
            type="button"
            class="btn sm subtle"
            :aria-label="s.id.startsWith('peer-')?'移除同强度字段':'移除缺失场景'"
            @click="store.scenarios = store.scenarios.filter((scenario) => scenario.id !== s.id)"
          >
            <Icon name="x" :size="13" />
          </button>
        </div>
        <div class="scenario-detail">
          <div class="scenario-control-grid">
            <select
              v-model="s.field"
              class="scenario-select"
              :disabled="!s.enabled"
              :aria-label="scenarioMeta[s.type].name + '字段'"
              @change="changeField(s)"
            >
              <option v-for="f in candidates(s)" :key="f.name" :value="f.name">
                {{ f.name }}
              </option>
            </select>
            <label class="strength-input">
              <input type="number" step="any" :min="scenarioMeta[s.type].min" :max="scenarioMeta[s.type].max"
                :aria-label="scenarioMeta[s.type].name+'强度百分比'" v-model.number="s.strength" :disabled="!s.enabled"/> %
            </label>
          </div>
          <select
            v-if="s.type === 'categorical'"
            v-model="s.category"
            class="scenario-select mt-8"
            :disabled="!s.enabled"
            aria-label="目标类别"
          >
            <option v-for="c in categories(s)" :key="c.name" :value="c.name">
              {{ c.name }} · 基准 {{ percent(c.share, 0) }}
            </option>
          </select>
          <p
            v-if="s.type === 'categorical' && fields.some((field) => field.type === 'categorical' && field.unique > 50)"
            class="small muted mt-8"
          >
            高基数类别字段仅提供 PSI，不参与类别比例场景。
          </p>
          <div class="range-track">
            <input
              v-model.number="s.strength"
              type="range" step="0.1"
              :min="scenarioMeta[s.type].min"
              :max="scenarioMeta[s.type].max"
              :disabled="!s.enabled"
              :aria-label="scenarioMeta[s.type].unit"
            />
          </div>
          <div class="range-limits">
            <span>{{ scenarioMeta[s.type].unit }}</span>
            <span>{{ scenarioMeta[s.type].min }}% — {{ scenarioMeta[s.type].max }}%</span>
          </div>
          <p v-if="scenarioPreviews[s.id]" class="small muted mt-8">
            {{ scenarioPreviews[s.id] }}
          </p>
        </div>
      </div>
      <button
        v-if="!guest"
        type="button"
        class="btn subtle mt-12"
        :disabled="!canAddMissingScenario"
        @click="addMissingScenario"
      >
        <Icon name="plus" :size="14" />
        添加缺失场景
      </button>
      <div class="grid two mt-20" style="gap: 10px">
        <div class="form-field">
          <div class="field-label field-label-with-help">
            <label for="random-seed">随机种子</label>
            <HelpTip
              label="随机种子"
              text="决定随机抽样和扰动的位置，不是行号。数据、配置和种子相同，可复现相同结果。"
            />
          </div>
          <input
            id="random-seed"
            required
            v-model.number="store.seed"
            type="number"
            min="0"
            max="4294967295"
          />
        </div>
        <div class="form-field">
          <div class="field-label field-label-with-help">
            <label for="sample-size">场景样本数</label>
            <HelpTip
              label="场景样本数"
              text="每个场景使用的行数：少于基准行数时随机抽取，等于时用全部，超过时允许重复抽取。"
            />
          </div>
          <input
            id="sample-size"
            required
            v-model.number="store.samples"
            type="number"
            min="30"
            :max="maxSamples"
          />
        </div>
      </div>
      <label class="checkbox-row mt-12">
        <input v-model="store.sweep" type="checkbox" />
        <span>
          运行 0.5× / 1× / 1.5× 强度梯度
          <br />
          <span class="muted">同一字段想测多档强度？勾选即可自动运行三档。</span>
          <br />
          <span class="muted">含对照组共 {{ scenarioCount }} 个实验场景</span>
        </span>
      </label>
      <label class="checkbox-row mt-12">
        <input v-model="store.combine" type="checkbox" />
        <span>
          增加多字段组合压力场景
          <br />
          <span class="muted">按所选顺序，以 1× 强度叠加全部启用的变换</span>
        </span>
      </label>
      <div class="form-field mt-12">
        <label for="experiment-name">实验名称</label>
        <input
          id="experiment-name"
          v-model="store.experimentName"
          maxlength="100"
          placeholder="留空时按运行时间自动命名"
        />
      </div>
    </template>
    <div v-if="importError" class="error-box" role="alert">{{ importError }}</div>
    <div v-if="configPanel === 'baseline' && modelInputProblem" class="error-box" role="alert">
      {{ modelInputProblem }}
      <button
        v-if="canUseDemoLabel"
        class="link-button mt-8"
        :disabled="updatingLabel"
        @click="setLabel('y')"
      >
        改用示例标签 y
      </button>
    </div>
    <template #footer>
      <template v-if="configPanel === 'model'">
        <RouterLink v-if="guest" to="/models" class="btn" @click="closeConfig">
          <Icon name="layers" :size="14" />
          查看可用模型
        </RouterLink>
        <RouterLink v-else :to="modelPage" custom v-slot="{ href }">
          <a :href="href" class="btn" aria-haspopup="dialog" @click="openModelPage">
            <Icon name="plus" :size="14" />
            接入我的模型
          </a>
        </RouterLink>
      </template>
      <template v-if="configPanel === 'predictions'">
        <button class="btn" :disabled="!!predictionUpload" @click="openConfig('model', $event)">返回模型选择</button>
        <button class="btn primary" :disabled="!predictionReady || !!predictionUpload" @click="applyPredictions">使用两批预测</button>
      </template>
      <button v-else class="btn primary" @click="closeConfig">完成配置</button>
    </template>
  </Modal>
</template>

<style scoped>
.strength-input {display:flex;align-items:center;gap:4px;color:var(--muted)}
.strength-input input {width:72px;border:1px solid var(--control-line);border-radius:6px;background:var(--field);color:var(--ink);padding:6px;font:inherit}

.recent { margin-bottom: 20px; }
.recent-item { display:grid; width:100%; grid-template-columns:minmax(0,1fr) auto auto; gap:18px; align-items:center; background:none; color:var(--ink); padding:12px 20px; border:0; border-top:1px solid var(--line); text-align:left; font-size:13px; }
.recent-item:hover {background:var(--raised)}
.recent-item span:first-child {overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.workbench-header > div:first-child {
  min-width: 0;
  max-width: 100%;
}
.workbench-header p {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workbench-header .header-actions { flex-wrap: nowrap; }
.mode-selector > div { display: flex }
.experiment-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 18px;
}
.mode-selector, .experiment-picker {
  flex: 1 1 224px;
  min-width: 0;
  min-height: 42px;
  display: flex;
  flex-direction: row;
  align-items: center;
}
.experiment-picker {
  max-width: 380px;
  gap: 10px;
}
.experiment-picker select {
  min-width: 0;
  height: 40px;
  padding-inline: 15px;
  border-radius: 20px;
}
.work-tabs {
  width: min(100%, 456px);
  margin: 0 0 0 auto;
}
.work-tabs .segmented-control { width: 100% }
@media (max-width: 700px) {
  .work-tabs, .experiment-picker { width: 100%; max-width: none }
}
.workflow-diagram {
  display: grid;
  grid-template-columns: minmax(0, 300px) minmax(48px, 1fr) minmax(0, 280px);
  align-items: center;
  max-width: 1120px;
  min-width: 0;
  margin-inline: auto;
  padding: 24px clamp(24px, 5%, 64px);
}
.workflow-inputs {
  display: grid;
  grid-template-rows: repeat(3, 96px);
  gap: 18px;
  min-width: 0;
}
.workflow-node,
.workflow-run {
  background: var(--raised);
  border-radius: 18px;
  color: var(--ink);
  min-width: 0;
}
.workflow-node {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 14px;
  border: none;
  text-align: left;
  transition:
    background-color 160ms ease,
    color 160ms ease;
}
.workflow-node:hover:not(:disabled) {
  background: var(--primary-soft);
}
.workflow-icon {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border-radius: 12px;
  background: var(--primary-soft);
  color: var(--primary);
  flex: none;
}
.workflow-node-copy {
  display: grid;
  min-width: 0;
  gap: 2px;
}
.workflow-node-label,
.workflow-node-detail,
.workflow-node-arrow {
  color: var(--muted);
}
.workflow-node-label,
.workflow-node-detail {
  font-size: 11px;
}
.workflow-node-value {
  font-size: 13px;
  font-weight: 650;
}
.workflow-node-value,
.workflow-node-detail {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.workflow-run {
  padding: 20px;
}
.workflow-run-heading {
  display: flex;
  align-items: center;
  gap: 10px;
}
.workflow-run-heading h2 {
  font-size: 15px;
}
.workflow-run-stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin: 18px 0 13px;
}
.workflow-run-stats dt {
  font-size: 11px;
  color: var(--muted);
}
.workflow-run-stats dd {
  margin: 2px 0 0;
  font-size: 23px;
  line-height: 1.25;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.workflow-run-ready,
.workflow-run-issue {
  font-size: 11px;
  overflow-wrap: anywhere;
}
.workflow-run-ready {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--muted);
}
.workflow-run-issue {
  color: var(--amber);
}
.workflow-run-button,
.workflow-run-fix,
.workflow-result-link {
  margin-top: 12px;
}
.workflow-result-link {
  display: flex;
  justify-content: center;
  width: 100%;
}
.workflow-progress {
  margin: 16px 0;
  gap: 6px;
}
.workflow-progress .progress-track {
  margin-top: 0;
}
@media (max-width: 1020px) {
  .workflow-diagram {
    padding-inline: 24px;
    grid-template-columns: minmax(0, 270px) minmax(42px, 1fr) minmax(0, 250px);
  }
}
@media (max-width: 700px) {
  .workflow-diagram {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
    padding: 14px;
  }
  .workflow-inputs {
    grid-template-rows: repeat(3, auto);
    gap: 8px;
  }
  .workflow-node {
    min-height: 70px;
    padding: 10px 12px;
  }
  .workflow-links {
    display: none;
  }
  .workflow-run {
    padding: 16px;
  }
}
</style>
