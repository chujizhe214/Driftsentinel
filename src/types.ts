export interface Feature {
  name: string
  type: 'numeric' | 'categorical'
  unique: number
  missing: number
  count: number
  mean?: number
  std?: number
  min?: number
  max?: number
  median?: number
  q25?: number
  q75?: number
  categories?: { name: string; count: number; share: number }[]
}
export type DatasetRole = 'reference' | 'current'
export type FieldSetting = 'numeric' | 'categorical' | 'exclude' | 'time' | 'id'
export interface Dataset {
  field_settings?: Record<string, FieldSetting>
  id: string
  name: string
  source: string
  label: string | null
  role?: DatasetRole | null
  createdAt: string
  profile: {
    rows: number
    columns: number
    missing: number
    duplicates: number
    fields: Feature[]
    labelCandidates: string[]
    preview: Record<string, string | number | null>[]
  }
}
export interface Model {
  id: string
  name: string
  version: string
  kind: 'builtin' | 'adapter' | 'joblib' | 'onnx'
  algorithm: string
  path?: string
  filename?: string
  runtime?: { sklearnVersion: string; isolated: boolean }
  status: 'ready' | 'unvalidated' | 'error'
  positiveClass: string
  negativeClass: string
  features: string[]
  hasProba: boolean | null
  trainRows?: number
  createdAt: string
  lastValidation?: { ok: boolean; at: string; rows?: number; error?: string }
  onnx?: {
    inputs: { name: string; type: string; width: number }[]
    outputs: { name: string; kind: 'class' | 'probability_vector' | 'probability_matrix' | 'probability_map' }[]
  }
  onnxMapping?: OnnxMapping
}
export interface OnnxMapping {
  inputs: Record<string, string[]>
  fill: Record<string, string>
  class_output: string
  probability_output: string | null
  probability_column: 0 | 1 | null
}
export interface PredictionTable {
  id: string
  name: string
  rows: number
  columns: string[]
}
export interface PredictionBatch {
  table_id: string
  data_id_column: string
  prediction_id_column: string
  class_column: string
  probability_column: string | null
}
export interface ImportedPredictions {
  reference: PredictionBatch
  current: PredictionBatch
  positive_class: string
  negative_class: string
}
export interface Rules {
  warning: number
  critical: number
  pvalue: number
  missing: number
  field_missing?: ScopedFieldThreshold[]
  psi_performance?: (ScopedFieldThreshold & { second_field?: string })[]
  prediction_change: number
  impact: number
  window: '15m' | '1h' | '6h' | '24h'
  min_samples: number
}
export interface ScopedFieldThreshold {
  dataset_id: string
  model_id: string
  field: string
  threshold: number
}
export type ScenarioType = 'mean_shift' | 'variance' | 'categorical' | 'missing' | 'outlier'
export interface Scenario {
  id: string
  type: ScenarioType
  field: string
  strength: number
  category: string | null
  enabled: boolean
}
export interface RunRequest {
  field_settings?: Record<string, FieldSetting> | null
  name: string
  dataset_id: string
  mode?: 'stress' | 'compare'
  current_dataset_id?: string | null
  current_label?: string | null
  predictions?: ImportedPredictions | null
  model_id: string | null
  label: string | null
  seed: number
  samples: number | null
  scenarios: Scenario[]
  sweep: boolean
  combine?: boolean
  rules: Rules
}
export interface Metrics {
  accuracy: number
  precision: number
  recall: number
  f1: number
  auc: number | null
  confusion: number[][]
  roc: { x: number; y: number }[] | null
}
export interface Evaluation {
  positiveRate: number
  probability: number[] | null
  metrics: Metrics | null
  reason: string | null
}
export interface Detection {
  name: string
  type: string
  psi: number
  method: string
  methodNote?: string | null
  statistic: number | null
  pvalue: number | null
  adjustedPvalue?: number | null
  missing: number
  missingThreshold?: number
  referenceMissing: number
  risk: 'critical' | 'warning' | 'stable'
  distribution: {
    labels: string[]
    reference?: number[]
    current: number[]
    psi: number
    categoryCount?: number
    newCategories?: number
    lostCategories?: number
    newCategoryShare?: number
  }
}
export interface ScenarioResult {
  category?: string | null
  id: string
  type: ScenarioType | 'control' | 'combined' | 'observed'
  name: string
  field: string
  strength: number
  fields: Detection[]
  evaluation: Evaluation | null
  maxPsi: number
  minPvalue: number | null
  minAdjustedPvalue?: number | null
  maxMissing: number
  f1Drop: number | null
  impacted: boolean | null
  psiPerformance?: { field: string; fields?: string[]; threshold: number; psi: number; triggered: boolean } | null
}
export interface CalibrationRow {
  threshold: number
  tp: number
  fp: number
  fn: number
  tn: number
  recall: number | null
  precision: number | null
  falseAlarm: number | null
  missRate: number | null
  f1: number | null
}
export interface Family {
  rows: CalibrationRow[]
  best: CalibrationRow | null
  candidate?: CalibrationRow | null
  validation?: CalibrationRow | null
  previousValidation?: CalibrationRow
  count: number
  reason: string | null
}
export interface Result {
  categoricalPsi?: 'all'
  mode?: 'stress' | 'compare'
  baseline: Evaluation | null
  pvalueCorrection?: 'benjamini-hochberg'
  scenarios: ScenarioResult[]
  referenceDistributions?: Record<string, { labels: string[]; values: number[] }>
  calibration: CalibrationResult
  duration: number
  rows: number
  currentRows?: number
  warnings?: string[]
  ignoredFields?: string[]
  fields: number
  assumption: string
}
export interface CalibrationResult {
  available: boolean
  reason?: string
  families: Record<string, Family>
  predictionReplay?: CalibrationRow & { skipped: number }
  missingFields?: Record<string, Family>
  psiPerformance?: (Family & {
    field: string
    secondField?: string
    uniqueHits?: number[]
    validationUniqueHits?: number[]
    noiseCheck?: { hits: number; repeats: number; sampleSize: number }
  }) | null
  screening?: {
    minScenariosPerClass: number
    minRecall: number
    maxFalseAlarm: number
    tuningSamples: number | null
    validationSamples: number | null
    source?: 'batches'
    splitMethod?: 'chronological'
    tuningAffected?: number
    validationAffected?: number
    affectedBatches?: number
    otherBatches?: number
  }
}
export interface BatchSignals {
  predictionDelta?: number | null
  actualDelta?: number | null
  probabilityDistance?: number | null
}
export interface CalibrationBatch extends BatchSignals {
  id: string
  name: string
  datasetName: string | null
  createdAt: string
  rows: number
  f1Drop: number
}
export interface Experiment {
  id: string
  name: string
  datasetName: string
  currentDatasetName?: string
  modelName: string
  modelVersion: string | null
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
  progress: number
  message: string
  createdAt: string
  startedAt?: string
  finishedAt?: string
  request: RunRequest
  result: Result | null
  error: string | null
  summary?: { duration: number; scenarios: number; impacted: number; driftFields?: number } | null
}
