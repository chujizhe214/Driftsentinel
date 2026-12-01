<script setup lang="ts">
import { computed, nextTick, reactive, ref } from 'vue'
import { api, post, date, download } from '../api'
import { store, dataset, notify } from '../store'
import type { Model } from '../types'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
const adding = ref(false),
  saving = ref(false),
  error = ref(''),
  validating = ref(''),
  deleting = ref('')
const templateStep = ref<'choose' | 'reminder' | null>(null)
const supportsProbability = ref(false)
const templateReminder = ref<HTMLParagraphElement>()
const templateNextButton = ref<HTMLButtonElement>()
const detailId = ref('')
const detail = computed(() => store.models.find((model) => model.id === detailId.value))
const sources = { builtin: '内置可复现模型', adapter: '本地 Python 适配器', joblib: '本地模型文件' }
async function showTemplateReminder() {
  templateStep.value = 'reminder'
  await nextTick()
  templateReminder.value?.focus()
}
async function returnToTemplateChoice() {
  templateStep.value = 'choose'
  await nextTick()
  templateNextButton.value?.focus()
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
const source = ref<'joblib' | 'adapter'>('joblib')
const modelFile = ref<File>()
const canSave = computed(
  () =>
    form.name.trim() &&
    (source.value === 'joblib' ? modelFile.value : form.path.trim()) &&
    form.version.trim() &&
    form.consent &&
    form.positive_class !== form.negative_class,
)
function openAdd() {
  modelFile.value = undefined
  adding.value = true
  error.value = ''
}
function chooseModelFile(event: Event) {
  modelFile.value = (event.target as HTMLInputElement).files?.[0]
  if (modelFile.value && !form.name.trim())
    form.name = modelFile.value.name.replace(/\.joblib$/i, '').slice(0, 80)
}
function useModel(id: string) {
  store.activeModelId = id
  notify('已选择模型，请返回工作台运行实验')
}
async function add() {
  saving.value = true
  error.value = ''
  try {
    let item: Model
    if (source.value === 'joblib' && modelFile.value) {
      const { name, version, positive_class, negative_class, consent } = form
      const body = new FormData()
      body.append('file', modelFile.value)
      body.append(
        'metadata',
        JSON.stringify({ name, version, positive_class, negative_class, consent }),
      )
      item = await api<Model>('/models/joblib', { method: 'POST', body })
    } else {
      item = await post<Model>('/models', form)
    }
    store.models.unshift(item)
    store.activeModelId = item.id
    adding.value = false
    notify('模型已登记，请用基准数据校验输出')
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
async function validate(model: Model) {
  validating.value = model.id
  try {
    const item = await post<Model>(`/models/${model.id}/validate`, {
      dataset_id: store.activeDatasetId,
    })
    store.models = store.models.map((m) => (m.id === item.id ? item : m))
    notify('模型校验通过：输出形状、类别和概率均有效', 'success')
  } catch (e) {
    notify(e instanceof Error ? e.message : String(e), true)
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
      <p>使用内置分类模型，或接入本地 scikit-learn 模型文件及 Python 适配器。</p>
    </div>
    <div class="header-actions">
      <button class="btn" @click="templateStep = 'choose'">
        <Icon name="download" :size="14" />
        适配器模板
      </button>
      <button class="btn primary" @click="openAdd">
        <Icon name="plus" :size="14" />
        接入模型
      </button>
    </div>
  </div>
  <div class="info-strip mb-20">
    <Icon name="info" />
    <span>
      第一版支持表格二分类。
      <code>predict(X)</code>
      返回一维类别数组；可选
      <code>predict_proba(X)</code>
      返回正类概率或两列概率（第二列为正类）。当前校验数据为
      <strong>{{ dataset?.name }}</strong>
      。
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
            @click="detailId = m.id"
          >
            <Icon name="info" :size="14" />
          </button>
          <button
            v-if="m.kind !== 'builtin'"
            type="button"
            class="icon-btn"
            :title="'删除 ' + m.name"
            :aria-label="'删除 ' + m.name"
            @click="deleting = m.id"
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
                    ? 'predict_proba 可用'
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
        <button class="btn sm" :disabled="!!validating" @click="validate(m)">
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
        正在检查兼容性并校验输出。首次准备环境可能需要几分钟。
      </p>
      <button
        v-else-if="m.lastValidation?.error"
        class="link-button mt-12"
        @click="detailId = m.id"
      >
        查看校验失败原因
      </button>
    </section>
  </div>
  <section class="panel mt-20">
    <header class="panel-head">
      <h2>准备一个模型适配器</h2>
      <span class="tag gray">本地执行</span>
    </header>
    <div class="panel-body grid two">
      <div>
        <ol class="adapter-steps">
          <li>下载模板时选择模型是否支持概率预测，将文件放到你的模型文件旁。</li>
          <li>
            在适配器中加载模型，提供
            <code>predict(X)</code>
            。
          </li>
          <li>
            使用
            <code>Path(__file__).parent</code>
            解析模型路径。
          </li>
          <li>填写 Python 文件绝对路径，并用基准数据校验输出。</li>
        </ol>
        <p class="small muted mt-16">
          内置模型使用在独立训练集上训练的逻辑回归，预处理与权重固定，实验中不重新训练。
        </p>
        <p class="small muted mt-12">
          模板以 joblib / scikit-learn
          为例。其他框架需修改加载和预测代码；有概率接口时选择“支持概率预测”，下载文件会额外包含
          predict_proba(X)。
        </p>
      </div>
      <pre class="code-block">
from pathlib import Path
from joblib import load

model = load(Path(__file__).parent / "model.joblib")

def predict(X):
    return model.predict(X)</pre>
    </div>
  </section>
  <Modal v-if="detail" :title="detail.name + ' · 模型详情'" @close="detailId = ''">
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
    <div v-if="detail.lastValidation?.error" class="error-box">
      {{ detail.lastValidation.error }}
    </div>
    <p v-if="detail.kind === 'adapter'" class="small muted mono mt-12 model-path">
      {{ detail.path }}
    </p>
    <p v-if="detail.filename" class="small muted mono mt-12 model-path">{{ detail.filename }}</p>
  </Modal>
  <Modal
    v-if="templateStep"
    :title="templateStep === 'choose' ? '下载适配器模板' : '下载后请修改模型文件名'"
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
    <template v-else>
      <p ref="templateReminder" tabindex="-1">
        下载后，将适配器和模型文件放在同一目录。打开适配器，把加载代码中的
        <code>model.joblib</code>
        改为实际模型文件名（含扩展名）。
      </p>
      <p class="muted mt-12">保存后，在「接入模型」中填写适配器的绝对路径。</p>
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
  <Modal v-if="adding" title="接入本地模型" @close="!saving && (adding = false)">
    <form id="adapter-form" @submit.prevent="add">
      <div class="grid two">
        <div class="form-field span-all">
          <label for="model-source">接入方式</label>
          <select id="model-source" v-model="source" :disabled="saving">
            <option value="joblib">scikit-learn 模型文件（.joblib）</option>
            <option value="adapter">Python 适配器（.py）</option>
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
        <div v-show="source === 'joblib'" class="form-field span-all">
          <label for="model-file">模型文件</label>
          <input
            id="model-file"
            type="file"
            accept=".joblib"
            :required="source === 'joblib'"
            @change="chooseModelFile"
          />
          <small>工作台会保存一份本地副本，并在校验时按需准备对应版本的运行环境。</small>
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
      <label class="checkbox-row mt-20">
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
        {{ source === 'joblib' ? '保存模型' : '保存适配器' }}
      </button>
    </template>
  </Modal>
  <Modal v-if="deleting" title="移除模型登记" @close="deleting = ''">
    <p class="muted">
      {{
        store.models.find((model) => model.id === deleting)?.kind === 'joblib'
          ? '移除模型登记及工作台保存的模型副本。原始文件和历史结果会保留。'
          : '只删除工作台中的模型登记，适配器和模型文件会保留。'
      }}
    </p>
    <template #footer>
      <button class="btn" @click="deleting = ''">取消</button>
      <button class="btn danger" @click="remove">确认移除</button>
    </template>
  </Modal>
</template>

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
