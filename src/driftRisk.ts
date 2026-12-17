import type { Detection, Rules } from './types'

export type RiskInput = Pick<Detection,
  'risk' | 'method' | 'psi' | 'missing' | 'missingThreshold' | 'pvalue' | 'adjustedPvalue'>

export function explainRisk(field: RiskInput, rules: Rules, corrected: boolean) {
  const reasons: string[] = []
  if (field.psi >= rules.warning) reasons.push('PSI')
  if (field.missing > (field.missingThreshold ?? rules.missing)) reasons.push('缺失率')
  const p = corrected ? field.adjustedPvalue : field.pvalue
  const significant = p != null && p < rules.pvalue
  const statistical = field.risk === 'warning' && !reasons.length && significant
  if (significant) reasons.push(field.method === 'ks' ? 'KS' : '卡方')
  const level: Detection['risk'] | 'statistical' = statistical ? 'statistical' : field.risk
  return { level, reason: reasons.join(' · ') } as const
}
