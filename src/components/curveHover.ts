import type { Chart, PointElement } from 'chart.js'

type Position = { x: number; y: number }

const hoverRadius = 10
const minimumDistanceGap = 2

export function findCurveHover(chart: Chart, pointer: Position) {
  const hits = []

  for (const meta of chart.getSortedVisibleDatasetMetas()) {
    const points = meta.data as PointElement[]
    let nearest: (Position & { distance: number }) | undefined

    for (let index = 1; index < points.length; index++) {
      const start = points[index - 1]!
      const end = points[index]!
      if (start.skip || end.skip) continue

      const dx = end.x - start.x
      const dy = end.y - start.y
      const lengthSquared = dx * dx + dy * dy
      const projected = lengthSquared
        ? ((pointer.x - start.x) * dx + (pointer.y - start.y) * dy) / lengthSquared
        : 0
      const fraction = Math.min(1, Math.max(0, projected))
      const x = start.x + fraction * dx
      const y = start.y + fraction * dy
      const distance = Math.hypot(pointer.x - x, pointer.y - y)
      if (!nearest || distance < nearest.distance) nearest = { x, y, distance }
    }

    if (nearest) {
      hits.push({
        ...nearest,
        label: chart.data.datasets[meta.index]!.label,
        falsePositiveRate: meta.xScale!.getValueForPixel(nearest.x),
        truePositiveRate: meta.yScale!.getValueForPixel(nearest.y),
      })
    }
  }

  const [closest, next] = hits.sort((a, b) => a.distance - b.distance)
  if (!closest || closest.distance > hoverRadius) return null
  if (next && next.distance - closest.distance < minimumDistanceGap) return null
  return closest
}
