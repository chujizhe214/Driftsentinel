<script setup lang="ts">
import { computed, ref } from 'vue'
import { scenarioMeta } from '../store'
import { number } from '../api'
import type { ScenarioResult, ScenarioType } from '../types'
const props = defineProps<{ scenarios: ScenarioResult[] }>()
defineEmits<{ inspect: [id: string] }>()
const groups = computed(() => {
  const grouped = new Map<string, ScenarioResult[]>()
  for (const s of props.scenarios) {
    if (
      s.type === 'combined' ||
      s.type === 'control' ||
      s.type === 'observed' ||
      s.f1Drop == null ||
      (!s.strength && s.type !== 'missing')
    )
      continue
    const key = scenarioMeta[s.type as ScenarioType].name + ' · ' + s.strength + '%'
    const rows = grouped.get(key) ?? []
    if (!rows.some((r) => r.field === s.field && r.category === s.category)) rows.push(s)
    grouped.set(key, rows)
  }
  return Array.from(grouped, ([name, rows]) => ({
    name,
    rows: rows.sort((a, b) => b.f1Drop! - a.f1Drop!),
  })).sort((a, b) => b.rows.length - a.rows.length)
})
const selected = ref(0)
const group = computed(() => groups.value[selected.value])
const max = computed(() =>
  Math.max(0.00001, ...(group.value?.rows.map((s) => Math.abs(s.f1Drop!)) ?? [])),
)
</script>
<template>
  <section class="panel">
    <header class="panel-head wrap">
      <div>
        <h2>单字段扰动影响</h2>
        <p>同一次实验按扰动类型与强度分组，按 F1 下降幅度排序。组合场景不参与排名。</p>
      </div>
      <label v-if="groups.length" class="form-field">
        扰动条件
        <select v-model="selected">
          <option v-for="(g, i) in groups" :key="g.name" :value="i">
            {{ g.name }} · {{ g.rows.length }} 项
          </option>
        </select>
      </label>
    </header>
    <div class="panel-body" v-if="group">
      <p v-if="group.rows.length === 1" class="small muted mb-16">
        此条件下只有一项结果。为其他字段添加同类型、同强度的扰动后，可横向比较。
      </p>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>字段</th>
              <th>F1 变化（百分点）</th>
              <th>该字段 PSI</th>
              <th>性能告警</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in group.rows" :key="s.id">
              <td>
                <button class="link-button" @click="$emit('inspect', s.id)">
                  {{ s.field
                  }}{{ s.category != null && s.type === 'categorical' ? ' · ' + s.category : '' }}
                </button>
              </td>
              <td>
                <div class="change">
                  <span>
                    {{ s.f1Drop! > 0 ? '下降' : s.f1Drop! < 0 ? '上升' : '持平' }}
                    {{ number(Math.abs(s.f1Drop!) * 100, 2) }}
                  </span>
                  <i
                    :style="{
                      width: (Math.abs(s.f1Drop!) / max) * 100 + '%',
                      background: s.f1Drop! > 0 ? 'var(--amber)' : 'var(--green)',
                    }"
                  ></i>
                </div>
              </td>
              <td>{{ number(s.fields.find((f) => f.name === s.field)?.psi) }}</td>
              <td>{{ s.impacted ? '已触发' : '未触发' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="small muted mt-16">
        条长表示组内相对变化幅度。类别比例通过整行重采样调整，其他字段也可能变化。结果仅描述本次实验，不代表因果关系。
      </p>
    </div>
    <div v-else class="panel-body muted">需要有可计算 F1 的单字段扰动场景。</div>
  </section>
</template>
<style scoped>
.change {
  min-width: 140px;
  font-variant-numeric: tabular-nums;
}
.change i {
  display: block;
  height: 5px;
  border-radius: 4px;
  margin-top: 6px;
}
</style>
