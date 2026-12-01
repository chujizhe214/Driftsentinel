<script setup lang="ts">
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import Chart from 'chart.js/auto'
import type { ChartConfiguration, Plugin } from 'chart.js'
import { percent } from '../api'
import { findCurveHover } from './curveHover'
const props = defineProps<{
  config: ChartConfiguration
  height?: number
  label: string
  pointLabels?: string[]
  curveHover?: boolean
}>()
const emit = defineEmits<{ select: [index: number] }>()
const canvas = ref<HTMLCanvasElement>()
const hoveredCurve = ref<
  (NonNullable<ReturnType<typeof findCurveHover>> & { tooltipLeft: number }) | null
>(null)
let chart: Chart | undefined
let observer: IntersectionObserver | undefined
let frame: number | undefined
let progress = 1

const lineReveal: Plugin = {
  id: 'lineReveal',
  beforeDatasetsDraw({ ctx, chartArea, height }) {
    if (progress === 0) return false
    if (progress === 1) return

    const easedProgress = progress * (2 - progress)
    const markerPadding = 8
    const edge =
      chartArea.left - markerPadding + (chartArea.width + 2 * markerPadding) * easedProgress
    ctx.save()
    ctx.beginPath()
    ctx.rect(0, 0, edge, height)
    ctx.clip()
  },
  afterDatasetsDraw({ ctx }) {
    if (progress > 0 && progress < 1) ctx.restore()
  },
}

const curveHover: Plugin = {
  id: 'curveHover',
  afterEvent(chart, { event, inChartArea }) {
    if (event.type === 'mouseout') hoveredCurve.value = null
    if (event.type !== 'mousemove') return
    const { x, y } = event
    const hit =
      inChartArea && progress === 1 && x !== null && y !== null
        ? findCurveHover(chart, { x, y })
        : null
    hoveredCurve.value = hit && {
      ...hit,
      tooltipLeft: Math.max(4, Math.min(chart.width - 154, hit.x + 12)),
    }
  },
  afterUpdate() {
    hoveredCurve.value = null
  },
}

function clearChart() {
  observer?.disconnect()
  observer = undefined
  if (frame !== undefined) cancelAnimationFrame(frame)
  frame = undefined
  hoveredCurve.value = null
  chart?.destroy()
}

function draw() {
  clearChart()
  if (!canvas.value) return

  const config: ChartConfiguration = JSON.parse(JSON.stringify(props.config))
  if (props.pointLabels) {
    const options = (config.options ??= {})
    const plugins = (options.plugins ??= {})
    const tooltip = (plugins.tooltip ??= {})
    tooltip.callbacks = {
      title: ([point]) => (point ? (props.pointLabels?.[point.dataIndex] ?? point.label) : ''),
    }
    options.onClick = (_, [point]) => {
      if (point) emit('select', point.index)
    }
    options.onHover = (_, points, chart) => {
      chart.canvas.style.cursor = points.length ? 'pointer' : ''
    }
  }
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
  const reveal = config.type === 'line' && !motion.matches
  progress = reveal ? 0 : 1
  if (reveal) config.plugins = [...(config.plugins ?? []), lineReveal]
  if (props.curveHover) config.plugins = [...(config.plugins ?? []), curveHover]
  chart = new Chart(canvas.value, config)
  if (!reveal) return

  observer = new IntersectionObserver(
    ([entry], visibilityObserver) => {
      if (observer !== visibilityObserver || !entry || entry.intersectionRatio < 0.1) return
      visibilityObserver.disconnect()
      let startedAt: number | undefined
      function revealFrame(now: number) {
        startedAt ??= now
        progress = motion.matches ? 1 : Math.min((now - startedAt) / 900, 1)
        chart?.draw()
        frame = progress < 1 ? requestAnimationFrame(revealFrame) : undefined
      }
      frame = requestAnimationFrame(revealFrame)
    },
    { threshold: 0.1 },
  )
  observer.observe(canvas.value)
}

onMounted(draw)
watch(() => props.config, draw, { deep: true })
onBeforeUnmount(clearChart)
</script>
<template>
  <div class="chart-wrap" :style="{ height: (height || 260) + 'px' }">
    <canvas ref="canvas" role="img" :aria-label="label"></canvas>
    <template v-if="hoveredCurve">
      <span
        class="curve-hover-marker"
        aria-hidden="true"
        :style="{ left: hoveredCurve.x + 'px', top: hoveredCurve.y + 'px' }"
      ></span>
      <div
        role="tooltip"
        class="curve-hover-tooltip"
        :class="{ above: hoveredCurve.y >= 90 }"
        :style="{ left: hoveredCurve.tooltipLeft + 'px', top: hoveredCurve.y + 'px' }"
      >
        <strong>{{ hoveredCurve.label }}</strong>
        <div>误报率 {{ percent(hoveredCurve.falsePositiveRate) }}</div>
        <div>召回率 {{ percent(hoveredCurve.truePositiveRate) }}</div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.curve-hover-marker,
.curve-hover-tooltip {
  position: absolute;
  pointer-events: none;
}
.curve-hover-marker {
  z-index: 1;
  width: 9px;
  height: 9px;
  border: 2px solid var(--ink);
  border-radius: 50%;
  background: var(--field);
  transform: translate(-50%, -50%);
}
.curve-hover-tooltip {
  z-index: 2;
  width: 150px;
  max-width: calc(100% - 8px);
  padding: 6px 9px;
  border: 1px solid var(--control-line);
  border-radius: 6px;
  background: var(--field);
  color: var(--ink);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  transform: translateY(8px);
}
.curve-hover-tooltip.above {
  transform: translateY(calc(-100% - 8px));
}
</style>
