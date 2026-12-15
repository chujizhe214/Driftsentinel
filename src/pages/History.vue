<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import type { ChartConfiguration } from 'chart.js'
import { guest, online, store, openExperiment, refreshExperiments, notify, run } from '../store'
import { api, date, download } from '../api'
import { chartPalette } from '../chartPalette'
import type { Experiment } from '../types'
import Chart from '../components/Chart.vue'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import { captureModalOrigin, type ModalOrigin } from '../modalOrigin'
const router = useRouter()
const search = ref(''),
  status = ref('all'),
  page = ref(1),
  deleting = ref(''),
  opening = ref(''),
  refreshing = ref(false),
  trendExpanded = ref(false)
const modalOrigin = shallowRef<ModalOrigin>()
function openDelete(id: string, event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  deleting.value = id
}
const labels: Record<string, string> = {
  completed: '已完成',
  running: '运行中',
  queued: '准备中',
  failed: '失败',
  cancelled: '已取消',
}
const filtered = computed(() =>
  store.experiments.filter(
    (e) =>
      (status.value === 'all' || e.status === status.value) &&
      (e.name + e.datasetName + (e.currentDatasetName || '') + e.modelName)
        .toLowerCase()
        .includes(search.value.toLowerCase()),
  ),
)
const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / 10)))
const rows = computed(() =>
  filtered.value.slice(
    (Math.min(page.value, pages.value) - 1) * 10,
    Math.min(page.value, pages.value) * 10,
  ),
)
const trendModes = [
  { id: 'stress', label: '模拟压力测试', metric: '受影响场景数', color: chartPalette.f1 },
  { id: 'compare', label: '实际数据对比', metric: '需关注字段数', color: chartPalette.psi },
] as const
const trendMode = ref<'stress' | 'compare'>(
  store.experiments.find((e) => e.status === 'completed')?.request.mode ?? 'stress',
)
const trendMetric = computed(() => trendModes.find(({ id }) => id === trendMode.value)!)
const trendEntries = computed(() =>
  filtered.value
    .filter(
      (e) =>
        e.status === 'completed' && e.summary && (e.request.mode ?? 'stress') === trendMode.value,
    )
    .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt))
    .slice(0, 5)
    .reverse(),
)
const trendSelection = ref('')
watch(
  trendEntries,
  (entries) => {
    if (!entries.some((e) => e.id === trendSelection.value))
      trendSelection.value = entries.at(-1)?.id ?? ''
  },
  { immediate: true },
)
const trendConfig = computed<ChartConfiguration<'line'>>(() => ({
  type: 'line',
  data: {
    labels: trendEntries.value.map((e) =>
      new Date(e.createdAt).toLocaleString('zh-CN', {
        month: 'numeric',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }),
    ),
    datasets: [
      {
        label: trendMetric.value.metric,
        data: trendEntries.value.map(({ summary }) =>
          trendMode.value === 'compare' ? (summary?.driftFields ?? null) : summary!.impacted,
        ),
        borderColor: trendMetric.value.color,
        pointBackgroundColor: '#141417',
        pointBorderColor: trendMetric.value.color,
        pointBorderWidth: 2,
        pointRadius: 4,
        pointHoverRadius: 6,
        pointHitRadius: 12,
        borderWidth: 2,
        tension: 0,
      },
    ],
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: 'nearest', intersect: true },
    layout: { padding: { top: 8, right: 7, bottom: 6, left: 7 } },
    plugins: { legend: { display: false } },
    scales: {
      x: {
        grid: { display: false },
        ticks: { color: chartPalette.lineText, maxTicksLimit: 8, maxRotation: 0 },
      },
      y: {
        beginAtZero: true,
        suggestedMax: 1,
        grid: { color: chartPalette.lineGrid },
        ticks: { color: chartPalette.lineText, precision: 0 },
      },
    },
  },
}))
function openTrendPoint(index: number) {
  const entry = trendEntries.value[index]
  if (entry) {
    trendSelection.value = entry.id
    void open(entry, 'report')
  }
}
function openSelectedReport() {
  const entry = trendEntries.value.find((e) => e.id === trendSelection.value)
  if (entry) void open(entry, 'report')
}
async function open(e: Experiment, tab = e.status === 'completed' ? 'results' : 'config') {
  if (opening.value) return
  opening.value = e.id
  try {
    await openExperiment(e.id)
    await router.push({
      path: '/',
      query: { tab },
    })
  } catch (err) {
    notify(String(err), true)
  } finally {
    opening.value = ''
  }
}
async function rerun(e: Experiment) {
  if (store.running) {
    notify('请等待当前实验完成', true)
    return
  }
  const p = e.request
  if (
    !store.datasets.some((d) => d.id === p.dataset_id) ||
    (p.mode === 'compare' && !store.datasets.some((d) => d.id === p.current_dataset_id)) ||
    (p.model_id && !store.models.some((m) => m.id === p.model_id))
  ) {
    notify('此实验的数据集或模型已删除，无法复现', true)
    return
  }
  store.activeDatasetId = p.dataset_id
  store.mode = p.mode || 'stress'
  store.currentDatasetId = p.current_dataset_id || ''
  store.currentLabel = p.current_label || null
  store.importedPredictions = p.predictions || null
  store.activeModelId = p.model_id
  store.scenarios = JSON.parse(JSON.stringify(p.scenarios))
  store.seed = p.seed
  store.samples = p.samples || 1000
  store.sweep = p.sweep
  store.combine = p.combine ?? false
  store.experimentName = ''
  await router.push('/')
  await run({ ...p, name: `${e.name.slice(0, 95)} · 复现` })
}
async function refresh() {
  refreshing.value = true
  try {
    await refreshExperiments()
  } catch (e) {
    notify(String(e), true)
  } finally {
    refreshing.value = false
  }
}
async function remove() {
  try {
    await api(`/experiments/${deleting.value}`, { method: 'DELETE' })
    if (store.currentId === deleting.value) {
      store.current = null
      store.currentId = ''
    }
    deleting.value = ''
    await refreshExperiments()
    notify('实验记录已删除')
  } catch (e) {
    notify(String(e), true)
  }
}
</script>
<template>
  <div class="page-header">
    <div>
      <p class="eyebrow">EXPERIMENT LOG</p>
      <h1>实验历史</h1>
      <p>保存模拟实验与实际检测的配置和结果，明确记录每次对比的基准与待检测数据。</p>
    </div>
    <RouterLink to="/" class="btn primary">
      <Icon name="plus" :size="14" />
      新建实验
    </RouterLink>
  </div>
  <div class="grid three mb-20">
    <div class="metric">
      <div class="metric-label">全部实验</div>
      <div class="metric-number">{{ store.experiments.length }}</div>
      <p class="metric-caption">
        {{
          guest ? '保留本次访客会话的最近一项实验' : online ? '保存在个人工作区' : '本地持久化保存'
        }}
      </p>
    </div>
    <div class="metric">
      <div class="metric-label">已完成</div>
      <div class="metric-number blue">
        {{ store.experiments.filter((e) => e.status === 'completed').length }}
      </div>
      <p class="metric-caption">可查看报告与配置</p>
    </div>
    <div class="metric">
      <div class="metric-label">运行中</div>
      <div class="metric-number amber">
        {{ store.experiments.filter((e) => ['running', 'queued'].includes(e.status)).length }}
      </div>
      <p class="metric-caption">{{ online ? '由服务端执行' : '所有计算在本机完成' }}</p>
    </div>
  </div>
  <div class="toolbar history-toolbar">
    <div class="form-field search-field">
      <div class="input-icon">
        <Icon name="search" :size="14" />
        <input
          v-model="search"
          aria-label="搜索实验"
          placeholder="搜索名称、数据集或模型…"
          @input="page = 1"
        />
      </div>
    </div>
    <div class="flex">
      <div class="form-field">
        <select v-model="status" aria-label="实验状态" @change="page = 1">
          <option value="all">全部状态</option>
          <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
        </select>
      </div>
      <button class="btn" :disabled="refreshing" @click="refresh">
        <Icon name="refresh" :size="13" :class="{ spin: refreshing }" />
        刷新
      </button>
    </div>
  </div>
  <section class="panel mb-20 history-trend">
    <header class="panel-head">
      <div>
        <h2>实验趋势 · 最近 5 次</h2>
        <p>{{ trendMetric.metric }}</p>
      </div>
      <div class="history-trend-controls">
        <div
          v-if="trendExpanded"
          class="segmented-control"
          role="group"
          aria-label="趋势实验模式"
          :style="{
            '--segment-count': trendModes.length,
            '--selected-segment': trendModes.findIndex(({ id }) => id === trendMode),
          }"
        >
          <button
            v-for="mode in trendModes"
            :key="mode.id"
            type="button"
            :aria-pressed="trendMode === mode.id"
            @click="trendMode = mode.id"
          >
            {{ mode.label }}
          </button>
        </div>
        <button
          type="button"
          class="btn sm"
          :aria-expanded="trendExpanded"
          @click="trendExpanded = !trendExpanded"
        >
          {{ trendExpanded ? '收起' : '展开趋势' }}
        </button>
      </div>
    </header>
    <template v-if="trendExpanded">
      <div v-if="trendEntries.length" class="panel-body">
        <Chart
          :config="trendConfig"
          :point-labels="trendEntries.map((e) => e.name)"
          :label="trendMetric.label + ' · ' + trendMetric.metric"
          :height="185"
          @select="openTrendPoint"
        />
        <div class="history-trend-actions">
          <div class="form-field">
            <select v-model="trendSelection" aria-label="选择趋势实验">
              <option v-for="entry in trendEntries" :key="entry.id" :value="entry.id">
                {{ date(entry.createdAt) }} · {{ entry.name }}
              </option>
            </select>
          </div>
          <button type="button" class="btn" :disabled="!!opening" @click="openSelectedReport">
            <Icon name="file" :size="14" />
            查看报告
          </button>
        </div>
      </div>
      <p v-else class="panel-body muted">当前筛选下没有已完成的{{ trendMetric.label }}。</p>
    </template>
  </section>
  <section class="panel">
    <div v-if="rows.length" class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>实验</th>
            <th>基准 / 待检测数据 / 模型</th>
            <th>状态</th>
            <th class="num">场景 / 检测结果</th>
            <th class="num">耗时</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="e in rows" :key="e.id">
            <td>
              <button class="link-button" @click="open(e)">{{ e.name }}</button>
              <p class="small muted mono">
                {{
                  e.request.mode === 'compare'
                    ? '实际数据对比'
                    : '模拟压力 · Seed ' + e.request.seed
                }}
                · {{ e.id.slice(-6) }}
              </p>
            </td>
            <td>
              <p>基准：{{ e.datasetName }}</p>
              <p v-if="e.currentDatasetName">待检测：{{ e.currentDatasetName }}</p>
              <p class="small muted">{{ e.modelName }}</p>
            </td>
            <td>
              <span class="tag" :class="e.status">{{ labels[e.status] }}</span>
            </td>
            <td class="num">
              <template v-if="e.summary">
                <span v-if="e.request.mode === 'compare'" class="text-amber">
                  {{ e.summary.driftFields ?? 0 }} 字段需关注
                </span>
                <template v-else>
                  {{ e.summary.scenarios }} 场景 /
                  <span class="text-danger">{{ e.summary.impacted }} 影响</span>
                </template>
              </template>
              <template v-else>—</template>
            </td>
            <td class="num" :style="{ color: e.summary ? chartPalette.duration : undefined }">
              {{ e.summary ? e.summary.duration.toFixed(2) + 's' : '—' }}
            </td>
            <td class="small">{{ date(e.createdAt) }}</td>
            <td>
              <div class="flex">
                <button class="icon-btn" title="查看实验" aria-label="查看实验" @click="open(e)">
                  <Icon name="eye" :size="14" />
                </button>
                <button
                  class="icon-btn"
                  :disabled="store.running"
                  title="按原配置复现"
                  aria-label="复现实验"
                  @click="rerun(e)"
                >
                  <Icon name="reset" :size="14" />
                </button>
                <button
                  v-if="e.status === 'completed'"
                  class="icon-btn"
                  title="下载报告"
                  aria-label="下载实验报告"
                  @click="download(`/api/experiments/${e.id}/export?format=report`)"
                >
                  <Icon name="download" :size="14" />
                </button>
                <button
                  class="icon-btn"
                  :disabled="['running', 'queued'].includes(e.status)"
                  title="删除实验"
                  aria-label="删除实验"
                  @click="openDelete(e.id, $event)"
                >
                  <Icon name="trash" :size="14" />
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="empty-state">
      <div class="empty-symbol"><Icon name="history" :size="24" /></div>
      <h3>{{ search || status !== 'all' ? '没有匹配的实验' : '从第一次实验开始' }}</h3>
      <p>
        {{
          guest
            ? '访客实验在本次会话中暂存 1 小时。'
            : '运行后的实验会保存在这里，刷新页面和重启服务后仍可查看。'
        }}
      </p>
      <RouterLink to="/" class="btn primary">
        前往工作台
        <Icon name="arrow" :size="13" />
      </RouterLink>
    </div>
    <div v-if="filtered.length" class="pagination">
      <span>共 {{ filtered.length }} 条实验 · 第 {{ Math.min(page, pages) }} / {{ pages }} 页</span>
      <div class="flex">
        <button class="btn sm" :disabled="page <= 1" @click="page--">上一页</button>
        <button class="btn sm" :disabled="page >= pages" @click="page++">下一页</button>
      </div>
    </div>
  </section>
  <Modal v-if="deleting" title="删除实验记录" confirmation="trash" :origin="modalOrigin" @close="deleting = ''">
    <p>删除这次实验的参数和结果？此操作不会影响数据集、模型或已导出的配置。</p>
    <template #footer>
      <button class="btn" data-modal-initial-focus @click="deleting = ''">取消</button>
      <button class="btn primary" @click="remove">确认删除</button>
    </template>
  </Modal>
</template>

<style scoped>
.history-trend .panel-head {
  flex-wrap: wrap;
  gap: 12px;
}
.history-trend .segmented-control button {
  white-space: nowrap;
}
.history-trend-controls {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}
.history-trend-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 10px;
}
.history-trend-actions .form-field {
  width: min(100%, 380px);
  min-width: 0;
}
.history-trend-actions button {
  flex: none;
}
</style>
