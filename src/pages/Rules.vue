<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { guest, store, saveRules, notify } from '../store'
import { download, percent } from '../api'
import Icon from '../components/Icon.vue'
const draft = reactive({ ...store.rules })
watch(
  () => store.rules,
  (r) => Object.assign(draft, { field_missing: undefined, psi_performance: undefined }, r),
  { deep: true },
)
const busy = ref(false),
  error = ref('')
const dirty = computed(() => JSON.stringify(draft) !== JSON.stringify(store.rules))
const fields = [
  {
    key: 'warning' as const,
    label: 'PSI 预警阈值',
    desc: '字段 PSI 达到此值时标记“关注”。',
    min: 0.01,
    max: 5,
    step: 0.01,
  },
  {
    key: 'critical' as const,
    label: 'PSI 严重阈值',
    desc: '应高于预警阈值，用于标记较大分布变化。',
    min: 0.02,
    max: 10,
    step: 0.01,
  },
  {
    key: 'pvalue' as const,
    label: 'BH 校正后 p 值阈值',
    desc: '对本次检测中的检验 p 值做 Benjamini–Hochberg 校正。字段的校正后 p 值低于此阈值时标记“关注”。',
    min: 0.001,
    max: 0.5,
    step: 0.001,
  },
  {
    key: 'missing' as const,
    label: '默认缺失率告警阈值',
    desc: '没有专属规则的字段，缺失率超过此比例时触发告警。',
    min: 0,
    max: 1,
    step: 0.01,
  },
  {
    key: 'prediction_change' as const,
    label: '预测正类比例变化',
    desc: '正类比例绝对变化上限，0.15 表示 15pp。',
    min: 0,
    max: 1,
    step: 0.01,
  },
  {
    key: 'impact' as const,
    label: 'F1 下降影响标准',
    desc: 'F1 升降达到此值都提示。下降达到此值才触发告警，并作为阈值校准的依据。',
    min: 0.001,
    max: 1,
    step: 0.001,
  },
]
async function save() {
  if (guest.value) return
  busy.value = true
  error.value = ''
  try {
    await saveRules({ ...draft })
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
    notify(error.value, true)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="page-header">
    <div>
      <p class="eyebrow">MONITORING CONFIGURATION</p>
      <h1>监控规则</h1>
      <p>新实验默认使用已保存规则。导出时可选择实验原始规则或工作区规则。</p>
    </div>
    <div class="header-actions" role="group" aria-label="规则操作">
      <button
        class="header-tool"
        :disabled="!store.current?.result"
        @click="
          store.current && download(`/api/experiments/${store.current.id}/export?source=workspace&format=yaml`)
        "
      >
          <Icon name="download" />
        导出已保存规则 YAML
      </button>
      <RouterLink
        v-if="guest"
        :to="{ path: '/login', query: { next: '/rules' } }"
          class="header-primary"
      >
          <Icon name="login" />登录后保存规则
      </RouterLink>
        <button v-else class="header-primary" :disabled="busy || !dirty" form="rules-form" type="submit">
          <Icon :name="busy ? 'loader' : 'check'" :class="{ spin: busy }" />
        保存规则
      </button>
    </div>
  </div>
  <div v-if="error" class="error-box mb-20" role="alert">{{ error }}</div>
  <div class="grid two">
    <section class="panel">
      <header class="panel-head">
        <h2>检测与告警阈值</h2>
        <span class="tag" :class="dirty ? 'amber' : 'green'">
          {{ dirty ? '有未保存修改' : '已保存' }}
        </span>
      </header>
      <form id="rules-form" class="panel-body" @submit.prevent="save">
        <div class="grid two">
          <div v-for="f in fields" :key="f.key" class="form-field">
            <label :for="'rule-' + f.key">{{ f.label }}</label>
            <input
              :id="'rule-' + f.key"
              v-model.number="draft[f.key]"
              type="number"
              :min="f.min"
              :max="f.max"
              :step="f.step"
              required
            />
            <small>{{ f.desc }}</small>
          </div>
        </div>
        <div class="grid two mt-20">
          <div class="form-field">
            <label for="window">监控窗口</label>
            <select id="window" v-model="draft.window">
              <option value="15m">15 分钟</option>
              <option value="1h">1 小时</option>
              <option value="6h">6 小时</option>
              <option value="24h">24 小时</option>
            </select>
          </div>
          <div class="form-field">
            <label for="minimum-samples">最小窗口样本数</label>
            <input
              id="minimum-samples"
              v-model.number="draft.min_samples"
              type="number"
              min="10"
              max="100000"
              required
            />
          </div>
        </div>
      </form>
    </section>
    <div v-if="draft.field_missing?.length || draft.psi_performance?.length" class="stack">
      <section v-if="draft.field_missing?.length" class="panel">
        <header class="panel-head"><h2>字段缺失率规则</h2></header>
        <div class="panel-body">
          <div v-for="(entry, i) in draft.field_missing" :key="i" class="kv">
            <span>
              <strong>{{ entry.field }}</strong>
              <br />
              {{
                store.datasets.find((dataset) => dataset.id === entry.dataset_id)?.name ||
                entry.dataset_id
              }}
              ·
              {{
                store.models.find((model) => model.id === entry.model_id)?.name || entry.model_id
              }}
            </span>
            <strong>&gt; {{ percent(entry.threshold) }}</strong>
            <button
              v-if="!guest"
              type="button"
              class="btn subtle"
              @click="draft.field_missing = draft.field_missing?.filter((_, index) => index !== i)"
            >
              移除
            </button>
          </div>
        </div>
      </section>
      <section v-if="draft.psi_performance?.length" class="panel">
        <header class="panel-head"><h2>{{ draft.psi_performance.some(rule => rule.second_field) ? '字段' : '单字段' }} PSI 性能预警规则</h2></header>
        <div class="panel-body">
          <div v-for="(entry, i) in draft.psi_performance" :key="i" class="kv">
            <span>
              <strong>{{ entry.field }}<template v-if="entry.second_field"> 或 {{ entry.second_field }}</template></strong>
              <br />
              {{
                store.datasets.find((dataset) => dataset.id === entry.dataset_id)?.name ||
                entry.dataset_id
              }}
              ·
              {{
                store.models.find((model) => model.id === entry.model_id)?.name || entry.model_id
              }}
            </span>
            <strong>PSI ≥ {{ Number(entry.threshold.toPrecision(8)) }}</strong>
            <button
              v-if="!guest"
              type="button"
              class="btn subtle"
              @click="
                draft.psi_performance = draft.psi_performance?.filter((_, index) => index !== i)
              "
            >
              移除 PSI 性能预警
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
