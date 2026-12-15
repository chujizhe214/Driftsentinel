<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { guest, online, store, loadDemo, notify, refreshExperiments } from '../store'
import { api } from '../api'
import type { Dataset, Model, Rules } from '../types'
import Icon from '../components/Icon.vue'
import Modal from '../components/Modal.vue'
import { captureModalOrigin, type ModalOrigin } from '../modalOrigin'
const resetting = ref(false)
const clearingHistory = ref(false)
const clearing = ref(false)
const modalOrigin = shallowRef<ModalOrigin>()
const restoreOpen = ref(false)
const restoring = ref(false)
const backupFile = ref<File>()
const restoreRules = ref(false)
const restoreError = ref('')
function openRestore(event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  backupFile.value = undefined
  restoreRules.value = false
  restoreError.value = ''
  restoreOpen.value = true
}
function chooseBackup(event: Event) {
  backupFile.value = (event.target as HTMLInputElement).files?.[0]
  restoreError.value = ''
}
function closeRestore() {
  if (!restoring.value) restoreOpen.value = false
}
async function restoreBackup() {
  if (!backupFile.value || restoring.value) return
  restoring.value = true
  restoreError.value = ''
  const form = new FormData()
  form.append('file', backupFile.value)
  form.append('restore_rules', String(restoreRules.value))
  try {
    const result = await api<{
      datasets: number
      models: number
      experiments: number
      predictions: number
      settings: number
      existing: number
      unavailable: number
    }>('/workspace/import', { method: 'POST', body: form })
    restoreOpen.value = false
    const imported = result.datasets + result.models + result.experiments + result.predictions + result.settings
    const summary = [`已恢复 ${imported} 项`]
    if (result.existing) summary.push(`跳过 ${result.existing} 项已有记录`)
    if (result.unavailable) summary.push(`${result.unavailable} 项需手动导入`)
    notify(summary.join('，'))
  } catch (error) {
    restoreError.value = error instanceof Error ? error.message : String(error)
    return
  } finally {
    restoring.value = false
  }
  try {
    const [datasets, models, rules] = await Promise.all([
      api<Dataset[]>('/datasets'),
      api<Model[]>('/models'),
      api<Rules>('/rules'),
      refreshExperiments(),
    ])
    Object.assign(store, { datasets, models, rules })
  } catch {
    notify('备份已写入，请刷新页面查看恢复内容。', true)
  }
}
function reset() {
  loadDemo()
  resetting.value = false
}
function openClearHistory(event: MouseEvent) {
  modalOrigin.value = captureModalOrigin(event)
  clearingHistory.value = true
}
function closeClearHistory() {
  if (!clearing.value) clearingHistory.value = false
}
async function clearHistory() {
  if (clearing.value) return
  clearing.value = true
  try {
    await api('/experiments/clear', { method: 'POST' })
    store.experiments = []
    store.current = null
    store.currentId = ''
    clearingHistory.value = false
    notify('历史实验已清理')
  } catch (error) {
    notify(String(error), true)
  } finally {
    clearing.value = false
  }
}
</script>
<template>
  <div class="page-header">
    <div>
      <p v-if="!online" class="eyebrow">LOCAL WORKSPACE</p>
      <h1>设置</h1>
      <p>查看运行环境和数据存储方式。</p>
    </div>
  </div>
  <div class="grid two">
    <section class="panel">
      <header class="panel-head">
        <h2>工作区信息</h2>
        <span class="tag green">运行正常</span>
      </header>
      <div class="panel-body settings-list">
        <div class="settings-row">
          <div>
            <h3>应用版本</h3>
            <p>DriftSentinel · 模型漂移压力测试与监控配置工作台</p>
          </div>
          <span class="tag gray">{{ store.health?.version }}</span>
        </div>
        <div v-if="!guest" class="settings-row">
          <div>
            <h3>工作区备份</h3>
            <p>下载当前数据集、模型、实验记录和规则的 ZIP 归档。</p>
          </div>
          <div class="backup-actions">
            <a class="btn sm" href="/api/workspace/export">
              <Icon name="download" :size="13" />
              导出工作区
            </a>
            <button type="button" class="btn sm" aria-haspopup="dialog" @click="openRestore">
              <Icon name="upload" :size="13" />
              导入备份
            </button>
          </div>
        </div>
        <div v-if="!guest" class="settings-row">
          <div>
            <h3>历史实验</h3>
            <p>清理已保存的实验记录，不会删除数据集、模型或监控规则。</p>
          </div>
          <button
            type="button"
            class="btn sm"
            aria-haspopup="dialog"
            :disabled="!store.experiments.length"
            @click="openClearHistory"
          >
            批量清理
          </button>
        </div>
        <div class="settings-row">
          <div>
            <h3>数据存储</h3>
            <p>
              {{
                guest
                  ? '实验结果在服务器暂存 1 小时'
                  : online
                    ? '数据、实验与规则保存在个人工作区'
                    : 'CSV 基准快照、SQLite 实验与配置'
              }}
            </p>
            <p v-if="store.health?.storage">
              <code>{{ store.health?.storage }}</code>
            </p>
          </div>
          <Icon name="drive" class="muted" />
        </div>
        <div class="settings-row">
          <div>
            <h3>计算环境</h3>
            <p>
              {{ online ? '服务端 Python' : '本地 Python 服务' }} · Pandas / SciPy / scikit-learn
            </p>
          </div>
          <span v-if="!online" class="tag green">Local</span>
        </div>
        <div class="settings-row">
          <div>
            <h3>接口文档</h3>
            <p>查看业务 API 的数据结构与调用方式</p>
          </div>
          <a href="/docs" target="_blank" class="btn sm" rel="noreferrer">
            API 文档
            <Icon name="external" :size="12" />
          </a>
        </div>
        <div class="settings-row">
          <div>
            <h3>示例实验</h3>
            <p>把当前数据集、模型和场景切换回内置示例，已保存实验不受影响</p>
          </div>
          <button v-if="!resetting" class="btn sm" @click="resetting = true">
            重新载入示例实验
          </button>
          <div v-else class="flex">
            <button class="btn sm" @click="resetting = false">取消</button>
            <button class="btn sm primary" @click="reset">确认载入</button>
          </div>
        </div>
      </div>
    </section>
    <div class="stack">
      <section class="panel">
        <header class="panel-head"><h2>第一版包含的能力</h2></header>
        <div class="panel-body">
          <div
            v-for="text in [
              'CSV 数据导入与画像',
              online ? '内置模型与 ONNX 推理' : 'ONNX 与本地模型适配器',
              '按业务 ID 导入批次预测',
              '五类可复现漂移场景',
              'PSI / KS / 卡方检验',
              '模型性能与预测变化评估',
              '阈值校准与 JSON / YAML 导出',
              online ? '实验历史' : '实验历史和本地持久化',
            ]"
            :key="text"
            class="kv"
          >
            <span class="muted">{{ text }}</span>
            <Icon name="check" class="text-primary" :size="14" />
          </div>
        </div>
      </section>
      <div v-if="!online" class="info-strip">
        <Icon name="shield" :size="16" />
        <span>本地版默认绑定本机地址。样本、模型、预测与统计计算都在本地进行。</span>
      </div>
      <p class="small muted">
        公开示例数据：UCI Bank Marketing，CC BY 4.0。来源：Moro、Cortez 与 Rita，DOI
        10.24432/C5K306。
      </p>
    </div>
  </div>
  <Modal v-if="restoreOpen" title="恢复工作区备份" :origin="modalOrigin" @close="closeRestore">
    <div class="stack backup-form">
      <p>恢复数据集、ONNX 模型、预测 CSV 和实验记录。同一编号的现有记录会保留。</p>
      <div class="form-field">
        <label for="workspace-backup">工作区 ZIP</label>
        <input id="workspace-backup" type="file" accept=".zip" data-modal-initial-focus :disabled="restoring" @change="chooseBackup" />
      </div>
      <label class="checkbox-row">
        <input v-model="restoreRules" type="checkbox" :disabled="restoring" />
        <span>用备份中的规则替换当前监控规则</span>
      </label>
      <p class="small muted">旧版备份中的数据集需用原始 CSV 重新导入。Python 适配器和 joblib 模型可在模型页手动接入。</p>
      <p v-if="restoreError" role="alert" class="small text-danger">{{ restoreError }}</p>
    </div>
    <template #footer>
      <button type="button" class="btn" :disabled="restoring" @click="closeRestore">取消</button>
      <button type="button" class="btn primary" :disabled="!backupFile || restoring" @click="restoreBackup">
        {{ restoring ? '正在恢复…' : '恢复备份' }}
      </button>
    </template>
  </Modal>
  <Modal
    v-if="clearingHistory"
    title="批量清理历史实验"
    confirmation="trash"
    :origin="modalOrigin"
    @close="closeClearHistory"
  >
    <p>
      此操作会永久删除当前工作区内的全部历史实验记录，包括实验参数和结果。
    </p>
    <p class="clear-history-question">确定清理吗？</p>
    <template #footer>
      <button
        type="button"
        class="btn"
        data-modal-initial-focus
        :disabled="clearing"
        @click="closeClearHistory"
      >
        取消
      </button>
      <button
        type="button"
        class="btn primary"
        :disabled="clearing"
        @click="clearHistory"
      >
        {{ clearing ? '正在清理…' : '确认清理' }}
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.backup-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}
.backup-actions .btn {
  white-space: nowrap;
}
.backup-form {
  gap: 12px;
}
.clear-history-question {
  margin-top: 10px;
  font-weight: 600;
}
</style>
