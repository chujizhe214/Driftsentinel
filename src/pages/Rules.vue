<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { defaultRules, guest, store, saveRules, notify } from '../store'
import { download, number, percent } from '../api'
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
    step: 0.01,
  },
]
function useDefaults() {
  const { warning, critical, pvalue, missing } = defaultRules
  Object.assign(draft, { warning, critical, pvalue, missing })
}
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
      <p>保存离线实验的告警规则，生成后续线上监控可用的配置。</p>
    </div>
    <div class="header-actions">
      <button
        class="btn"
        :disabled="!store.current?.result"
        @click="
          store.current && download(`/api/experiments/${store.current.id}/export?format=yaml`)
        "
      >
        <Icon name="download" :size="14" />
        导出 YAML
      </button>
      <RouterLink
        v-if="guest"
        :to="{ path: '/login', query: { next: '/rules' } }"
        class="btn primary"
      >
        登录后保存规则
      </RouterLink>
      <button v-else class="btn primary" :disabled="busy || !dirty" @click="save">
        <Icon :name="busy ? 'loader' : 'check'" :class="{ spin: busy }" :size="14" />
        保存规则
      </button>
    </div>
  </div>
  <div class="info-strip blue mb-20">
    <Icon name="info" />
    <span>
      此处配置的是离线压力测试与未来监控规则，第一版不持续接收生产流量。保存后的规则用于新实验及配置导出，历史实验仍保留原有的检测结论。
    </span>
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
      <form class="panel-body" @submit.prevent="save">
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
        <button
          v-if="!guest"
          class="btn primary full mt-20"
          type="submit"
          :disabled="busy || !dirty"
        >
          保存监控规则
        </button>
      </form>
    </section>
    <div class="stack">
      <section class="panel">
        <header class="panel-head">
          <h2>当前生效规则</h2>
        </header>
        <div class="panel-body">
          <div class="kv">
            <span>PSI 预警 / 严重</span>
            <strong class="mono">
              {{ number(store.rules.warning, 2) }} / {{ number(store.rules.critical, 2) }}
            </strong>
          </div>
          <div class="kv">
            <span>KS / 卡方</span>
            <strong class="mono">BH p &lt; {{ store.rules.pvalue }}</strong>
          </div>
          <div class="kv">
            <span>默认缺失率上限</span>
            <strong>{{ percent(store.rules.missing) }}</strong>
          </div>
          <div class="kv">
            <span>预测正类比例变化</span>
            <strong>{{ (store.rules.prediction_change * 100).toFixed(1) }}pp</strong>
          </div>
          <div class="kv">
            <span>F1 影响标准</span>
            <strong>{{ (store.rules.impact * 100).toFixed(1) }}pp</strong>
          </div>
          <div class="kv">
            <span>监控窗口 / 最小样本</span>
            <strong>{{ store.rules.window }} / {{ store.rules.min_samples }}</strong>
          </div>
        </div>
      </section>
      <section class="panel">
        <header class="panel-head"><h2>数据监控默认值</h2></header>
        <div class="panel-body">
          <p class="small muted">
            从 PSI ≥ {{ number(defaultRules.warning, 2) }}（严重 ≥
            {{ number(defaultRules.critical, 2) }}）、 BH p &lt; {{ defaultRules.pvalue }}、缺失率
            &gt; {{ percent(defaultRules.missing, 0) }} 开始监控数据。 有真实标签时，F1
            下降告警按单独的影响标准触发。
          </p>
          <button v-if="!guest" type="button" class="btn subtle mt-16" @click="useDefaults">
            填入数据监控默认值
          </button>
        </div>
      </section>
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
        <header class="panel-head"><h2>单字段 PSI 性能预警规则</h2></header>
        <div class="panel-body">
          <div v-for="(entry, i) in draft.psi_performance" :key="i" class="kv">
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
      <section class="panel">
        <header class="panel-head"><h2>为你的模型校准阈值</h2></header>
        <div class="panel-body">
          <p class="small muted">
            用带标签的真实批次或压力测试选阈并复测。通过复测的候选会显示检出和告警表现，可手动采用。
          </p>
          <RouterLink :to="{ path: '/', query: { tab: 'calibration' } }" class="btn subtle mt-16">
            <Icon name="target" :size="14" />
            前往阈值校准
            <Icon name="arrow" :size="13" />
          </RouterLink>
        </div>
      </section>
    </div>
  </div>
</template>
