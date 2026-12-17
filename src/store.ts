import { computed, reactive, watch } from 'vue'
import { api, post } from './api'
import type { Dataset, DatasetRole, Model, Rules, Experiment, Scenario, RunRequest, ImportedPredictions } from './types'

export const defaultRules: Rules = {
  warning: 0.2,
  critical: 0.3,
  pvalue: 0.05,
  missing: 0.1,
  prediction_change: 0.15,
  impact: 0.03,
  window: '1h',
  min_samples: 200,
}
function saved() {
  try {
    return JSON.parse(localStorage.getItem('ds-workspace-v1') || '{}')
  } catch {
    return {}
  }
}
const previous = saved()
type Session = { mode: 'local' | 'online'; account: { id: string; username: string } | null }
type Health = { version: string; storage?: string; mode: string; joblibUpload?: boolean }
export const store = reactive({
  ready: false,
  loading: true,
  connectionError: '',
  datasets: [] as Dataset[],
  models: [] as Model[],
  experiments: [] as Experiment[],
  rules: { ...defaultRules },
  batchMapping: (previous.batchMapping ?? null) as ImportedPredictions | null,
  batchLabel: (previous.batchLabel ?? null) as string | null,
  draftRules: (previous.draftRules ?? null) as Rules | null,
  activeDatasetId: previous.activeDatasetId ?? 'bank-reference',
  mode: (previous.mode === 'compare' ? 'compare' : 'stress') as 'stress' | 'compare',
  currentDatasetId: (previous.currentDatasetId || '') as string,
  currentLabel: (previous.currentLabel || null) as string | null,
  importedPredictions: (previous.importedPredictions || null) as ImportedPredictions | null,
  activeModelId:
    previous.activeModelId === undefined
      ? 'bank-logistic-v1'
      : (previous.activeModelId as string | null),
  scenarios: (previous.scenarios || []) as Scenario[],
  seed: previous.seed ?? 42,
  samples: previous.samples ?? 1357,
  sweep: previous.sweep ?? true,
  combine: previous.combine ?? false,
  experimentName:
    typeof previous.experimentName === 'string' &&
    (previous.autoNameByTime === true ||
      (previous.experimentName !== '实际数据漂移检测' &&
        !previous.experimentName.endsWith(' · 稳定性实验')))
      ? previous.experimentName
      : '',
  current: null as Experiment | null,
  currentId: previous.currentId || '',
  running: false,
  progress: 0,
  toasts: [] as { id: number; text: string; tone: 'default' | 'error' | 'success' }[],
  session: null as Session | null,
  health: null as Health | null,
})
export const online = computed(() => store.session?.mode === 'online')
export const guest = computed(() => online.value && !store.session?.account)
export const canUploadJoblib = computed(
  () => !online.value || (!!store.session?.account && !!store.health?.joblibUpload),
)
export const sessionChangeKey = 'ds-session-changed'

export function broadcastSessionChange() {
  try {
    localStorage.setItem(sessionChangeKey, String(Date.now()))
  } catch {
    // The current tab can still reload if browser storage is unavailable.
  }
}
const previousDatasetRoles = computed(() => {
  const roles = new Map<string, DatasetRole>()
  if (store.activeDatasetId) roles.set(store.activeDatasetId, 'reference')
  if (store.currentDatasetId && !roles.has(store.currentDatasetId)) {
    roles.set(store.currentDatasetId, 'current')
  }
  for (const { status, request } of store.experiments) {
    if (status !== 'completed') continue
    if (!roles.has(request.dataset_id)) roles.set(request.dataset_id, 'reference')
    const currentId = request.current_dataset_id
    if (request.mode === 'compare' && currentId && !roles.has(currentId)) {
      roles.set(currentId, 'current')
    }
  }
  return roles
})
export function datasetRole(item: Dataset) {
  if (item.id === 'bank-reference') return 'reference'
  return item.role ?? previousDatasetRoles.value.get(item.id)
}
export const referenceDatasets = computed(() =>
  store.datasets.filter((item) => datasetRole(item) === 'reference'),
)
export const actualDatasets = computed(() =>
  store.datasets.filter((item) => datasetRole(item) === 'current'),
)
export const dataset = computed(() => store.datasets.find((d) => d.id === store.activeDatasetId))
export const currentDataset = computed(() =>
  store.datasets.find((d) => d.id === store.currentDatasetId),
)
export const model = computed(() => store.models.find((m) => m.id === store.activeModelId))
export const modelInputProblem = computed(() => {
  if (!model.value || !['builtin', 'onnx'].includes(model.value.kind)) return ''
  if (model.value.kind === 'onnx' && !model.value.onnxMapping)
    return '请先在模型页面配置 ONNX 输入和输出。'
  const modelKind = model.value.kind === 'builtin' ? '内置模型' : 'ONNX 模型'
  const label = dataset.value?.label
  if (label && model.value.features.includes(label))
    return `“${label}”是${modelKind}所需的输入特征，不能同时作为真实标签。请选择实际结果列，或切换为“仅分析数据漂移”。`
  const missing = model.value.features.filter(
    (name) => !dataset.value?.profile.fields.some((f) => f.name === name),
  )
  return missing.length
    ? `${modelKind}缺少输入字段：${missing.join('、')}。请选择匹配模型，或切换为“仅分析数据漂移”。`
    : ''
})
export const compatible = computed(() => !modelInputProblem.value)
let timer: ReturnType<typeof setTimeout> | undefined
let tracking = 0
let progressMotion: { target: number; done: Promise<void>; stop: () => void } | undefined

function resetExperimentTracking() {
  clearTimeout(timer)
  progressMotion?.stop()
  return ++tracking
}

function animateProgress(target: number) {
  if (progressMotion?.target === target) return progressMotion.done
  progressMotion?.stop()
  const from = store.progress
  if (target <= from || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    store.progress = target
    return Promise.resolve()
  }

  const duration = Math.min(720, Math.max(180, (target - from) * 8))
  const start = performance.now()
  let frame = 0
  let stop = () => {}
  const done = new Promise<void>((resolve) => {
    const fallback = setTimeout(finish, duration + 50)
    stop = () => {
      cancelAnimationFrame(frame)
      clearTimeout(fallback)
      progressMotion = undefined
      resolve()
    }
    function finish() {
      store.progress = target
      stop()
    }
    function update(now: number) {
      const elapsed = Math.max(0, (now - start) / duration)
      if (elapsed >= 1) {
        finish()
        return
      }
      store.progress = from + (target - from) * elapsed
      frame = requestAnimationFrame(update)
    }
    frame = requestAnimationFrame(update)
  })
  progressMotion = { target, done, stop }
  return done
}

export function notify(text: string, variant: boolean | 'success' = false) {
  const id = Date.now() + Math.random()
  const tone = variant === 'success' ? 'success' : variant ? 'error' : 'default'
  store.toasts.push({ id, text, tone })
  setTimeout(
    () => {
      store.toasts = store.toasts.filter((t) => t.id !== id)
    },
    tone === 'error' ? 8000 : 4000,
  )
}
export const scenarioMeta = {
  mean_shift: {
    name: '数值均值偏移',
    icon: 'trending-up',
    desc: '整体移动数值分布，模拟客群与业务规模变化。',
    unit: '均值偏移',
    min: -80,
    max: 100,
  },
  variance: {
    name: '数值方差变化',
    icon: 'expand',
    desc: '保持均值，改变分布离散程度。',
    unit: '方差增量',
    min: -80,
    max: 200,
  },
  categorical: {
    name: '类别比例变化',
    icon: 'pie-chart',
    desc: '重采样完整样本，调整指定类别所占比例。',
    unit: '目标占比',
    min: 1,
    max: 99,
  },
  missing: {
    name: '缺失值增加',
    icon: 'circle-dashed',
    desc: '将字段缺失率提高到指定水平。',
    unit: '目标缺失率',
    min: 0,
    max: 90,
  },
  outlier: {
    name: '极端值注入',
    icon: 'zap',
    desc: '注入偏离均值 5–10 个标准差的极端值。',
    unit: '注入比例',
    min: 0,
    max: 30,
  },
}
export const detectionFields = computed(() => {
  const d = dataset.value
  return d?.profile.fields.filter(f => f.name !== d.label &&
    !['exclude','id','time'].includes(d.field_settings?.[f.name] ?? '')) ?? []
})
export function resetScenarios() {
  const fields = detectionFields.value
  const numeric = fields.filter((f) => f.type === 'numeric')
  const categorical = fields.filter(
    (f) => f.type === 'categorical' && f.unique > 1 && f.unique <= 50,
  )
  const choose = (name: string, fallback = 0) =>
    numeric.find((f) => f.name === name)?.name || numeric[fallback]?.name || numeric[0]?.name || ''
  const cat = categorical.find((f) => f.name === 'job') || categorical[0]
  store.scenarios = [
    {
      id: 'mean',
      type: 'mean_shift',
      field: choose('duration'),
      strength: 30,
      category: null,
      enabled: numeric.length > 0,
    },
    {
      id: 'variance',
      type: 'variance',
      field: choose('balance', 1),
      strength: 80,
      category: null,
      enabled: numeric.length > 0,
    },
    {
      id: 'category',
      type: 'categorical',
      field: cat?.name || '',
      strength: 60,
      category: cat?.categories?.[0]?.name || null,
      enabled: !!cat,
    },
    {
      id: 'missing',
      type: 'missing',
      field: choose('duration') || fields[0]?.name || '',
      strength: 25,
      category: null,
      enabled: numeric.length > 0,
    },
    {
      id: 'outlier',
      type: 'outlier',
      field: choose('age'),
      strength: 5,
      category: null,
      enabled: false,
    },
  ]
}
export function selectDataset(id: string) {
  if (store.activeDatasetId !== id) {
    store.importedPredictions = null
    store.draftRules = null
    store.batchMapping = null
    store.batchLabel = null
  }
  store.activeDatasetId = id
  if (id && id === store.currentDatasetId) selectCurrentDataset('')
  store.samples = dataset.value?.profile.rows || 1000
  resetScenarios()
  if (!compatible.value) store.activeModelId = null
}
export function selectCurrentDataset(id: string) {
  if (store.currentDatasetId !== id) store.importedPredictions = null
  store.currentDatasetId = id
  // New observations have no confirmed ground truth until the user selects it.
  store.currentLabel = null
}
export function setMode(mode: 'stress' | 'compare') {
  store.mode = mode
  if (mode === 'stress' && !store.scenarios.length) resetScenarios()
}
export async function loadDemo() {
  if (store.running) return
  const demo = store.datasets.find((d) => d.id === 'bank-reference')
  if (!demo) {
    notify('示例数据尚未加载，请稍后重试', true)
    return
  }
  if (demo.label !== 'y' || Object.keys(demo.field_settings ?? {}).length) {
    try {
      const updated = await api<Dataset>(`/datasets/${demo.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ label: 'y', field_settings: {} }),
      })
      store.datasets = store.datasets.map((d) => (d.id === updated.id ? updated : d))
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
      return
    }
  }
  store.draftRules = null
  store.batchMapping = null
  store.batchLabel = null
  store.mode = 'stress'
  store.importedPredictions = null
  store.activeDatasetId = 'bank-reference'
  if (store.currentDatasetId === 'bank-reference') selectCurrentDataset('')
  store.activeModelId = 'bank-logistic-v1'
  store.seed = 42
  store.samples = dataset.value?.profile.rows || 1357
  store.experimentName = ''
  store.sweep = true
  store.combine = false
  resetScenarios()
  notify('已加载公开数据和示例模型，可以开始实验')
}
export async function initialize() {
  store.loading = true
  store.connectionError = ''
  try {
    const firstLoad = !store.session
    store.session = await api<Session>('/auth/session')
    if (firstLoad && online.value) {
      Object.assign(store, {
        draftRules: null,
        batchMapping: null,
        batchLabel: null,
        activeDatasetId: 'bank-reference',
        activeModelId: 'bank-logistic-v1',
        mode: 'stress',
        currentDatasetId: '',
        currentLabel: null,
        importedPredictions: null,
        scenarios: [],
        seed: 42,
        samples: 1357,
        sweep: true,
        combine: false,
        experimentName: '',
        currentId: '',
      })
    }
    const [ds, ms, es, rules, health] = await Promise.all([
      api<Dataset[]>('/datasets'),
      api<Model[]>('/models'),
      api<Experiment[]>('/experiments'),
      api<Rules>('/rules'),
      api<Health>('/health'),
    ])
    store.datasets = ds
    store.models = ms
    store.experiments = es
    store.rules = rules
    store.health = health
    const selectedDataset = ds.find((item) => item.id === store.activeDatasetId)
    const categoryChoices = selectedDataset?.profile.fields.filter(
      (field) => field.name !== selectedDataset.label && field.type === 'categorical'
        && field.unique > 1 && field.unique <= 50,
    ) || []
    for (const scenario of store.scenarios) {
      if (scenario.type !== 'categorical') continue
      const selectedField = selectedDataset?.profile.fields.find((field) => field.name === scenario.field)
      if (selectedField?.unique && selectedField.unique > 50) {
        scenario.enabled = false
        scenario.field = categoryChoices[0]?.name || ''
        scenario.category = categoryChoices[0]?.categories?.[0]?.name || null
      }
    }
    if (
      store.activeDatasetId &&
      !referenceDatasets.value.some((d) => d.id === store.activeDatasetId)
    ) {
      selectDataset(referenceDatasets.value[0]?.id || '')
    }
    if (!actualDatasets.value.some((d) => d.id === store.currentDatasetId)) {
      selectCurrentDataset('')
    }
    if (!store.scenarios.length) resetScenarios()
    const active = es.find((e) => e.status === 'running' || e.status === 'queued')
    const current =
      active?.id ||
      (es.some((e) => e.id === store.currentId) ? store.currentId : '') ||
      (online.value ? es.find((e) => e.status === 'completed')?.id : '')
    if (current) await openExperiment(current)
    store.ready = true
  } catch (e) {
    store.connectionError = e instanceof Error ? e.message : '连接工作区失败'
  } finally {
    store.loading = false
  }
}
export async function refreshExperiments() {
  store.experiments = await api<Experiment[]>('/experiments')
}
export async function openExperiment(id: string) {
  if (store.running && id !== store.currentId) throw new Error('请等待当前实验完成后再切换实验')
  const version = tracking
  const item = await api<Experiment>(`/experiments/${id}`)
  if (version !== tracking) return
  const nextVersion = resetExperimentTracking()
  store.current = item
  store.currentId = id
  store.running = item.status === 'queued' || item.status === 'running'
  store.progress = item.progress
  if (store.running) timer = setTimeout(() => poll(id, nextVersion), 250)
}

async function trackExperiment(item: Experiment, version: number) {
  store.current = item
  store.currentId = item.id
  if (item.status === 'queued' || item.status === 'running') {
    void animateProgress(item.progress)
    timer = setTimeout(() => poll(item.id, version), 250)
    return
  }
  if (item.status === 'completed') {
    await animateProgress(item.progress)
    if (version !== tracking) return
    notify(
      guest.value
        ? '示例实验已完成'
        : online.value
          ? '实验结果已保存到个人工作区'
          : '实验已完成，结果已保存到本机',
      'success',
    )
  } else {
    progressMotion?.stop()
    store.progress = item.progress
    notify(item.error || '实验已取消', item.status === 'failed')
  }
  store.running = false
  await refreshExperiments()
}

async function poll(id: string, version: number) {
  try {
    const item = await api<Experiment>(`/experiments/${id}`)
    if (version === tracking) await trackExperiment(item, version)
  } catch (e) {
    if (version !== tracking) return
    progressMotion?.stop()
    store.running = false
    notify(String(e), true)
  }
}
function defaultExperimentName(datasetId: string) {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  const stamp = `${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`
  const name = datasetId === 'bank-reference'
    ? 'Bank Marketing'
    : store.datasets.find((item) => item.id === datasetId)?.name || '实验'
  const base = `${name.slice(0, 82)} · ${stamp}`
  const names = new Set(store.experiments.map((item) => item.name))
  let candidate = base
  for (let suffix = 2; names.has(candidate); suffix++) candidate = `${base}-${suffix}`
  return candidate
}
export function deduplicateScenarios(scenarios: Scenario[]) {
  const seen = new Set<string>()
  return scenarios.filter((scenario) => {
    if (!scenario.enabled) return true
    const key = JSON.stringify([scenario.type, scenario.field, scenario.strength, scenario.category])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}
export async function run(overrides?: Partial<RunRequest>) {
  if (store.running) return
  const datasetId = overrides?.dataset_id || dataset.value?.id
  if (!datasetId) {
    notify('请先选择数据集', true)
    return
  }
  const payload = draftRequest(datasetId)
  if (overrides?.dataset_id) Object.assign(payload, overrides)
  const configured = payload.scenarios
  if (payload.mode !== 'compare') payload.scenarios = deduplicateScenarios(configured)
  const duplicates = configured.length - payload.scenarios.length
  const normalized = payload.scenarios
  // A dataset may have no fields of a disabled scenario's type.
  payload.scenarios = normalized.filter(s => s.enabled || (s.field && Number.isFinite(s.strength)))
  const version = resetExperimentTracking()
  const previous = store.current
  store.current = null
  store.progress = 0
  store.running = true
  try {
    const item = await post<Experiment>('/experiments', payload)
    if (version !== tracking) return
    if (duplicates) {
      if (configured === store.scenarios) store.scenarios = normalized
      notify(`已合并 ${duplicates} 条重复场景，相同配置只运行一次`)
    }
    store.experiments.unshift(item)
    await trackExperiment(item, version)
  } catch (e) {
    if (version !== tracking) return
    store.current ??= previous
    store.running = false
    notify(e instanceof Error ? e.message : String(e), true)
  }
}
export function draftRequest(datasetId: string): RunRequest {
  return {
    name: store.experimentName.trim() || defaultExperimentName(datasetId),
    dataset_id: datasetId,
    field_settings: dataset.value?.field_settings ?? {},
    mode: store.mode,
    current_dataset_id: store.mode === 'compare' ? store.currentDatasetId || null : null,
    current_label: store.mode === 'compare' ? store.currentLabel : null,
    model_id: store.activeModelId,
    predictions: store.mode === 'compare' && !store.activeModelId ? store.importedPredictions : null,
    label: dataset.value?.label ?? null,
    seed: store.seed,
    samples: store.mode === 'compare' ? null : store.samples,
    scenarios: store.mode === 'compare' ? [] : store.scenarios,
    sweep: store.mode === 'stress' && store.sweep,
    combine: store.mode === 'stress' && store.combine,
    rules: store.draftRules ?? store.rules,
  }
}

export function restoreDraft(request: RunRequest, nextBatch = false) {
  if (store.running) return false
  const p: RunRequest = JSON.parse(JSON.stringify(request))
  const reference = referenceDatasets.value.find(d => d.id === p.dataset_id)
  if (!reference || (p.model_id && !store.models.some(m => m.id === p.model_id)) ||
      (!nextBatch && p.current_dataset_id && !actualDatasets.value.some(d => d.id === p.current_dataset_id))) {
    notify('关联的数据集或模型已不可用，请重新配置', true)
    return false
  }
  if (JSON.stringify(reference.field_settings ?? {}) !== JSON.stringify(p.field_settings ?? {})) {
    notify('基准字段设置已更改，请在数据集页面核对后再加载', true)
    return false
  }
  if (reference.label !== p.label) {
    notify('基准标签已变更，请在数据集页面确认原标签（' + (p.label || '无') + '）后再加载', true)
    return false
  }
  selectDataset(p.dataset_id)
  store.mode = p.mode ?? 'stress'
  selectCurrentDataset(nextBatch ? '' : p.current_dataset_id || '')
  store.currentLabel = nextBatch ? null : p.current_label ?? null
  store.batchMapping = nextBatch ? p.predictions ?? null : null
  store.batchLabel = nextBatch ? p.current_label ?? null : null
  store.importedPredictions = nextBatch ? null : p.predictions ?? null
  store.activeModelId = p.model_id
  if (p.mode !== 'compare') store.scenarios = p.scenarios
  store.seed = p.seed
  store.samples = p.samples ?? reference.profile.rows
  store.sweep = p.sweep
  store.combine = !!p.combine
  store.experimentName = ''
  store.draftRules = p.rules
  return true
}
export async function cancel() {
  if (store.current?.status === 'queued' || store.current?.status === 'running') {
    await post(`/experiments/${store.current.id}/cancel`)
    notify('正在取消，当前计算步骤结束后停止')
  }
}
export async function saveRules(rules: Rules) {
  store.rules = await api<Rules>('/rules', { method: 'PUT', body: JSON.stringify(rules) })
  notify('监控规则已保存')
}
watch(
  () => [
    store.activeDatasetId,
    store.mode,
    store.currentDatasetId,
    store.currentLabel,
    store.importedPredictions,
    store.activeModelId,
    store.scenarios,
    store.seed,
    store.samples,
    store.sweep,
    store.combine,
    store.experimentName,
    store.currentId,
    store.draftRules,
    store.batchMapping,
    store.batchLabel,
  ],
  () => {
    if (store.session?.mode !== 'local') return
    localStorage.setItem(
      'ds-workspace-v1',
      JSON.stringify({
        activeDatasetId: store.activeDatasetId,
        mode: store.mode,
        currentDatasetId: store.currentDatasetId,
        currentLabel: store.currentLabel,
        importedPredictions: store.importedPredictions,
        activeModelId: store.activeModelId,
        scenarios: store.scenarios,
        seed: store.seed,
        samples: store.samples,
        sweep: store.sweep,
        combine: store.combine,
        experimentName: store.experimentName,
        autoNameByTime: true,
        currentId: store.currentId,
        draftRules: store.draftRules,
        batchMapping: store.batchMapping,
        batchLabel: store.batchLabel,
      }),
    )
  },
  { deep: true },
)
