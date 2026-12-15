import { number } from './api'
import type { Experiment, ScenarioResult } from './types'

export function experimentConclusion(experiment: Experiment) {
  const comparing = experiment.request.mode === 'compare'
  const result = experiment.result
  const worst = result?.scenarios.reduce<ScenarioResult | undefined>(
    (worst, scenario) =>
      scenario.impacted && scenario.f1Drop != null && scenario.f1Drop > (worst?.f1Drop ?? -Infinity)
        ? scenario
        : worst,
    undefined,
  )
  if (worst && worst.f1Drop != null) {
    return {
      title: comparing ? '本次已标注数据的性能差异' : '最需要关注的受控场景',
      text: `${worst.name}，F1 下降 ${(worst.f1Drop * 100).toFixed(2)} 个百分点`,
      detail: `最大 PSI ${number(worst.maxPsi)}。优先关注 ${worst.field} 的数据质量与分布变化。`,
      impacted: true,
    }
  }

  const observed = result?.scenarios[0]
  const drop = observed?.f1Drop
  let text = '提供预测与有效真实标签后，可以比较性能变化'
  let detail = ''
  if (comparing && drop != null) {
    const difference = drop === 0
      ? '与基准持平'
      : `比基准${drop < 0 ? '上升' : '下降'} ${Math.abs(drop * 100).toFixed(2)} 个百分点`
    text = `待检测 F1 ${number(observed?.evaluation?.metrics?.f1)}，${difference}`
    detail = -drop >= experiment.request.rules.impact
      ? 'F1 上升达到变化阈值。'
      : 'F1 变化未达阈值。'
  } else if (result?.baseline?.metrics) {
    if (comparing) {
      text = '两份数据均需提供有效真实标签，才能比较 F1 变化'
    } else if (result.scenarios.some((scene) => scene.type !== 'control' && scene.f1Drop != null)) {
      text = '当前场景的 F1 降幅均未达到设定标准'
      detail = '可以增加变化强度或扩大场景覆盖后继续实验。'
    }
  }
  return { title: '当前性能结论', text, detail, impacted: false }
}
