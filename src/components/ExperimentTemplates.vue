<script setup lang="ts">
import { ref } from 'vue'
import { store, notify, restoreDraft } from '../store'
import type { RunRequest } from '../types'
import Modal from './Modal.vue'
const props = defineProps<{ request: RunRequest | null }>()
const emit = defineEmits<{ loaded: []; close: [] }>()
const name = ref('')
const key = 'ds-templates-v1:' + (store.session?.account?.id ?? 'local')
const list = ref<RunRequest[]>([])
try {
  const saved = JSON.parse(localStorage.getItem(key) || '[]')
  if (Array.isArray(saved)) list.value = saved
} catch {
  notify('无法读取本机模板', true)
}
function persist(items: RunRequest[]) {
  try {
    localStorage.setItem(key, JSON.stringify(items))
    list.value = items
    return true
  } catch {
    notify('浏览器无法保存模板，请检查存储空间', true)
    return false
  }
}
function save() {
  if (!props.request || !name.value.trim()) return
  if (list.value.some((p) => p.name === name.value.trim()))
    return notify('模板名已存在，请换一个名称', true)
  if (persist([{ ...props.request, name: name.value.trim() }, ...list.value])) {
    notify('模板已保存', 'success')
    emit('close')
  }
}
function load(p: RunRequest) {
  if (restoreDraft(p)) emit('loaded')
}
</script>
<template>
  <Modal title="实验模板" @close="emit('close')">
    <p class="small muted">
      模板保存在当前浏览器，记录数据、模型的引用及运行参数和规则。加载会替换工作台草稿。
    </p>
    <form v-if="request" class="flex mt-16" @submit.prevent="save">
      <label class="form-field" style="min-width: 0; flex: 1">
        <input
          v-model="name"
          placeholder="模板名称"
          aria-label="模板名称"
          maxlength="64"
          required
        />
      </label>
      <button class="btn primary" :disabled="!name.trim()">保存为模板</button>
    </form>
    <p v-else class="small muted mt-16">完成配置后即可保存新模板。</p>
    <div v-for="p in list" :key="p.name" class="kv wrap">
      <div style="min-width: 0; overflow-wrap: anywhere">
        <strong>{{ p.name }}</strong>
        <p class="small muted">
          {{ p.mode === 'compare' ? '实际检测' : '模拟压力' }} ·
          {{ store.datasets.find((d) => d.id === p.dataset_id)?.name ?? '基准已删除' }} · PSI
          {{ p.rules.warning }}
        </p>
      </div>
      <div class="flex">
        <button class="btn sm" @click="load(p)">加载</button>
        <button class="link-button" @click="persist(list.filter((item) => item !== p))">
          删除
        </button>
      </div>
    </div>
  </Modal>
</template>
