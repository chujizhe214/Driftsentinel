import { number, percent } from './api'
import type { Evaluation, Experiment, ScenarioResult } from './types'

function performanceDetail(base: Evaluation | null, observed: Evaluation | null) {
  const a = base?.metrics
  const b = observed?.metrics
  if (!base || !observed || !a || !b) return '请核对两批数据的标签和分布。'
  const precision = a.precision - b.precision >= a.recall - b.recall
  const key = precision ? 'precision' : 'recall'
  const label = precision ? '精确率' : '召回率'
  const actual = (m: NonNullable<Evaluation['metrics']>) => {
    const [[tn, fp], [fn, tp]] = m.confusion
    return (fn + tp) / (tn + fp + fn + tp)
  }
  const check = precision ? '优先核对误报样本' : '优先核对漏报样本'
  return `${label}从 ${percent(a[key])} 降至 ${percent(b[key])}。` +
    `实际正类占比 ${percent(actual(a))} → ${percent(actual(b))}，` +
    `预测正类占比 ${percent(base.positiveRate)} → ${percent(observed.positiveRate)}。${check}和分类阈值。`
}

export function experimentConclusion(experiment: Experiment) {
  const comparing = experiment.request.mode === 'compare'
  const result = experiment.result
  const observed = result?.scenarios[0]
  if (comparing && observed && observed.f1Drop == null) {
    const alerts = observed.fields.filter((f) => f.risk !== 'stable').sort((a, b) => b.psi - a.psi)
    const top = alerts[0]
    return {
      title: top ? '检测到数据漂移' : '未发现超出规则的字段',
      text:
        `${observed.fields.length} 个字段中有 ${alerts.length} 个触发规则` +
        (top ? `，其中 ${top.name} 的 PSI 最高（${number(top.psi)}）` : ''),
      detail: '缺少可比较的 F1，无法判断模型性能变化。',
      impacted: false,
    }
  }
  if (!comparing && result && !result.baseline?.metrics) {
    const scenes = result.scenarios.filter((s) => s.type !== 'control')
    const alerts = scenes.filter((s) => s.fields.some((f) => f.risk !== 'stable'))
    const worst = [...scenes].sort((a, b) => b.maxPsi - a.maxPsi)[0]
    return {
      title: '数据漂移检测',
      text:
        `${scenes.length} 个扰动场景中，${alerts.length} 个有字段触发规则` +
        (worst ? `，最大 PSI 为 ${number(worst.maxPsi)}（${worst.name}）` : ''),
      detail: '提供预测与有效真实标签后，可以比较性能变化。',
      impacted: false,
    }
  }
  const worst = result?.scenarios.reduce<ScenarioResult | undefined>(
    (worst, scenario) =>
      scenario.type !== 'control' &&
      scenario.impacted &&
      scenario.f1Drop != null &&
      scenario.f1Drop > (worst?.f1Drop ?? -Infinity)
        ? scenario
        : worst,
    undefined,
  )
  if (worst && worst.f1Drop != null) {
    return {
      title: comparing ? '本次已标注数据的性能差异' : '最需要关注的受控场景',
      text: `${worst.name}，F1 下降 ${(worst.f1Drop * 100).toFixed(2)} 个百分点`,
      detail: comparing
        ? performanceDetail(result?.baseline ?? null, worst.evaluation)
        : `该场景最大 PSI 为 ${number(worst.maxPsi)}。优先检查 ${[...worst.fields].sort((a, b) => b.psi - a.psi)[0]?.name ?? worst.field} 的分布变化。`,
      impacted: true,
    }
  }

  const drop = observed?.f1Drop
  let text = '提供预测与有效真实标签后，可以比较性能变化'
  let detail = ''
  if (comparing && drop != null) {
    const difference =
      drop === 0
        ? '与基准持平'
        : `比基准${drop < 0 ? '上升' : '下降'} ${Math.abs(drop * 100).toFixed(2)} 个百分点`
    text = `待检测 F1 ${number(observed?.evaluation?.metrics?.f1)}，${difference}`
    detail =
      -drop >= experiment.request.rules.impact ? 'F1 上升达到变化阈值。' : 'F1 变化未达阈值。'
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
