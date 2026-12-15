<script setup lang="ts">
import { computed, nextTick, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, post, date, download } from '../api'
import {
  store,
  dataset,
  notify,
  online,
  guest,
  canUploadJoblib,
  referenceDatasets,
  selectDataset,
} from '../store'
import type { Model, OnnxMapping } from '../types'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import { captureModalOrigin, type ModalOrigin } from '../modalOrigin'
const adding = ref(false),
  saving = ref(false),
  error = ref(''),
  validating = ref(''),
  deleting = ref('')
const templateStep = ref<'choose' | 'reminder' | null>(null)
const supportsProbability = ref(false)
const templateNextButton = ref<HTMLButtonElement>()
const detailId = ref('')
const detail = computed(() => store.models.find((model) => model.id === detailId.value))
const baselineModel = ref<Model | null>(null)
const baselineId = ref('')
const modalOrigin = shallowRef<ModalOrigin>()
const addTrigger = ref<HTMLButtonElement>()
const sources = { builtin: '内置可复现模型', adapter: '本地 Python 适配器', joblib: '本地模型文件', onnx: 'ONNX 模型文件' }
const route = useRoute()
const router = useRouter()
function openDetail(id: string, event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  detailId.value = id
}
function openDelete(id: string, event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  deleting.value = id
}
function openTemplate(event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  templateStep.value = 'choose'
}
function showTemplateReminder(event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event, modalOrigin.value)
  templateStep.value = 'reminder'
}
async function returnToTemplateChoice(event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event, modalOrigin.value)
  templateStep.value = 'choose'
  await nextTick()
  templateNextButton.value?.focus({ preventScroll: true })
}
function downloadTemplate() {
  download(`/api/adapter-template?probability=${supportsProbability.value}`)
  templateStep.value = null
}
const form = reactive({
  name: '',
  version: '1.0.0',
  path: '',
  positive_class: '1',
  negative_class: '0',
  consent: false,
})
const source = ref<'joblib' | 'adapter' | 'onnx'>(canUploadJoblib.value ? 'joblib' : 'onnx')
const modelFile = ref<File>()
const canSave = computed(
  () =>
    form.name.trim() &&
    (source.value === 'adapter' ? form.path.trim() :
      modelFile.value?.name.toLowerCase().endsWith('.' + source.value)) &&
    form.version.trim() &&
    (source.value === 'onnx' || form.consent) &&
    form.positive_class.trim() && form.negative_class.trim() &&
    form.positive_class !== form.negative_class,
)
function openAdd(origin?: ModalOrigin) {
  modalOrigin.value = origin
  if (!canUploadJoblib.value) source.value = 'onnx'
  modelFile.value = undefined
  adding.value = true
  error.value = ''
}
function chooseModelFile(event: Event) {
  modelFile.value = (event.target as HTMLInputElement).files?.[0]
  if (modelFile.value && !form.name.trim())
    form.name = modelFile.value.name.replace(/\.(joblib|onnx)$/i, '').slice(0, 80)
}
function useModel(id: string) {
  store.importedPredictions = null
  store.activeModelId = id
  notify('已选择模型，请返回工作台运行实验')
}
async function add(event: SubmitEvent) {
  const submitter = event.submitter instanceof HTMLElement ? event.submitter : null
  const nextOrigin = captureModalOrigin(submitter, modalOrigin.value)
  saving.value = true
  error.value = ''
  try {
    let item: Model
    if (source.value !== 'adapter' && modelFile.value) {
      const { name, version, positive_class, negative_class, consent } = form
      const body = new FormData()
      body.append('file', modelFile.value)
      body.append(
        'metadata',
        JSON.stringify({ name, version, positive_class, negative_class, consent }),
      )
      item = await api<Model>(`/models/${source.value}`, { method: 'POST', body })
    } else {
      item = await post<Model>('/models', form)
    }
    store.models.unshift(item)
    store.importedPredictions = null
    store.activeModelId = item.id
    adding.value = false
    if (item.kind === 'onnx') openMapping(item, nextOrigin)
    else notify('模型已登记，请用基准数据校验输出')
    form.name = ''
    form.path = ''
    form.consent = false
    modelFile.value = undefined
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}
const mappingModel = ref<Model | null>(null)
const mappingDatasetId = ref('')
const mappingDraft = ref<OnnxMapping>()
const mappingFields = computed(() => {
  const selected = referenceDatasets.value.find((item) => item.id === mappingDatasetId.value)
  return selected?.profile.fields.filter((field) => field.name !== selected.label) || []
})
const fillFields = computed(() => [...new Set(Object.values(mappingDraft.value?.inputs || {}).flat().filter(Boolean))])
const matrixOutput = computed(() => mappingModel.value?.onnx?.outputs.some(
  (item) => item.name === mappingDraft.value?.probability_output && item.kind === 'probability_matrix',
))
const mappingReady = computed(() => {
  const draft = mappingDraft.value
  const available = new Set(mappingFields.value.map((field) => field.name))
  return draft?.class_output && Object.values(draft.inputs).every(
    (columns) => columns.every((name) => available.has(name)) && new Set(columns).size === columns.length,
  ) && (!matrixOutput.value || draft.probability_column !== null)
})
function openMapping(item: Model, origin?: ModalOrigin) {
  if (!item.onnx) return
  modalOrigin.value = origin
  error.value = ''
  mappingDatasetId.value = store.activeDatasetId
  const existing = item.onnxMapping
  const outputs = item.onnx.outputs
  const probability = outputs.filter((entry) => entry.kind !== 'class')
  mappingDraft.value = {
    inputs: Object.fromEntries(item.onnx.inputs.map((input) => [
      input.name,
      existing?.inputs[input.name]?.slice() ?? Array.from({ length: input.width }, () => (
        input.width === 1 && mappingFields.value.some((field) => field.name === input.name) ? input.name : ''
      )),
    ])),
    fill: Object.assign(Object.create(null), existing?.fill),
    class_output: existing?.class_output ?? outputs.find((entry) => entry.kind === 'class')?.name ?? '',
    probability_output: existing ? existing.probability_output : probability.length === 1 &&
      probability[0].kind === 'probability_map' ? probability[0].name : null,
    probability_column: existing?.probability_column ?? null,
  }
  mappingModel.value = item
}
async function saveMapping() {
  const draft = mappingDraft.value
  const item = mappingModel.value
  if (!draft || !item || !mappingReady.value) return
  saving.value = true
  error.value = ''
  try {
    const updated = await api<Model>(`/models/${item.id}/onnx-mapping`, {
      method: 'PUT',
      body: JSON.stringify({
        ...draft,
        fill: Object.fromEntries(fillFields.value.filter((field) => draft.fill[field]?.trim()).map(
          (field) => [field, draft.fill[field]],
        )),
        probability_column: matrixOutput.value ? draft.probability_column : null,
      }),
    })
    store.models = store.models.map((entry) => entry.id === updated.id ? updated : entry)
    if (mappingDatasetId.value !== store.activeDatasetId) selectDataset(mappingDatasetId.value)
    mappingModel.value = null
    await validate(updated)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}
watch(
  () => route.query.add,
  async (choice) => {
    if (choice !== 'onnx' || guest.value) return
    const bounds = window.history.state?.modelDialogBounds as ModalOrigin['bounds'] | undefined
    await nextTick()
    if (route.path !== '/models' || route.query.add !== choice) return
    source.value = 'onnx'
    openAdd(bounds ? { bounds, returnFocus: addTrigger.value } : undefined)
    void router.replace({ query: {}, state: { modelDialogBounds: null } })
  },
  { immediate: true },
)
function missingModelInputs(model: Model) {
  const error = model.lastValidation?.error || ''
  const marker = '模型缺少输入字段'
  const start = error.indexOf(marker)
  if (start < 0) return []
  return error
    .slice(start + marker.length)
    .replace(/^[：:\s]+/, '')
    .split(/[、，,]\s*/)
    .filter(Boolean)
}
function openBaselineSelection(model: Model, event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event, detailId.value ? modalOrigin.value : undefined)
  baselineId.value = store.activeDatasetId
  detailId.value = ''
  baselineModel.value = model
}
async function confirmBaseline() {
  const model = baselineModel.value
  if (
    !model ||
    validating.value ||
    !referenceDatasets.value.some((item) => item.id === baselineId.value)
  )
    return
  if (baselineId.value !== store.activeDatasetId) selectDataset(baselineId.value)
  baselineModel.value = null
  await validate(model)
}
async function validate(model: Model) {
  const validationDataset = dataset.value
  validating.value = model.id
  try {
    const item = await post<Model>(`/models/${model.id}/validate`, {
      dataset_id: validationDataset?.id ?? store.activeDatasetId,
    })
    store.models = store.models.map((m) => (m.id === item.id ? item : m))
    notify('模型校验通过：输出形状、类别和概率均有效', 'success')
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e)
    notify(
      message.includes('模型缺少输入字段')
        ? '当前基准数据「' +
            (validationDataset?.name || '未命名数据集') +
            '」缺少此模型的输入字段，请选择与模型训练数据匹配的基准数据后重试。'
        : message,
      true,
    )
    store.models = await api<Model[]>('/models')
  } finally {
    validating.value = ''
  }
}
async function remove() {
  try {
    await api(`/models/${deleting.value}`, { method: 'DELETE' })
    store.models = store.models.filter((m) => m.id !== deleting.value)
    if (store.activeModelId === deleting.value) store.activeModelId = null
    deleting.value = ''
    notify('模型登记已移除')
  } catch (e) {
    notify(String(e), true)
  }
}
</script>
<template>
  <div class="page-header">
    <div>
      <p class="eyebrow">MODEL REGISTRY</p>
      <h1>模型</h1>
      <p>
        {{
          !online
            ? '上传表格二分类 ONNX，也可接入受信任的本地模型和 Python 适配器。'
            : canUploadJoblib
              ? '上传表格二分类 ONNX 或受信任的本机 .joblib 模型。'
              : '登录后可上传自己的表格二分类 ONNX，由平台运行推理。'
        }}
      </p>
    </div>
    <div v-if="!guest" class="header-actions">
      <button ref="addTrigger" class="btn primary" @click="openAdd(captureModalOrigin($event))">
        <Icon name="plus" :size="14" />
        接入模型
      </button>
    </div>
  </div>
  <div class="info-strip mb-20">
    <Icon name="info" />
    <span>
      ONNX 须输出每行的预测类别，概率选填。字段顺序和正负类应与模型导出设置一致。
      <template v-if="!guest">
        当前校验数据为
        <strong>{{ dataset?.name }}</strong>
        。
      </template>
    </span>
  </div>
  <div class="grid catalog-grid">
    <section
      v-for="m in store.models"
      :key="m.id"
      class="panel catalog-card"
      :class="{ active: store.activeModelId === m.id }"
    >
      <div class="flex between">
        <div class="file-tile">
          <Icon :name="m.kind === 'builtin' ? 'layers' : 'code'" :size="19" />
        </div>
        <div class="flex catalog-card-status">
          <span v-if="store.activeModelId === m.id" class="tag green">当前模型</span>
          <button
            type="button"
            class="icon-btn"
            title="模型详情"
            :aria-label="'模型详情：' + m.name"
            @click="openDetail(m.id, $event)"
          >
            <Icon name="info" :size="14" />
          </button>
          <button
            v-if="m.kind !== 'builtin'"
            type="button"
            class="icon-btn"
            :title="'删除 ' + m.name"
            :aria-label="'删除 ' + m.name"
            @click="openDelete(m.id, $event)"
          >
            <Icon name="trash" :size="14" />
          </button>
        </div>
      </div>
      <h3>{{ m.name }}</h3>
      <p>{{ m.algorithm }} · v{{ m.version }}</p>
      <div class="catalog-card-stats model-stats">
        <div>
          <strong class="mono">{{ m.positiveClass }} / {{ m.negativeClass }}</strong>
          <small>正类 / 负类</small>
        </div>
        <div>
          <strong>
            <span class="tag" :class="m.hasProba ? 'green' : 'gray'">
              {{
                m.hasProba === null
                  ? '待校验'
                  : m.hasProba
                    ? m.kind === 'onnx' ? '正类概率可用' : 'predict_proba 可用'
                    : '未提供 · AUC 不可用'
              }}
            </span>
          </strong>
          <small>预测概率</small>
        </div>
        <div>
          <strong>
            <span class="tag" :class="m.status">
              {{ { ready: '可用', unvalidated: '待校验', error: '校验失败' }[m.status] }}
            </span>
          </strong>
          <small>输出校验</small>
        </div>
      </div>
      <div class="card-actions">
        <button v-if="m.kind === 'onnx'" class="btn sm" @click="openMapping(m, captureModalOrigin($event))">
          配置输入输出
        </button>
        <button
          v-if="!online || m.kind === 'onnx' || (canUploadJoblib && m.kind === 'joblib')"
          class="btn sm"
          :disabled="!!validating || (m.kind === 'onnx' && !m.onnxMapping)"
          @click="validate(m)"
        >
          <Icon
            :name="validating === m.id ? 'loader' : 'checks'"
            :class="{ spin: validating === m.id }"
            :size="13"
          />
          {{ validating === m.id ? '校验中…' : '校验输出' }}
        </button>
        <button class="btn sm" :disabled="store.activeModelId === m.id" @click="useModel(m.id)">
          用于实验
        </button>
      </div>
      <p v-if="validating === m.id" class="small muted" role="status">
        {{ m.kind === 'onnx' ? '正在用基准样本校验 ONNX 输出。' : '正在检查兼容性并校验输出。首次准备环境可能需要几分钟。' }}
      </p>
      <div
        v-else-if="missingModelInputs(m).length"
        class="info-strip amber model-baseline-guidance mt-12"
        role="status"
      >
        <Icon name="database" :size="15" />
        <div>
          <strong>请检查基准数据</strong>
          <p>
            上次校验用的基准数据缺少模型所需的字段。请选择列名与训练时一致的基准数据，再重新校验。
          </p>
          <details>
            <summary>查看缺少的输入字段</summary>
            <code>{{ missingModelInputs(m).join('、') }}</code>
          </details>
          <button
            class="link-button model-baseline-link"
            :disabled="!!validating"
            @click="openBaselineSelection(m, $event)"
          >
            选择匹配的基准数据
            <Icon name="arrow" :size="12" />
          </button>
        </div>
      </div>
      <button
        v-else-if="m.lastValidation?.error"
        class="link-button mt-12"
        @click="openDetail(m.id, $event)"
      >
        查看校验失败原因
      </button>
    </section>
  </div>
  <p v-if="!online" class="small muted mt-20">
    需要自定义预测逻辑？
    <button type="button" class="link-button" @click="openTemplate">
      下载适配器模板
      <Icon name="arrow" :size="13" />
    </button>
  </p>
  <Modal v-if="detail" :title="detail.name + ' · 模型详情'" :origin="modalOrigin" @close="detailId = ''">
    <div class="kv">
      <span>模型来源</span>
      <strong>{{ sources[detail.kind] }}</strong>
    </div>
    <div v-if="detail.runtime" class="kv">
      <span>预测环境</span>
      <strong>
        scikit-learn {{ detail.runtime.sklearnVersion }} ·
        {{ detail.runtime.isolated ? '自动匹配' : '平台环境' }}
      </strong>
    </div>
    <div v-if="detail.trainRows" class="kv">
      <span>训练样本 / 随机种子</span>
      <strong>{{ detail.trainRows.toLocaleString() }} / 42</strong>
    </div>
    <div v-if="detail.lastValidation" class="kv">
      <span>最近校验</span>
      <strong>{{ date(detail.lastValidation.at) }}</strong>
    </div>
    <div
      v-if="detail.lastValidation?.error && missingModelInputs(detail).length"
      class="info-strip amber model-baseline-guidance"
      role="status"
    >
      <Icon name="database" :size="16" />
      <div>
        <strong>上次校验的基准数据不匹配</strong>
        <p>此模型需要训练时使用的输入特征。请切换到包含这些字段的基准数据后重新校验。</p>
        <details>
          <summary>查看缺少的输入字段</summary>
          <code>{{ missingModelInputs(detail).join('、') }}</code>
        </details>
        <button
          class="link-button model-baseline-link"
          :disabled="!!validating"
          @click="openBaselineSelection(detail, $event)"
        >
          选择匹配的基准数据
          <Icon name="arrow" :size="12" />
        </button>
      </div>
    </div>
    <div v-else-if="detail.lastValidation?.error" class="error-box">
      {{ detail.lastValidation.error }}
    </div>
    <p v-if="detail.kind === 'adapter'" class="small muted mono mt-12 model-path">
      {{ detail.path }}
    </p>
    <p v-if="detail.filename" class="small muted mono mt-12 model-path">{{ detail.filename }}</p>
  </Modal>
  <Modal v-if="baselineModel" title="配置基准数据" :origin="modalOrigin" @close="baselineModel = null">
    <div class="form-field">
      <label for="validation-baseline">基准数据集</label>
      <select id="validation-baseline" v-model="baselineId">
        <option value="" disabled>请选择基准数据</option>
        <option v-for="item in referenceDatasets" :key="item.id" :value="item.id">
          {{ item.name }}
        </option>
      </select>
      <small>确认后将用所选基准重新校验「{{ baselineModel.name }}」。</small>
    </div>
    <template #footer>
      <button class="btn" @click="baselineModel = null">取消</button>
      <button class="btn primary" :disabled="!baselineId || !!validating" @click="confirmBaseline">
        完成配置并校验
      </button>
    </template>
  </Modal>
  <Modal
    v-if="templateStep"
    :key="templateStep"
    :title="templateStep === 'choose' ? '下载适配器模板' : '下载后请修改模型文件名'"
    :origin="modalOrigin"
    @close="templateStep = null"
  >
    <fieldset v-if="templateStep === 'choose'" class="template-options">
      <legend>你的模型是否支持概率预测？</legend>
      <label class="template-option" :class="{ selected: !supportsProbability }">
        <input
          v-model="supportsProbability"
          type="radio"
          name="template-probability"
          :value="false"
        />
        <span>
          <strong>仅类别预测</strong>
          <small>
            模型只输出类别，或暂不需要概率。模板只包含 predict(X)，不调用概率接口；AUC / ROC
            和概率分布不可用。
          </small>
          <code>model_adapter.py</code>
        </span>
      </label>
      <label class="template-option" :class="{ selected: supportsProbability }">
        <input
          v-model="supportsProbability"
          type="radio"
          name="template-probability"
          :value="true"
        />
        <span>
          <strong>支持概率预测</strong>
          <small>
            模型可输出概率。模板包含 predict(X) 和
            predict_proba(X)，可分析概率分布；有有效真实标签时可计算 AUC / ROC。
          </small>
          <code>model_adapter_proba.py</code>
        </span>
      </label>
    </fieldset>
    <div v-if="templateStep === 'choose'" class="info-strip mt-16">
      <Icon name="info" :size="14" />
      <span>
        请按模型实际能力选择。模板不能给模型增加概率预测能力，下载后仍需配置模型文件、输入字段和训练时的预处理。
      </span>
    </div>
    <ol v-else class="adapter-steps">
      <li>
        <p data-modal-initial-focus tabindex="-1">
          下载后，将适配器和模型文件放在同一目录。模板以 joblib / scikit-learn 为例，其他框架需修改加载和预测代码。
        </p>
      </li>
      <li>
        使用 <code>Path(__file__).parent</code> 定位模型文件，将 <code>model.joblib</code>
        改为实际模型文件名（含扩展名）。
      </li>
      <li>
        在适配器中加载模型并实现 <code>predict(X)</code>。选择概率模板时，模板还会包含
        <code>predict_proba(X)</code>。
      </li>
      <li>在「接入模型」中填写适配器的绝对路径，并用基准数据校验输出。</li>
    </ol>
    <template v-if="templateStep === 'reminder'">
      <pre class="code-block mt-16">
from pathlib import Path
from joblib import load

model = load(Path(__file__).parent / "model.joblib")

def predict(X):
    return model.predict(X)</pre>
      <p class="small muted mt-12">
        内置模型使用独立训练集训练，预处理与权重固定，实验中不重新训练。
      </p>
    </template>
    <template #footer>
      <template v-if="templateStep === 'choose'">
        <button class="btn" @click="templateStep = null">取消</button>
        <button ref="templateNextButton" class="btn primary" @click="showTemplateReminder">
          <Icon name="download" :size="14" />
          下载模板
        </button>
      </template>
      <template v-else>
        <button class="btn" @click="returnToTemplateChoice">返回选择</button>
        <button class="btn primary" @click="downloadTemplate">
          <Icon name="download" :size="14" />
          继续下载
        </button>
      </template>
    </template>
  </Modal>
  <Modal
    v-if="adding"
    :title="online ? '接入模型' : '接入本地模型'"
    :origin="modalOrigin"
    @close="!saving && (adding = false)"
  >
    <form id="adapter-form" @submit.prevent="add">
      <div class="grid two">
        <div v-if="canUploadJoblib" class="form-field span-all">
          <label for="model-source">接入方式</label>
          <select id="model-source" v-model="source" :disabled="saving">
            <option value="joblib">scikit-learn 模型文件（.joblib）</option>
            <option value="onnx">表格二分类模型（.onnx）</option>
            <option v-if="!online" value="adapter">Python 适配器（.py）</option>
          </select>
        </div>
        <div class="form-field">
          <label for="adapter-name">模型名称</label>
          <input
            id="adapter-name"
            v-model="form.name"
            required
            maxlength="80"
            placeholder="例如 CustomerChurn"
          />
        </div>
        <div class="form-field">
          <label for="adapter-version">模型版本</label>
          <input id="adapter-version" v-model="form.version" required maxlength="30" />
        </div>
        <div v-if="source !== 'adapter'" :key="source" class="form-field span-all">
          <label for="model-file">模型文件</label>
          <input
            id="model-file"
            type="file"
            :accept="'.' + source"
            required
            @change="chooseModelFile"
          />
          <small>{{ source === 'onnx' ? '上传单个 .onnx 文件，权重须包含在文件中，最大 32 MB。' : '工作台会保存一份本地副本，并在校验时按需准备对应版本的运行环境。' }}</small>
        </div>
        <div v-if="source === 'adapter'" class="form-field span-all">
          <label for="adapter-path">适配器绝对路径（运行服务的机器）</label>
          <input
            id="adapter-path"
            v-model="form.path"
            required
            placeholder="C:\models\model_adapter.py"
          />
          <small>不会上传模型权重；服务会从此路径加载你的 Python 适配器。</small>
        </div>
        <div class="form-field">
          <label for="positive-class">正类值</label>
          <input
            id="positive-class"
            v-model="form.positive_class"
            required
            placeholder="1 或 yes"
          />
        </div>
        <div class="form-field">
          <label for="negative-class">负类值</label>
          <input id="negative-class" v-model="form.negative_class" required placeholder="0 或 no" />
        </div>
      </div>
      <label v-if="source !== 'onnx'" class="checkbox-row mt-20">
        <input v-model="form.consent" type="checkbox" />
        <span>
          我信任这个{{ source === 'joblib' ? '模型文件' : '适配器' }}，允许工作台在本机加载并执行。
        </span>
      </label>
      <div v-if="error" class="error-box" role="alert">{{ error }}</div>
    </form>
    <template #footer>
      <button class="btn" :disabled="saving" @click="adding = false">取消</button>
      <button class="btn primary" form="adapter-form" type="submit" :disabled="!canSave || saving">
        <Icon :name="saving ? 'loader' : 'plus'" :class="{ spin: saving }" :size="13" />
        {{ source === 'onnx' ? '上传并配置' : source === 'joblib' ? '保存模型' : '保存适配器' }}
      </button>
    </template>
  </Modal>
  <Modal v-if="mappingModel && mappingDraft" title="配置 ONNX 输入和输出" :origin="modalOrigin" @close="!saving && (mappingModel = null)">
    <form id="onnx-mapping-form" @submit.prevent="saveMapping">
      <div class="form-field">
        <label for="onnx-baseline">用于映射和校验的基准数据</label>
        <select id="onnx-baseline" v-model="mappingDatasetId" required>
          <option value="">请选择基准数据</option>
          <option v-for="entry in referenceDatasets" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
        </select>
      </div>
      <p class="small muted mt-12">按模型训练时的列顺序选择字段。同一套映射会用于待检测数据。</p>
      <div v-for="input in mappingModel.onnx?.inputs" :key="input.name" class="mt-12">
        <p><strong>{{ input.name }}</strong> <span class="small muted">{{ input.type }}</span></p>
        <label v-for="(_, index) in mappingDraft.inputs[input.name]" :key="index" class="form-field mt-12">
          <span>{{ input.name }} · 第 {{ index + 1 }} 列</span>
          <select v-model="mappingDraft.inputs[input.name][index]" required>
            <option value="">请选择 CSV 字段</option>
            <option v-for="field in mappingFields" :key="field.name" :value="field.name">{{ field.name }}</option>
          </select>
        </label>
      </div>
      <details v-if="fillFields.length" class="mt-12">
        <summary>配置缺失值填补（可选）</summary>
        <p class="small muted mt-12">请使用训练时采用的固定值。留空时由模型处理，字段漂移统计仍使用原始值。</p>
        <label v-for="field in fillFields" :key="field" class="form-field mt-12">
          <span>{{ field }} 的固定填充值</span>
          <input v-model="mappingDraft.fill[field]" maxlength="512" placeholder="例如 0 或 unknown" />
        </label>
      </details>
      <div class="grid two mt-12">
        <label class="form-field">
          <span>类别输出</span>
          <select v-model="mappingDraft.class_output" required>
            <option v-for="item in mappingModel.onnx?.outputs.filter((entry) => entry.kind === 'class')" :key="item.name" :value="item.name">{{ item.name }}</option>
          </select>
        </label>
        <label class="form-field">
          <span>正类概率输出（可选）</span>
          <select v-model="mappingDraft.probability_output" @change="mappingDraft.probability_column = null">
            <option :value="null">仅使用预测类别</option>
            <option v-for="item in mappingModel.onnx?.outputs.filter((entry) => entry.kind !== 'class')" :key="item.name" :value="item.name">{{ item.name }}</option>
          </select>
        </label>
      </div>
      <label v-if="matrixOutput" class="form-field mt-12">
        <span>正类概率所在列</span>
        <select v-model="mappingDraft.probability_column" required>
          <option :value="null">按模型导出时的类别顺序选择</option>
          <option :value="0">第 1 列</option>
          <option :value="1">第 2 列</option>
        </select>
      </label>
      <p v-if="error" class="error-box" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button class="btn" :disabled="saving" @click="mappingModel = null">取消</button>
      <button class="btn primary" form="onnx-mapping-form" type="submit" :disabled="!mappingReady || saving">保存并校验输出</button>
    </template>
  </Modal>
  <Modal v-if="deleting" title="移除模型登记" confirmation="trash" :origin="modalOrigin" @close="deleting = ''">
    <p>
      {{
        store.models.find((model) => model.id === deleting)?.kind === 'joblib'
          ? '移除模型登记及工作台保存的模型副本。原始文件和历史结果会保留。'
          : '只删除工作台中的模型登记，适配器和模型文件会保留。'
      }}
    </p>
    <template #footer>
      <button class="btn" data-modal-initial-focus @click="deleting = ''">取消</button>
      <button class="btn primary" @click="remove">确认移除</button>
    </template>
  </Modal>
</template>

<style scoped>
.model-baseline-guidance {
  align-items: flex-start;
}
.model-baseline-guidance strong {
  color: var(--ink);
}
.model-baseline-guidance p {
  margin-top: 3px;
}
.model-baseline-guidance details {
  margin-top: 8px;
}
.model-baseline-guidance summary {
  width: fit-content;
  cursor: pointer;
  color: var(--text);
}
.model-baseline-guidance code {
  display: block;
  margin-top: 5px;
  overflow-wrap: anywhere;
  color: var(--text);
}
.model-baseline-link {
  margin-top: 9px;
  color: var(--ink);
  font-weight: 600;
}
</style>

<style scoped>
.model-stats {
  gap: 7px 12px;
  flex-wrap: wrap;
}
.model-stats > div {
  min-width: 0;
  overflow-wrap: anywhere;
}
.model-path {
  overflow-wrap: anywhere;
}
.template-options {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
}
.template-options legend {
  margin-bottom: 14px;
  font-weight: 600;
}
.template-option {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 16px;
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--raised);
  cursor: pointer;
}
.template-option.selected {
  border-color: var(--primary);
  background: var(--primary-soft);
}
.template-option input {
  margin-top: 4px;
  accent-color: var(--primary);
  flex-shrink: 0;
}
.template-option span {
  min-width: 0;
}
.template-option strong,
.template-option small,
.template-option code {
  display: block;
}
.template-option small {
  margin: 7px 0;
  color: var(--muted);
  line-height: 1.7;
}
.template-option code {
  overflow-wrap: anywhere;
  font-size: 11px;
}
</style>
