<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import type { Experiment } from '../types'
import { number, download, date } from '../api'
import { chartPalette } from '../chartPalette'
import { experimentConclusion } from '../experimentConclusion'
import { notify, store } from '../store'
import Icon from './Icon.vue'
const props = defineProps<{ experiment: Experiment }>()
const reportId = useId()
const exportFormats = [
  { format: 'report', label: '实验报告（Markdown）' },
  { format: 'yaml', label: '监控配置（YAML）' },
  { format: 'json', label: '监控配置（JSON）' },
] as const
const exportOpen = ref(false)
const exportButton = ref<HTMLButtonElement>()
const source = ref('experiment')
const exportRules = computed(() => source.value === 'experiment' ? props.experiment.request.rules : store.rules)
const exportUrl = computed(() => `/api/experiments/${props.experiment.id}/export?source=${source.value}&format=`)
const format = ref('yaml')
const code = ref('')
const error = ref('')
const previewExpanded = ref(false)
const previewElement = ref<HTMLPreElement>()
const previewAtTop = ref(true)
const previewLimit = 12
const codeLines = computed(() => code.value.split('\n'))
const canExpandPreview = computed(() => codeLines.value.length > previewLimit)
const previewCollapsed = computed(() => canExpandPreview.value && !previewExpanded.value)
const comparing = computed(() => props.experiment.request.mode === 'compare')
const observed = computed(() => props.experiment.result!.scenarios[0]!)
const changed = computed(() => observed.value.fields.filter((f) => f.risk !== 'stable').length)
const affected = computed(() => props.experiment.result!.scenarios.filter((s) => s.impacted))
const driftOnly = computed(() =>
  props.experiment.result!.scenarios.filter(
    (s) => s.maxPsi >= props.experiment.request.rules.warning && s.impacted === false,
  ),
)
const conclusion = computed(() => experimentConclusion(props.experiment))
watch([exportUrl, format], () => {
  previewExpanded.value = false
  resetPreviewScroll()
})
watch(
  [exportUrl, format, () => JSON.stringify(store.rules)],
  async ([url, previewFormat], _, onCleanup) => {
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    error.value = ''
    code.value = ''
    try {
      const res = await fetch(url + previewFormat, { signal: controller.signal })
      if (!res.ok) throw new Error('读取配置失败')
      const content = await res.text()
      if (!controller.signal.aborted) code.value = content
    } catch (e) {
      if (!controller.signal.aborted) error.value = String(e)
    }
  },
  { immediate: true },
)
function closeExport() {
  if (!exportOpen.value) return
  exportOpen.value = false
  exportButton.value?.focus()
}
function closeExportOnBlur(event: FocusEvent) {
  if (!(event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) {
    exportOpen.value = false
  }
}
function downloadExport(exportFormat: (typeof exportFormats)[number]['format']) {
  closeExport()
  download(exportUrl.value + exportFormat)
}
function resetPreviewScroll() {
  if (previewElement.value) previewElement.value.scrollTop = 0
  previewAtTop.value = true
}
function togglePreview() {
  previewExpanded.value = !previewExpanded.value
  resetPreviewScroll()
}
async function copy() {
  try {
    await navigator.clipboard.writeText(code.value)
    notify('配置已复制')
  } catch {
    notify('无法复制，请从导出菜单下载配置', true)
  }
}
</script>
<template>
  <div class="stack">
    <section class="panel report-panel">
      <header class="panel-head">
        <div>
          <h2>实验报告</h2>
          <p>{{ experiment.name }} · {{ date(experiment.createdAt) }}</p>
          <p>配置来源 · {{ source === 'experiment' ? '实验运行时的规则' : '工作区当前规则' }}</p>
        </div>
        <div class="report-export" @focusout="closeExportOnBlur" @keydown.esc="closeExport">
          <button
            ref="exportButton"
            type="button"
            class="header-tool"
            :aria-expanded="exportOpen"
            :aria-controls="reportId + '-exports'"
            @click="exportOpen = !exportOpen"
          >
            导出
            <Icon name="chevron" :size="13" />
          </button>
          <div
            v-show="exportOpen"
            :id="reportId + '-exports'"
            class="report-export-options"
            role="group"
            aria-label="导出格式"
          >
            <button
              v-for="option in exportFormats"
              :key="option.format"
              type="button"
              @click="downloadExport(option.format)"
            >
              {{ option.label }}
            </button>
          </div>
        </div>
      </header>
      <div class="panel-body">
        <div class="grid four mb-20">
          <div class="report-stat">
            <strong :style="{ color: comparing ? undefined : chartPalette.f1 }">
              {{
                comparing
                  ? experiment.result!.rows.toLocaleString()
                  : number(experiment.result?.baseline?.metrics?.f1)
              }}
            </strong>
            <small>{{ comparing ? '基准样本' : '基准 F1' }}</small>
          </div>
          <div class="report-stat">
            <strong :style="{ color: comparing ? undefined : chartPalette.auc }">
              {{
                comparing
                  ? experiment.result!.currentRows?.toLocaleString()
                  : number(experiment.result?.baseline?.metrics?.auc)
              }}
            </strong>
            <small>{{ comparing ? '待检测样本' : '基准 AUC' }}</small>
          </div>
          <div class="report-stat">
            <strong :style="{ color: comparing ? 'var(--amber)' : 'var(--red)' }">
              {{ comparing ? changed : affected.length }} /
              {{ comparing ? experiment.result!.fields : experiment.result!.scenarios.length - 1 }}
            </strong>
            <small>{{ comparing ? '触发漂移规则的字段' : '触发 F1 下降告警的场景' }}</small>
          </div>
          <div class="report-stat">
            <strong :style="{ color: chartPalette.duration }">
              {{ experiment.result!.duration.toFixed(2) }}s
            </strong>
            <small>实验计算耗时</small>
          </div>
        </div>
        <div v-if="comparing && observed.f1Drop != null" class="verdict" :class="changed ? 'red' : 'green'">
          <h4>{{ changed ? '实际数据存在需要关注的分布变化' : '实际数据未超过当前漂移规则' }}</h4>
          <p>
            基准 {{ experiment.datasetName }} → 待检测 {{ experiment.currentDatasetName }}，{{
              changed
            }}
            个字段触发规则，最大 PSI
            <span :style="{ color: chartPalette.psi }">{{ number(observed.maxPsi) }}</span>
            。
          </p>
        </div>
        <div class="verdict" :class="conclusion.impacted ? 'red' : 'blue'">
          <h4>{{ conclusion.title }}</h4>
          <p>{{ conclusion.text }}。{{ conclusion.detail }}</p>
        </div>
        <div v-if="!comparing && driftOnly.length" class="verdict green">
          <h4>漂移显著不一定意味着性能下降</h4>
          <p>
            {{ driftOnly.length }} 个场景超过 PSI 阈值，但未达到 F1
            影响标准。应结合模型影响校准告警，避免只凭分布变化作性能结论。
          </p>
        </div>
        <p class="small muted mt-16">{{ experiment.result!.assumption }}</p>
      </div>
    </section>
    <div class="grid two">
      <section class="panel">
        <header class="panel-head">
          <h2>监控配置导出</h2>
          <span class="tag green">本地生成</span>
        </header>
        <div class="panel-body">
          <label class="form-field">配置规则来源
            <select v-model="source">
              <option value="experiment">实验运行时的规则</option>
              <option value="workspace">工作区当前规则</option>
            </select>
          </label>
          <p class="small muted">PSI 预警 {{ exportRules.warning }} · 严重 {{ exportRules.critical }} · F1 下降 {{ (exportRules.impact * 100).toFixed(2) }} 个百分点</p>
          <div class="kv">
            <span>监控字段</span>
            <strong>{{ experiment.result!.fields }} 个</strong>
          </div>
          <div class="kv">
            <span>监控窗口</span>
            <strong>{{ exportRules.window }}</strong>
          </div>
          <div class="info-strip mt-16">
            <Icon name="shield" />
            <span>
              配置仅包含模型标识、字段检测方法与规则，不包含原始样本或模型权重。预览与配置下载使用所选规则，实验报告始终保留原始结果。
            </span>
          </div>
          <div class="flex mt-16">
            <button type="button" class="btn" :disabled="!code" @click="copy">
              <Icon name="copy" />
              复制配置
            </button>
          </div>
          <RouterLink to="/rules" class="link-button mt-16">
            调整监控规则
            <Icon name="arrow" :size="13" />
          </RouterLink>
        </div>
      </section>
      <section class="panel">
        <header class="panel-head">
          <h2>配置预览</h2>
          <div class="pill-row">
            <button
              v-for="f in ['yaml', 'json']"
              :key="f"
              type="button"
              class="pill"
              :class="{ active: format === f }"
              :aria-pressed="format === f"
              @click="format = f"
            >
              {{ f.toUpperCase() }}
            </button>
          </div>
        </header>
        <div class="panel-body">
          <div v-if="error" class="error-box">{{ error }}</div>
          <template v-else>
            <div
              class="config-preview"
              :class="{
                'config-preview-collapsed': previewCollapsed,
                'config-preview-faded': previewCollapsed && previewAtTop,
              }"
            >
              <pre
                :id="reportId + '-preview'"
                ref="previewElement"
                class="code-block"
                tabindex="0"
                aria-label="配置预览内容"
                @scroll="previewAtTop = ($event.currentTarget as HTMLElement).scrollTop <= 1"
                >{{ code || '正在生成配置…' }}</pre>
            </div>
            <button
              v-if="canExpandPreview"
              type="button"
              class="link-button mt-12"
              :aria-expanded="previewExpanded"
              :aria-controls="reportId + '-preview'"
              @click="togglePreview"
            >
              {{ previewExpanded ? '收起' : `展开全部（${codeLines.length} 行）` }}
            </button>
          </template>
        </div>
      </section>
    </div>
  </div>
</template>
<style scoped>
.report-panel {
  overflow: visible;
}
.report-export {
  position: relative;
  flex-shrink: 0;
}
.report-export-options {
  position: absolute;
  z-index: 2;
  inset: calc(100% + 6px) 0 auto auto;
  width: max-content;
  padding: 4px;
  border: 1px solid var(--control-line);
  border-radius: 6px;
  background: var(--raised);
  box-shadow: 0 8px 20px #0006;
}
.report-export-options button {
  display: block;
  width: 100%;
  padding: 8px 12px;
  text-align: left;
  color: var(--text);
  background: transparent;
  border: 0;
  border-radius: 4px;
}
.report-export-options button:hover,
.report-export-options button:focus-visible {
  color: var(--ink);
  background: var(--hover);
}
.config-preview {
  position: relative;
}
.config-preview .code-block {
  max-height: none;
}
.config-preview-collapsed .code-block {
  box-sizing: content-box;
  max-height: calc(v-bind(previewLimit) * 1lh);
  overscroll-behavior-y: contain;
}
.config-preview .code-block:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
}
.config-preview-faded::after {
  content: '';
  position: absolute;
  inset: auto 1px 1px;
  height: 3rem;
  border-radius: 0 0 5px 5px;
  background: linear-gradient(transparent, var(--field));
  pointer-events: none;
}
</style>
