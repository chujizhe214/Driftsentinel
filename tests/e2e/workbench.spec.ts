import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import { resolve } from 'node:path'
import { readFile } from 'node:fs/promises'
import { execFileSync } from 'node:child_process'
import { chartPalette } from '../../src/chartPalette'
import type { CalibrationBatch, CalibrationResult, Experiment, Rules } from '../../src/types'

async function clickTrendPoint(page: Page, label: RegExp, color: string) {
  const canvas = page.getByRole('img', { name: label })
  await canvas.scrollIntoViewIfNeeded()
  const point = await canvas.evaluate((element, seriesColor) => {
    const canvas = element as HTMLCanvasElement
    const rect = canvas.getBoundingClientRect()
    const context = canvas.getContext('2d')!
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
    const colorValue = Number.parseInt(seriesColor.slice(1), 16)
    const target = [(colorValue >> 16) & 0xff, (colorValue >> 8) & 0xff, colorValue & 0xff]
    let x = -1
    const yValues: number[] = []
    for (let column = 0; column < canvas.width; column++) {
      const ys: number[] = []
      for (let row = 0; row < canvas.height; row++) {
        const offset = (row * canvas.width + column) * 4
        if (
          Math.abs(pixels[offset] - target[0]) < 4 &&
          Math.abs(pixels[offset + 1] - target[1]) < 4 &&
          Math.abs(pixels[offset + 2] - target[2]) < 4 &&
          pixels[offset + 3] > 200
        )
          ys.push(row)
      }
      if (ys.length) {
        x = column
        yValues.splice(0, yValues.length, ...ys)
      }
    }
    if (x < 0) throw new Error('The trend chart has no visible experiment point')
    const y = yValues[Math.floor(yValues.length / 2)]
    return {
      x: rect.left + (x / canvas.width) * rect.width,
      y: rect.top + (y / canvas.height) * rect.height,
    }
  }, color)
  await page.mouse.click(point.x, point.y)
}

test('在工作台接入 ONNX 并使用两批预测 CSV 得到指标', async ({ page }) => {
  const rows = Array.from({ length: 40 }, (_, i) => ({
    id: String(i).padStart(3, '0'), signal: i % 2 ? 1 : -1, truth: i % 2,
  }))
  const data = Buffer.from('key,x,truth\n' + rows.map((row) => `${row.id},${row.signal},${row.truth}`).join('\n'))
  const prediction = Buffer.from('id,class,score\n' + [...rows].reverse().map(
    (row) => `${row.id},${row.truth},${row.truth}`,
  ).join('\n'))
  const csv = (name: string, buffer: Buffer) => ({ name, mimeType: 'text/csv', buffer })
  await page.goto('/')
  await page.getByRole('button', { name: '实际数据对比', exact: true }).click()
  const finish = page.getByRole('button', { name: '完成配置', exact: true })
  await page.getByRole('button', { name: '配置基准数据', exact: true }).click()
  await page.getByLabel('导入基准 CSV', { exact: true }).setInputFiles(csv('browser-prediction-reference.csv', data))
  await expect(page.locator('#dataset-select option:checked')).toHaveText('browser-prediction-reference')
  await expect(page.locator('#label-select')).toHaveValue('')
  await page.locator('#label-select').selectOption('truth')
  await expect(page.locator('#label-select')).toBeEnabled()
  await finish.click()
  await page.getByRole('button', { name: '配置待检测数据', exact: true }).click()
  await page.getByLabel('导入待检测 CSV', { exact: true }).setInputFiles(csv('browser-prediction-current.csv', data))
  await page.locator('#current-label-select').selectOption('truth')
  await finish.click()
  const modelConfig = page.getByRole('button', { name: '配置模型适配器', exact: true })
  await modelConfig.click()
  await page.getByRole('link', { name: '接入我的模型' }).click()
  await expect(page.getByLabel('接入方式')).toHaveValue('onnx')
  const model = execFileSync('python', ['-c',
    'import sys; sys.path.insert(0, "tests"); from test_online_predictions import tabular_model; sys.stdout.buffer.write(tabular_model([None, 1]).SerializeToString())',
  ])
  await page.getByLabel('模型文件', { exact: true }).setInputFiles({
    name: 'browser-onnx.onnx', mimeType: 'application/octet-stream', buffer: model,
  })
  await page.getByRole('button', { name: '上传并配置' }).click()
  const mapping = page.getByRole('dialog', { name: '配置 ONNX 输入和输出' })
  await mapping.getByLabel('signal · 第 1 列').selectOption('x')
  await mapping.getByLabel('正类概率输出（可选）').selectOption('prob')
  await mapping.getByLabel('正类概率所在列').selectOption({ label: '第 2 列' })
  await mapping.getByRole('button', { name: '保存并校验输出' }).click()
  await expect(page.locator('.catalog-card').filter({ hasText: 'browser-onnx' })).toContainText('正类概率可用')

  await page.getByRole('link', { name: '实验工作台', exact: true }).click()
  await modelConfig.click()
  await page.getByRole('button', { name: '导入预测 CSV', exact: true }).click()
  const form = page.getByRole('dialog', { name: '配置预测 CSV' })
  for (const side of ['基准', '待检测']) {
    await form.getByLabel(side + '数据的业务 ID 列').selectOption('key')
    await form.getByLabel('上传' + side + '预测 CSV').setInputFiles(csv(side + '.csv', prediction))
    await form.getByLabel(side + '预测的业务 ID 列').selectOption('id')
    await form.getByLabel(side + '预测类别列').selectOption('class')
  }
  await form.getByLabel('基准正类概率列').selectOption('score')
  await form.getByRole('button', { name: '使用两批预测' }).click()
  await expect(page.locator('.workflow-node')).toContainText(['基准数据', '待检测数据', '导入预测 CSV'])
  const started = page.waitForResponse((response) =>
    response.url().endsWith('/api/experiments') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: '运行实际检测', exact: true }).click()
  const experiment = await (await started).json()
  await page.getByRole('button', { name: '查看已保存结果', exact: true }).click()
  await page.getByRole('button',{name:'模型性能',exact:true}).click()
  await expect(page.getByRole('heading', { name: '导入预测指标对照' })).toBeVisible()
  await page.getByRole('button',{name:'数据漂移',exact:true}).click()
  await expect(page.getByRole('region', { name: '字段漂移报告' }).getByRole('button', { name: 'key', exact: true })).toHaveCount(0)
  await page.getByRole('button',{name:'检测下一批数据'}).click()
  await expect(page.locator('#current-dataset-select')).toHaveValue('')
  await page.locator('#current-dataset-select').selectOption(experiment.request.current_dataset_id)
  await page.getByRole('button',{name:'确认沿用上批标签 truth'}).click()
  await finish.click()
  await expect(page.getByRole('button',{name:'运行实际检测'})).toBeDisabled()
  await modelConfig.click()
  await page.getByRole('button',{name:'导入预测 CSV',exact:true}).click()
  await expect(form.getByLabel('待检测预测文件')).toHaveValue('')
  await expect(form.getByLabel('基准预测文件')).toHaveValue(experiment.request.predictions.reference.table_id)
  expect((await page.request.delete(`/api/experiments/${experiment.id}`)).ok()).toBe(true)
})

test('完整实验：配置、计算、分布、校准、报告、历史与复现', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '漂移压力测试', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '加载示例' }).click()
  await expect(page.locator('.workflow-inputs')).toContainText('16 个')
  await expect(page.locator('.workflow-inputs')).toContainText('· 二分类')
  await page.getByRole('button', { name: '配置漂移场景', exact: true }).click()
  await expect(page.getByRole('switch')).toHaveCount(5)
  const meanShift = page.locator('.scenario-row').filter({
    has: page.getByRole('switch', { name: '数值均值偏移', exact: true }),
  })
  const strength = meanShift.getByRole('slider')
  const originalStrength = await strength.inputValue()
  const preview = meanShift.getByText(/均值约 .* → /)
  const originalPreview = await preview.innerText()
  await strength.fill('20')
  await expect(preview).not.toHaveText(originalPreview)
  await strength.fill(originalStrength)
  await expect(preview).toHaveText(originalPreview)
  await expect(page.getByText(/标准差约 .* → /)).toBeVisible()
  await expect(page.getByText(/整行重采样，保持字段配对/)).toBeVisible()
  await expect(page.getByText(/约新增 .* 行缺失/)).toBeVisible()
  const addMissing = page.getByRole('button', { name: '添加缺失场景', exact: true })
  const removeMissing = page.getByRole('button', { name: '移除缺失场景', exact: true })
  const missingFields = page.getByRole('combobox', { name: '缺失值增加字段' })
  await addMissing.click()
  await expect(missingFields.nth(1)).toHaveValue('age')
  await expect(page.locator('.scenario-row').filter({ has: removeMissing }).getByRole('slider')).toHaveValue('25')
  await addMissing.click()
  await expect(missingFields.nth(2)).toHaveValue('job')
  await removeMissing.first().click()
  await missingFields.last().selectOption('duration')
  await expect(page.getByRole('switch')).toHaveCount(6)
  await page.getByRole('switch', { name: '极端值注入', exact: true }).click()
  await expect(page.getByText(/约 .* 行注入偏离均值 5–10 个标准差/)).toBeVisible()
  await page.getByRole('checkbox', { name: /增加多字段组合压力场景/ }).check()
  await page.getByRole('button', { name: '完成配置', exact: true }).click()
  await expect(page.locator('.workflow-run-stats')).toContainText('17')
  const submitted = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/api/experiments'))
  await page.getByRole('button', { name: '运行压力测试', exact: true }).click()
  const scenarios: Experiment['request']['scenarios'] = (await submitted).postDataJSON().scenarios
  expect(scenarios.filter((scenario) => scenario.type === 'missing')).toHaveLength(1)
  await expect(page.getByText('已合并 1 条重复场景，相同配置只运行一次')).toBeVisible()
  await expect(
    page.locator('.toast.success').getByText('实验已完成，结果已保存到本机'),
  ).toBeVisible({ timeout: 45000 })
  await expect(page.locator('#result-scenario')).toHaveCount(0)
  await page.getByRole('button', { name: '查看已保存结果', exact: true }).click()
  await expect(page.locator('#result-scenario option')).toHaveCount(17)
  await expect(page.locator('.summary-bar')).toHaveCount(0)
  await expect(page.locator('.experiment-summary')).toHaveAttribute('title', /目标字段：y · 二分类/)
  await expect(page.locator('.metric-caption').filter({ hasText: /基准数据 · 内置示例 F1 约为 0\.52/ })).toBeVisible()
  await expect(page.locator('.result-conclusion')).toContainText('最需要关注的受控场景')
  const rulesMetric = page.locator('.metric').filter({ hasText: '触发规则字段' })
  await expect(rulesMetric.locator('.metric-number')).toHaveText(/\d+ \/ 16/)
  await expect(rulesMetric.locator('.metric-caption')).toHaveText('PSI · p 值 · 缺失率')
  const overview = page.locator('section').filter({
    has: page.getByRole('heading', { name: '场景影响总览' }),
  })
  await expect(overview.locator('+ section').getByRole('heading')).toHaveText('漂移强度与模型表现')
  const f1Header = overview.getByRole('columnheader', { name: 'F1 变化' })
  const psiHeader = overview.getByRole('columnheader', { name: '最大 PSI' })
  const selectedScene = await overview.locator('.selected-row button').innerText()
  const f1Changes = overview.locator('tbody td:nth-child(5)')
  await expect(f1Header).toHaveAttribute('aria-sort', 'descending')
  const dropsFirst = (await f1Changes.allTextContents()).map((value) => Number.parseFloat(value))
  expect(dropsFirst).toEqual([...dropsFirst].sort((a, b) => a - b))
  await f1Header.getByRole('button').click()
  await expect(f1Header).toHaveAttribute('aria-sort', 'ascending')
  expect((await f1Changes.allTextContents()).map((value) => Number.parseFloat(value))).toEqual(
    [...dropsFirst].reverse(),
  )
  await psiHeader.getByRole('button').click()
  await expect(psiHeader).toHaveAttribute('aria-sort', 'descending')
  const psiValues = overview.locator('tbody td:nth-child(2)')
  const highPsiFirst = (await psiValues.allTextContents()).map(Number)
  expect(highPsiFirst).toEqual([...highPsiFirst].sort((a, b) => b - a))
  await psiHeader.getByRole('button').press('Enter')
  await expect(psiHeader).toHaveAttribute('aria-sort', 'ascending')
  expect((await psiValues.allTextContents()).map(Number)).toEqual([...highPsiFirst].reverse())
  await expect(overview.locator('.selected-row button')).toHaveText(selectedScene)
  await page.getByRole('button',{name:'字段敏感性'}).click()
  await expect(page.getByRole('heading',{name:'单字段扰动影响'})).toBeVisible()
  await page.getByRole('button',{name:'模型性能',exact:true}).click()
  await expect(page.getByRole('heading', { name: '分层结论' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '混淆矩阵', exact: true })).toBeVisible()
  await page.getByRole('button',{name:'数据漂移',exact:true}).click()
  const driftReport = page.getByRole('region', { name: '字段漂移报告' })
  await driftReport.getByLabel('搜索字段').fill('durat')
  await expect(driftReport.locator('tbody tr')).toHaveCount(1)
  await driftReport.getByLabel('搜索字段').clear()
  const duration = driftReport.getByRole('button', { name: 'duration', exact: true })
  await duration.click()
  await expect(duration).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('img', { name: 'duration基准和场景分布柱状图' })).toBeVisible()
  const fieldPsiHeader = driftReport.getByRole('columnheader', { name: 'PSI', exact: true })
  const fieldPsi = driftReport.locator('tbody .table-bar small')
  await expect(fieldPsiHeader).toHaveAttribute('aria-sort', 'descending')
  const highFieldPsiFirst = (await fieldPsi.allTextContents()).map(Number)
  expect(highFieldPsiFirst).toEqual([...highFieldPsiFirst].sort((a, b) => b - a))
  await fieldPsiHeader.getByRole('button').click()
  await expect(fieldPsiHeader).toHaveAttribute('aria-sort', 'ascending')
  expect((await fieldPsi.allTextContents()).map(Number)).toEqual([...highFieldPsiFirst].reverse())
  await expect(duration).toHaveAttribute('aria-expanded', 'true')
  const currentDistribution = driftReport.getByRole('button', { name: '当前场景', exact: true })
  await currentDistribution.click()
  await expect(currentDistribution).toHaveAttribute('aria-pressed', 'false')
  await duration.click()
  await expect(duration).toHaveAttribute('aria-expanded', 'false')
  await page.getByRole('button', { name: '下一步：校准告警阈值 →' }).click()
  await expect(page.getByRole('heading', { name: '各阈值的模拟检测结果' })).toBeVisible()
  await expect(page.locator('.calibration-guide-row')).toContainText(
    `实验运行时规则 · PSI 预警 ≥ ${(await submitted).postDataJSON().rules.warning}`,
  )
  await expect(page.getByText(/样本互不重叠/)).toBeHidden()
  const calibrationGuide = page.getByRole('button', { name: '校准说明' })
  await calibrationGuide.click()
  await expect(page.getByText(/样本互不重叠/)).toBeVisible()
  await expect(page.getByText(/无变化对照组和重复配置不计入筛选/)).toBeVisible()
  await calibrationGuide.click()
  await expect(page.getByText(/样本互不重叠/)).toBeHidden()
  await page.getByRole('button', { name: 'KS / 卡方 p 值', exact: true }).click()
  await expect(page.getByRole('cell', { name: 'BH 校正后 p < 0.050', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '缺失率', exact: true }).click()
  await expect(page.getByRole('cell', { name: '> 0.10', exact: true })).toBeVisible()
  const exports = page.getByRole('button', { name: '查看导出', exact: true })
  await expect(exports).toHaveAttribute('title', '前往报告与导出')
  await exports.click()
  await expect(page).toHaveURL(/tab=report/)
  const exportPanel = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: '监控配置导出' }) })
  await expect(exportPanel.locator('.kv > span')).toHaveText(['监控字段', '监控窗口'])
  const source = page.getByLabel('配置规则来源')
  await expect(source).toHaveValue('experiment')
  const workspacePreview = page.waitForResponse(r => r.url().includes('export?source=workspace&format=yaml'))
  await source.selectOption('workspace')
  expect((await workspacePreview).ok()).toBeTruthy()
  await source.selectOption('experiment')
  const code = page.locator('.code-block')
  const expandPreview = page.getByRole('button', { name: /展开全部（\d+ 行）/ })
  await expect(code).toContainText('model_name:')
  await expect(expandPreview).toBeVisible()
  const lineCount = Number((await expandPreview.innerText()).match(/\d+/)?.[0])
  expect((await code.textContent())?.split('\n')).toHaveLength(lineCount)
  await code.hover()
  const collapsedHeight = await code.evaluate((element) => element.clientHeight)
  const pageScroll = await page.evaluate(() => window.scrollY)
  await page.mouse.wheel(0, 600)
  await expect.poll(() => code.evaluate((element) => element.scrollTop)).toBeGreaterThan(0)
  expect(await code.evaluate((element) => element.clientHeight)).toBe(collapsedHeight)
  expect(await page.evaluate(() => window.scrollY)).toBe(pageScroll)
  await expandPreview.click()
  expect(await code.evaluate((element) => element.clientHeight)).toBeGreaterThan(collapsedHeight)
  await page.getByRole('button', { name: '收起', exact: true }).click()
  expect(await code.evaluate((element) => element.clientHeight)).toBe(collapsedHeight)
  expect(await code.evaluate((element) => element.scrollTop)).toBe(0)
  const exportMenu = page.getByRole('button', { name: '导出', exact: true })
  const exportOptions = page.getByRole('group', { name: '导出格式' })
  await exportMenu.click()
  await exportMenu.press('Escape')
  await expect(exportOptions).toBeHidden()
  for (const [label, format, extension] of [
    ['实验报告（Markdown）', 'report', 'md'],
    ['监控配置（YAML）', 'yaml', 'yaml'],
    ['监控配置（JSON）', 'json', 'json'],
  ]) {
    await exportMenu.click()
    const downloaded = page.waitForEvent('download')
    await exportOptions.getByRole('button', { name: label, exact: true }).click()
    const file = await downloaded
    expect(new URL(file.url()).searchParams.get('format')).toBe(format)
    expect(file.suggestedFilename().split('.').pop()).toBe(extension)
    await expect(exportOptions).toBeHidden()
  }
  await page.getByRole('button', { name: 'JSON', exact: true }).click()
  await expect(code).toContainText('"schema_version"')
  await expect(expandPreview).toBeVisible()
  await page.reload()
  await expect(code).toContainText('model_name')
  await page.getByRole('link', { name: /实验历史/ }).click()
  await expect(
    page.getByRole('button', { name: /Bank Marketing · \d{4}-\d{4}/ }).first(),
  ).toBeVisible()
  const expandTrend = page.getByRole('button', { name: '展开趋势' })
  await expect(expandTrend).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByRole('group', { name: '趋势实验模式' })).toHaveCount(0)
  await expandTrend.click()
  await expect(page.getByRole('button', { name: '收起', exact: true })).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('button', { name: '查看报告', exact: true }).click()
  await expect(page.getByRole('heading', { name: '实验报告' })).toBeVisible()
  await expect(page).toHaveURL(/tab=report/)
  await page.getByRole('link', { name: /实验历史/ }).click()
  await page.getByRole('button', { name: '展开趋势' }).click()
  await clickTrendPoint(page, /模拟压力测试 · 受影响场景数/, chartPalette.f1)
  await expect(page.getByRole('heading', { name: '实验报告' })).toBeVisible()
  await expect(page).toHaveURL(/tab=report/)
  await page.getByRole('link', { name: /实验历史/ }).click()
  await page.getByRole('button', { name: '复现实验' }).first().click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await expect(page.getByRole('heading', { name: '漂移压力测试', exact: true })).toBeVisible()
  await page.screenshot({ path: 'test-results/workbench-desktop.png', fullPage: true })
  expect(errors).toEqual([])
})

test('只有复测通过且符合 PSI 严重阈值的候选值可以保存', async ({ page, request }) => {
  const submitted = await request.post('/api/experiments', {
    data: {
      name: '复测候选阈值页面测试',
      dataset_id: 'bank-reference',
      model_id: 'bank-logistic-v1',
      label: 'y',
      samples: 250,
      sweep: false,
      scenarios: [{ id: 'shift', type: 'mean_shift', field: 'duration', strength: 20 }],
    },
  })
  expect(submitted.status()).toBe(202)
  const { id } = await submitted.json()
  const path = `/api/experiments/${id}`
  await expect.poll(async () => (await (await request.get(path)).json()).status).toBe('completed')
  const rules: Rules = await (await request.get('/api/rules')).json()
  let stage: 'legacy' | 'alerts' | 'failed' | 'conflict' | 'verified' = 'legacy'
  await page.route(`**${path}`, async (route) => {
    const experiment: Experiment = await (await route.fetch()).json()
    const cal = experiment.result!.calibration
    const psi = cal.families.psi
    const candidate = {
      threshold: 0.5,
      tp: 2,
      fp: 0,
      fn: 0,
      tn: 2,
      recall: 1,
      precision: 1,
      falseAlarm: 0,
      missRate: 0,
      f1: 1,
    }
    psi.best = candidate
    if (stage === 'legacy') {
      delete cal.screening
      psi.rows = [
        { ...candidate, threshold: 0.2, fp: 9, tn: 2, falseAlarm: 9 / 11 },
        { ...candidate, fp: 4, tn: 7, falseAlarm: 4 / 11 },
      ]
    } else {
      psi.rows = [0.1, 0.15, rules.warning, 0.25, 0.3, 0.4, 0.5, 0.6].map((threshold) => ({
        ...candidate,
        threshold,
      }))
      psi.candidate = candidate
      psi.validation = candidate
      if (stage === 'failed') {
        psi.best = null
        psi.validation = {
          ...candidate,
          tp: 0,
          fn: 2,
          recall: 0,
          precision: null,
          missRate: 1,
          f1: 0,
        }
        psi.reason = '复测组未同时达到检出率和告警率门槛。'
      } else if (stage === 'alerts') {
        psi.candidate = null
        psi.validation = null
        psi.best = null
        psi.rows = [
          { ...candidate, threshold: 0.2, tp: 3, fp: 9, tn: 0, falseAlarm: 1 },
          { ...candidate, tp: 3, fp: 7, tn: 2, falseAlarm: 7 / 9 },
        ]
        psi.reason = '选阈组未同时达到检出率和告警率门槛。'
      } else psi.reason = null
    }
    await route.fulfill({ json: experiment })
  })
  await page.route('**/api/rules', (route) => {
    const json =
      route.request().method() === 'PUT'
        ? route.request().postDataJSON()
        : { ...rules, critical: stage === 'verified' ? 0.6 : 0.3 }
    return route.fulfill({ json })
  })
  await page.addInitScript((currentId) => {
    localStorage.setItem('ds-workspace-v1', JSON.stringify({ currentId }))
  }, id)
  await page.goto('/#/?tab=calibration')
  const apply = page.getByRole('button', { name: '采用候选阈值' })
  const legacyNotice = page.getByText(/历史实验未经过留出复测/)
  const candidateCard = page.locator('section.panel').filter({
    has: page.getByRole('heading', { name: '没有通过复测的候选' }),
  })
  await expect(candidateCard.getByText(/历史实验未经过留出复测/)).toBeVisible()
  await expect(candidateCard.getByText('PSI ≥ 0.5', { exact: true })).toBeVisible()
  await expect(candidateCard.getByText('正常场景告警 4/11', { exact: true })).toBeVisible()
  await expect(apply).toHaveCount(0)
  await page.getByRole('button', { name: 'KS / 卡方 p 值', exact: true }).click()
  await expect(candidateCard.getByText(/历史实验未经过留出复测/)).toBeVisible()
  await page.getByRole('button', { name: '缺失率', exact: true }).click()
  await expect(candidateCard.getByText('试跑起点（未验证）', { exact: true })).toBeVisible()
  await expect(candidateCard.getByText('缺失率 > 0.1', { exact: true })).toBeVisible()

  stage = 'alerts'
  await page.reload()
  const failure = candidateCard.getByText('正常场景告警率最低', { exact: true }).locator('..')
  await expect(failure).toContainText('77.8%')
  await expect(failure).toContainText('要求 ≤ 25%')
  await expect(candidateCard.getByText('比当前 0.20 更严格')).toBeVisible()
  const severity = candidateCard.getByText(/试跑时 PSI 严重阈值自动调到 0\.6/)
  await expect(severity).toBeHidden()
  await candidateCard.getByRole('button', { name: '展开原因' }).click()
  await expect(severity).toBeVisible()
  await expect(candidateCard.getByText(/选阈组有 3 个 F1 下降达标场景和\s+9 个未达标场景/)).toBeVisible()
  await candidateCard.getByRole('button', { name: '收起原因' }).click()
  await expect(severity).toBeHidden()

  stage = 'failed'
  await page.reload()
  await expect(legacyNotice).toHaveCount(0)
  const retestFailure = candidateCard.getByText('复测组检出率', { exact: true }).locator('..')
  await expect(retestFailure).toContainText('0%')
  await expect(retestFailure).toContainText('要求 ≥ 50%')
  await candidateCard.getByRole('button', { name: '展开原因' }).click()
  await expect(candidateCard.getByText(/复测组检出 0\/2/)).toBeVisible()
  await expect(apply).toHaveCount(0)

  stage = 'conflict'
  await page.reload()
  await expect(page.getByText(/此候选值须低于当前 PSI 严重阈值 0\.3/)).toBeVisible()
  await expect(apply).toHaveCount(0)

  stage = 'verified'
  await page.reload()
  const verifiedCard = page.locator('section.panel').filter({
    has: page.getByRole('heading', { name: '模拟候选阈值' }),
  })
  await expect(verifiedCard.getByText('PSI ≥ 0.5', { exact: true })).toBeVisible()
  await expect(verifiedCard.locator('+ .grid.two').getByRole('heading', { name: '阈值权衡曲线' })).toBeVisible()
  const thresholds = page.getByRole('region', { name: '阈值检测结果表' })
  const thresholdRows = thresholds.locator('tbody tr')
  const currentRow = thresholdRows.filter({ has: page.getByText('当前', { exact: true }) })
  await expect(thresholdRows).toHaveCount(3)
  await expect(currentRow).toContainText('≥ 0.20')
  await expect(thresholdRows.filter({ hasText: '复测通过' })).toContainText('≥ 0.50')
  await page.getByRole('button', { name: '展开全部 8 个阈值' }).click()
  await expect(thresholdRows).toHaveCount(8)
  await page.getByRole('button', { name: '收起阈值' }).click()
  await expect(thresholdRows).toHaveCount(3)
  const saved = page.waitForRequest(
    (req) => req.method() === 'PUT' && req.url().endsWith('/api/rules'),
  )
  await apply.click()
  expect((await saved).postDataJSON()).toEqual({ ...rules, warning: 0.5, critical: 0.6 })
  await expect(page.getByText('监控规则已保存', { exact: true })).toBeVisible()
  await expect(verifiedCard.getByRole('button', { name: '已采用' })).toBeDisabled()
  await expect(verifiedCard.getByRole('link', { name: '查看监控规则' })).toBeVisible()
  await expect(currentRow).toContainText('≥ 0.50')
  await page.getByRole('button', { name: '缺失率', exact: true }).click()
  await page.getByRole('button', { name: 'PSI', exact: true }).click()
  await expect(apply).toBeEnabled()

  stage = 'legacy'
  await page.reload()
  const trialResponse = page.waitForResponse(
    (res) => res.request().method() === 'POST' && res.url().endsWith('/api/experiments'),
  )
  await page.getByRole('button', { name: '用此阈值试跑', exact: true }).click()
  const response = await trialResponse
  expect(response.status()).toBe(202)
  const trial: Experiment = await response.json()
  expect(trial.request.rules).toMatchObject({ warning: 0.5, critical: 0.6 })
  expect(trial.request.dataset_id).toBe('bank-reference')
  await expect
    .poll(async () => (await (await request.get(`/api/experiments/${trial.id}`)).json()).status)
    .toBe('completed')
  expect(await (await request.get('/api/rules')).json()).toEqual(rules)
})

test('展示校准缺口并从真实批次采用字段缺失率规则', async ({ page, request }) => {
  const submitted = await request.post('/api/experiments', {
    data: {
      name: '真实批次校准页面测试',
      dataset_id: 'bank-reference',
      model_id: 'bank-logistic-v1',
      label: 'y',
      samples: 260,
      scenarios: [{ id: 'miss', type: 'missing', field: 'duration', strength: 50 }],
    },
  })
  expect(submitted.status()).toBe(202)
  const { id } = await submitted.json()
  const path = `/api/experiments/${id}`
  await expect.poll(async () => (await (await request.get(path)).json()).status).toBe('completed')
  const rules: Rules = await (await request.get('/api/rules')).json()
  await page.addInitScript((currentId) => {
    localStorage.setItem('ds-workspace-v1', JSON.stringify({ currentId }))
  }, id)

  const batches: CalibrationBatch[] = Array.from({ length: 8 }, (_, i) => ({
    id: `batch-${i}`,
    name: `样本批次 ${i}`,
    datasetName: null,
    createdAt: new Date(Date.UTC(2025, 0, i + 1)).toISOString(),
    rows: 300,
    f1Drop: i % 2 ? 0.08 : 0,
    predictionDelta: i % 2 ? -0.31 : 0,
    actualDelta: 0.02,
    probabilityDistance: 0.07,
  }))
  const candidate = {
    threshold: 0.3,
    tp: 2,
    fp: 0,
    fn: 0,
    tn: 2,
    recall: 1,
    precision: 1,
    falseAlarm: 0,
    missRate: 0,
    f1: 1,
  }
  const report = {
    rows: [candidate],
    count: 4,
    best: candidate,
    candidate,
    validation: candidate,
    reason: null,
  }
  const calibration: CalibrationResult = {
    available: true,
    families: {
      missing: report,
      prediction_change: { ...report, previousValidation: { ...candidate, threshold: 0.15 } },
    },
    predictionReplay: { ...candidate, threshold: 0.15, tp: 4, tn: 4, skipped: 0 },
    missingFields: { duration: report },
    psiPerformance: { ...report, field: 'age' },
    screening: {
      source: 'batches',
      splitMethod: 'chronological',
      tuningAffected: 2,
      validationAffected: 2,
      tuningSamples: 4,
      validationSamples: 4,
      affectedBatches: 4,
      otherBatches: 4,
      minScenariosPerClass: 2,
      minRecall: 0.5,
      maxFalseAlarm: 0.25,
    },
  }
  await page.route(`**${path}/calibration-batches`, async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: batches })
    expect(route.request().postDataJSON()).toEqual({ experiment_ids: batches.map(({ id }) => id) })
    return route.fulfill({ json: calibration })
  })
  try {
    await page.goto('/#/?tab=calibration')
    const experiment = await (await request.get(path)).json()
    await expect(page.locator('.calibration-guide-row')).toContainText(
      `实验运行时规则 · PSI 预警 ≥ ${experiment.request.rules.warning}`,
    )
    await page.getByRole('button', { name: '缺失率', exact: true }).click()
    await expect(page.getByText(/选阈组达标场景 \d+\/2、未达标 \d+\/2/)).toBeVisible()
    await page.getByRole('button', { name: '真实批次校准', exact: true }).click()
    await page.getByRole('button', { name: '全选批次' }).click()
    await expect(page.locator('.batch-table tbody tr').first()).toContainText('选阈组')
    await expect(page.locator('.batch-table tbody tr').last()).toContainText('复测组')
    await expect(page.locator('.batch-table tbody tr').last()).toContainText('-31.00pp')
    await page.getByRole('button', { name: '清空选择' }).click()
    await expect(page.getByRole('button', { name: '评估已选批次' })).toBeDisabled()
    for (const { name } of batches)
      await page.getByRole('checkbox', { name: `选择 ${name}` }).check()
    await expect(page.getByText(/已选 4 个 F1 下降达标、4 个未达标批次/)).toBeVisible()
    await page.getByRole('button', { name: '评估已选批次' }).click()
    await expect(page.getByText('检出 4/4', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: '预测正类比例变化', exact: true }).click()
    await expect(page.getByText(/其他模型也会使用此阈值/)).toBeVisible()
    await expect(page.getByLabel('同组复测对比')).toContainText('实验原阈值 · 15.0pp')
    await expect(page.getByLabel('同组复测对比')).toContainText('候选阈值 · 30.0pp')
    await page.getByRole('button', { name: '采用候选阈值' }).click()
    await expect.poll(async () => (await (await request.get('/api/rules')).json()).prediction_change).toBe(0.3)
    await page.getByRole('button', { name: '缺失率', exact: true }).click()
    await page.getByLabel('缺失率校准范围').selectOption('duration')
    await expect(page.getByText('已通过留出复测', { exact: true })).toBeVisible()
    await expect(page.getByText(/保存到 .* 的 duration 字段规则/)).toBeVisible()
    await page.getByRole('button', { name: '采用候选阈值' }).click()
    await expect(page.getByText('监控规则已保存', { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: '已采用' })).toBeDisabled()
    await expect(page.getByRole('region', { name: '阈值检测结果表' }).getByText('当前', { exact: true })).toBeVisible()
    const saved: Rules = await (await request.get('/api/rules')).json()
    expect(saved.missing).toBe(rules.missing)
    expect(saved.field_missing).toEqual([
      {
        dataset_id: 'bank-reference',
        model_id: 'bank-logistic-v1',
        field: 'duration',
        threshold: 0.3,
      },
    ])
    await page.getByRole('button', { name: 'PSI', exact: true }).click()
    await expect(page.getByRole('heading', { name: '单字段 PSI 性能预警' })).toBeVisible()
    await page.getByRole('button', { name: '采用单字段 PSI 阈值' }).click()
    await expect
      .poll(async () => (await (await request.get('/api/rules')).json()).psi_performance)
      .toEqual([
        {
          dataset_id: 'bank-reference',
          model_id: 'bank-logistic-v1',
          field: 'age',
          threshold: 0.3,
        },
      ])
    await expect(page.getByRole('button', { name: '已采用' })).toBeDisabled()
    await page.getByRole('button', { name: '模拟压力校准', exact: true }).click()
    await page.getByRole('button', { name: '真实批次校准', exact: true }).click()
    const adoptPerformance = page.getByRole('button', { name: '采用单字段 PSI 阈值' })
    await expect(adoptPerformance).toBeEnabled()
    await adoptPerformance.click()
    await page.getByRole('link', { name: '查看监控规则', exact: true }).click()
    await expect(page.getByRole('heading', { name: '字段缺失率规则' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '单字段 PSI 性能预警规则' })).toBeVisible()
    await page.getByRole('button', { name: '移除', exact: true }).click()
    await page.getByRole('button', { name: '移除 PSI 性能预警', exact: true }).click()
    await page.getByRole('button', { name: '保存规则', exact: true }).click()
    await expect
      .poll(async () => (await (await request.get('/api/rules')).json()).field_missing)
      .toEqual([])
  } finally {
    await request.put('/api/rules', { data: rules })
  }
})

test('ROC 悬停识别两条曲线，重合时隐藏读数', async ({ page, request }) => {
  const submitted = await request.post('/api/experiments', {
    data: {
      name: 'ROC 悬停测试',
      dataset_id: 'bank-reference',
      model_id: 'bank-logistic-v1',
      label: 'y',
      samples: 250,
      sweep: false,
      scenarios: [{ id: 'shift', type: 'mean_shift', field: 'duration', strength: 20 }],
    },
  })
  expect(submitted.status()).toBe(202)
  const { id } = await submitted.json()
  const path = `/api/experiments/${id}`
  await expect.poll(async () => (await (await request.get(path)).json()).status).toBe('completed')
  await page.route(`**${path}`, async (route) => {
    const response = await route.fetch()
    const experiment = await response.json()
    const curve = (level: number, nearLevel: number) => [
      { x: 0, y: 0 },
      { x: 0.05, y: level },
      { x: 0.52, y: level },
      { x: 0.63, y: nearLevel },
      { x: 0.8, y: nearLevel },
      { x: 0.83, y: 0.9 },
      { x: 0.97, y: 0.9 },
      { x: 1, y: 1 },
    ]
    experiment.result.baseline.metrics.roc = curve(0.54, 0.9)
    for (const scenario of experiment.result.scenarios)
      scenario.evaluation.metrics.roc = curve(0.25, 0.894)
    await route.fulfill({ json: experiment })
  })
  await page.addInitScript((currentId) => {
    localStorage.setItem('ds-workspace-v1', JSON.stringify({ currentId }))
  }, id)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/#/?tab=results')

  await page.getByRole('button',{name:'模型性能',exact:true}).click()
  const plot = page.getByRole('img', { name: '基准与场景 ROC 曲线' })
  await plot.scrollIntoViewIfNeeded()
  const probe = await plot.evaluate((element, color) => {
    const canvas = element as HTMLCanvasElement
    const bounds = canvas.getBoundingClientRect()
    const pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data
    const rgb = color
      .slice(1)
      .match(/../g)!
      .map((hex) => Number.parseInt(hex, 16))
    function coloredRows(fraction: number) {
      const x = Math.floor(canvas.width * fraction)
      const rows: number[] = []
      for (let y = 0; y < canvas.height; y++) {
        for (let dx = -6; dx <= 6; dx++) {
          const offset = (y * canvas.width + x + dx) * 4
          if (
            pixels[offset + 3] > 200 &&
            rgb.every((value, c) => Math.abs(pixels[offset + c] - value) < 4)
          ) {
            rows.push(bounds.y + ((y + 0.5) / canvas.height) * bounds.height)
            break
          }
        }
      }
      return rows
    }
    const separated = coloredRows(0.31)
    const nearby = coloredRows(0.74)
    const overlapping = coloredRows(0.89)
    return {
      x: bounds.x + bounds.width * 0.31,
      baseline: separated[0]!,
      scenario: separated.at(-1)!,
      nearX: bounds.x + bounds.width * 0.74,
      nearY: (nearby[0]! + nearby.at(-1)!) / 2,
      overlapX: bounds.x + bounds.width * 0.89,
      overlapY: overlapping[0]!,
    }
  }, chartPalette.auc)
  expect(probe.scenario - probe.baseline).toBeGreaterThan(35)
  const tooltip = page.getByRole('tooltip')
  await page.mouse.move(probe.x, probe.baseline - 7)
  await expect(tooltip).toContainText('基准 AUC')
  await expect(tooltip).toContainText('召回率 54.0%')
  await page.mouse.move(probe.x, probe.scenario + 7)
  await expect(tooltip).toContainText('场景 AUC')
  await expect(tooltip).toContainText('召回率 25.0%')
  await page.mouse.move(probe.nearX, probe.nearY)
  await expect(tooltip).toHaveCount(0)
  await page.mouse.move(probe.x, probe.baseline - 7)
  await expect(tooltip).toContainText('基准 AUC')
  await page.mouse.move(probe.overlapX, probe.overlapY)
  await expect(tooltip).toHaveCount(0)
})

test('运行进度停在已确认的位置，完成后平滑走到终点', async ({ page }) => {
  const id = 'progress-example'
  const base = {
    id,
    name: '进度测试',
    status: 'running',
    progress: 32,
    message: '已完成 1/4 个场景',
  }
  let finished = false
  await page.route('**/api/experiments', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    await route.fulfill({ status: 202, json: { ...base, status: 'queued', progress: 0 } })
  })
  await page.route(`**/api/experiments/${id}`, (route) =>
    route.fulfill({
      json: finished
        ? { ...base, status: 'completed', progress: 100, message: '实验已完成' }
        : base,
    }),
  )

  await page.goto('/')
  await page.getByRole('button', { name: '加载示例' }).click()
  await page.getByRole('button', { name: '运行压力测试', exact: true }).first().click()
  const progress = page.getByRole('progressbar', { name: '实验进度' })
  await expect(progress).toHaveAttribute('aria-valuenow', '32')
  await page.waitForResponse(`**/api/experiments/${id}`)
  await expect(progress).toHaveAttribute('aria-valuenow', '32')
  await expect(page.getByText('已完成 1/4 个场景')).toBeVisible()

  await page.evaluate(() => {
    const bar = document.querySelector('[role="progressbar"]')!
    const observer = new MutationObserver(() => {
      const value = Number(bar.getAttribute('aria-valuenow'))
      if (value > 32 && value < 100) document.body.dataset.progressAnimated = 'true'
      if (value === 100) observer.disconnect()
    })
    observer.observe(bar, { attributes: true, attributeFilter: ['aria-valuenow'] })
  })
  finished = true
  await expect(page.locator('.toast.success')).toContainText('实验已完成，结果已保存到本机')
  await expect(page.locator('body')).toHaveAttribute('data-progress-animated', 'true')
  await expect(progress).toHaveCount(0)
})

test('标签与模型输入冲突时阻止运行，修正或加载示例后可以完成实验', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '加载示例', exact: true }).click()
  const label = page.locator('#label-select')
  const run = page.getByRole('button', { name: '运行压力测试', exact: true })
  const baseline = page.getByRole('button', { name: '配置基准数据', exact: true })
  const finish = page.getByRole('button', { name: '完成配置', exact: true })
  await baseline.click()
  await expect(label).toHaveValue('y')
  await label.selectOption('job')
  await expect(page.getByRole('alert')).toContainText('“job”是内置模型所需的输入特征')
  await finish.click()
  await expect(run).toBeDisabled()
  await page.reload()
  await expect(run).toBeDisabled()
  await baseline.click()
  await expect(label).toHaveValue('job')
  await page
    .getByRole('dialog')
    .getByRole('button', { name: '改用示例标签 y', exact: true })
    .click()
  await expect(label).toHaveValue('y')
  await finish.click()
  await expect(run).toBeEnabled()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await baseline.click()
  await label.selectOption('job')
  await expect(page.getByRole('alert')).toContainText('“job”是内置模型所需的输入特征')
  await finish.click()
  await expect(run).toBeDisabled()
  await page.getByRole('button', { name: '加载示例', exact: true }).click()
  await expect(run).toBeEnabled()
  await expect
    .poll(async () => (await (await page.request.get('/api/datasets')).json())[0].label)
    .toBe('y')
  await run.click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await page.getByRole('button', { name: '查看已保存结果', exact: true }).click()
  await expect(page.locator('#result-scenario option')).toHaveCount(13)
})

test('CSV 导入、字段画像、仅数据实验和无标签边界', async ({ page }) => {
  await page.goto('/#/datasets')
  await page.getByRole('button', { name: '导入 CSV', exact: true }).click()
  const csv =
    'value,group,label\n' +
    Array.from({ length: 60 }, (_, i) => `${i},${i % 2 ? 'a' : 'b'},${i % 2}`).join('\n')
  await page
    .locator('input[type=file]')
    .setInputFiles({ name: 'browser-test.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })
  await expect(page.getByRole('heading', { name: 'browser-test · 数据画像' })).toBeVisible()
  await page.locator('#dataset-label').selectOption('')
  await page.getByRole('button', { name: '保存设置' }).click()
  await page.getByRole('link', { name: '实验工作台', exact: true }).click()
  await page.getByRole('button', { name: '配置模型适配器', exact: true }).click()
  await expect(page.locator('#model-select option:checked')).toHaveText('仅分析数据漂移')
  await page.getByRole('button', { name: '完成配置', exact: true }).click()
  await page.getByRole('button', { name: '运行压力测试', exact: true }).click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await page.getByRole('button', { name: '结果分析' }).click()
  await expect(page.locator('.result-conclusion')).toContainText('有效真实标签')
  await expect(page.getByRole('heading', {name:'混淆矩阵'})).toHaveCount(0)
  await expect(page.getByRole('button',{name:/下一步：校准/})).toHaveCount(0)
  await page.getByRole('button', { name: '阈值校准', exact: false }).first().click()
  await expect(page.getByRole('heading', { name: '当前实验无法校准阈值' })).toBeVisible()
})

test('错误 CSV 有清晰提示，规则会校验并持久化', async ({ page }) => {
  await page.goto('/#/datasets')
  await page.getByRole('button', { name: '导入 CSV', exact: true }).click()
  await page
    .locator('input[type=file]')
    .setInputFiles({ name: 'bad.csv', mimeType: 'text/csv', buffer: Buffer.from('x,x\n1,2\n') })
  await expect(page.getByRole('alert')).toContainText('列名不能为空或重复')
  await page.getByRole('button', { name: '关闭', exact: true }).click()
  await page.getByRole('link', { name: '监控规则', exact: true }).click()
  await expect(page.getByText('新实验默认使用已保存规则。导出时可选择实验原始规则或工作区规则。', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: /当前生效规则|数据监控默认值|为你的模型校准阈值/ })).toHaveCount(0)
  await page.locator('#rule-warning').fill('0.19')
  await page.getByRole('button', { name: '保存规则', exact: true }).click()
  await expect(page.getByText('监控规则已保存')).toBeVisible()
  await page.reload()
  await expect(page.locator('#rule-warning')).toHaveValue('0.19')
})

test('移动端可用，无页面横向溢出或外部资源依赖', async ({ page }) => {
  const external: string[] = []
  page.on('request', (r) => {
    if (!r.url().startsWith('http://127.0.0.1:8010') && !r.url().startsWith('data:'))
      external.push(r.url())
  })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '漂移压力测试', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '展开菜单' }).click()
  await page.getByRole('link', { name: '模型', exact: true }).click()
  await expect(page.getByRole('heading', { name: '模型', exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  )
  await page.screenshot({ path: 'test-results/models-mobile.png', fullPage: true })
  await expect(page.locator('.workspace-select svg')).toHaveCount(0)
  await page.goto('/#/settings')
  await expect(page.getByText('把当前数据集、模型和场景切换回内置示例，已保存实验不受影响')).toBeVisible()
  const uploaded = await page.request.post('/api/datasets?role=reference', {
    multipart: {
      file: {
        name: 'backup-example.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from('x,label\n' + Array.from({ length: 30 }, (_, i) => `${i},${i % 2}\n`).join('')),
      },
    },
  })
  expect(uploaded.ok()).toBe(true)
  const datasetUrl = `/api/datasets/${(await uploaded.json()).id}`
  const backupDownload = page.waitForEvent('download')
  await page.getByRole('link', { name: '导出工作区', exact: true }).click()
  const backup = await backupDownload
  expect(backup.suggestedFilename()).toBe('driftsentinel-workspace.zip')
  expect((await page.request.delete(datasetUrl)).ok()).toBe(true)
  await page.getByRole('button', { name: '导入备份', exact: true }).click()
  const restore = page.getByRole('dialog', { name: '恢复工作区备份' })
  await expect(restore.getByRole('checkbox')).not.toBeChecked()
  const confirmRestore = restore.getByRole('button', { name: '恢复备份', exact: true })
  await expect(confirmRestore).toBeDisabled()
  await restore.getByLabel('工作区 ZIP').setInputFiles({
    name: backup.suggestedFilename(),
    mimeType: 'application/zip',
    buffer: await readFile(await backup.path()),
  })
  await confirmRestore.click()
  await expect(restore).toBeHidden()
  expect((await page.request.get(`${datasetUrl}/csv`)).ok()).toBe(true)
  const experiments: Experiment[] = await (await page.request.get('/api/experiments')).json()
  const clearHistory = page.getByRole('button', { name: '批量清理', exact: true })
  if (experiments.length) {
    await clearHistory.click()
    const confirmation = page.getByRole('dialog', { name: '批量清理历史实验' })
    await expect(confirmation).toContainText('包括实验参数和结果')
    await expect(confirmation).toContainText('确定清理吗？')
    await expect(confirmation.getByRole('button', { name: '确认清理', exact: true })).toBeVisible()
    await confirmation.getByRole('button', { name: '取消', exact: true }).click()
    await expect(confirmation).toBeHidden()
  } else {
    await expect(clearHistory).toBeDisabled()
  }
  await page.getByRole('button', { name: '重新载入示例实验', exact: true }).click()
  await page.getByRole('button', { name: '确认载入', exact: true }).click()
  await expect(page.getByText('已加载公开数据和示例模型，可以开始实验', { exact: true })).toBeVisible()
  expect((await (await page.request.get('/api/experiments')).json()).map((entry: Experiment) => entry.id))
    .toEqual(experiments.map((entry: Experiment) => entry.id))
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await page.screenshot({ path: 'test-results/settings-mobile.png', fullPage: true })
  expect(external).toEqual([])
})

test('登记并实际校验一个本地 Python 模型适配器', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: '加载示例' }).click()
  await page.getByRole('link', { name: '模型', exact: true }).click()
  await page.getByRole('button', { name: '接入模型', exact: true }).click()
  await page.getByLabel('接入方式').selectOption('adapter')
  await page.locator('#adapter-name').fill('Browser Test Adapter')
  await page.locator('#adapter-path').fill(resolve('tests/fixtures/local_adapter.py'))
  await page.locator('#positive-class').fill('yes')
  await page.locator('#negative-class').fill('no')
  await page.getByRole('checkbox').check()
  await page.getByRole('button', { name: '保存适配器', exact: true }).click()
  const card = page
    .locator('section.panel')
    .filter({ has: page.getByRole('heading', { name: 'Browser Test Adapter', exact: true }) })
  await expect(card).toContainText('待校验')
  await card.getByRole('button', { name: '校验输出', exact: true }).click()
  await expect(
    page.locator('.toast.success').getByText('模型校验通过：输出形状、类别和概率均有效'),
  ).toBeVisible()
  await expect(card).toContainText('predict_proba 可用')
  await expect(card.locator('.tag.ready')).toContainText('可用')
})

test('更换不匹配的基准后在模型页自动重新校验', async ({ page }) => {
  const csv =
    'delivery_days,returned\n' +
    Array.from({ length: 60 }, (_, i) => i + ',' + Number(i > 5)).join('\n')
  const datasetResponse = await page.request.post('/api/datasets?role=reference', {
    multipart: {
      file: {
        name: 'orders_baseline.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(csv),
      },
    },
  })
  expect(datasetResponse.ok(), await datasetResponse.text()).toBe(true)
  const baseline = await datasetResponse.json()
  const modelResponse = await page.request.post('/api/models', {
    data: {
      name: 'Baseline Guidance Model',
      path: resolve('tests/fixtures/baseline_adapter.py'),
      version: '1.0.0',
      positive_class: '1',
      negative_class: '0',
      consent: true,
    },
  })
  expect(modelResponse.ok(), await modelResponse.text()).toBe(true)
  const { id: modelId } = await modelResponse.json()
  await page.goto('/#/models')
  const modelCard = page
    .locator('.catalog-card')
    .filter({ has: page.getByRole('heading', { name: 'Baseline Guidance Model', exact: true }) })
  await modelCard.getByRole('button', { name: '校验输出', exact: true }).click()

  const guidance = modelCard.locator('.model-baseline-guidance')
  await expect(modelCard.locator('.tag.error')).toContainText('校验失败', { timeout: 45000 })
  await expect(page.locator('.toast.error')).toContainText('Bank Marketing · reference')
  await guidance.getByText('查看缺少的输入字段', { exact: true }).click()
  await expect(guidance.getByText('delivery_days', { exact: true })).toBeVisible()
  await guidance.getByRole('button', { name: '选择匹配的基准数据' }).click()

  const dialog = page.getByRole('dialog', { name: '配置基准数据' })
  const picker = dialog.getByLabel('基准数据集')
  await expect(picker).toHaveValue('bank-reference')
  await picker.selectOption(baseline.id)
  await dialog.getByRole('button', { name: '取消', exact: true }).click()
  await expect(page).toHaveURL(/#\/models$/)
  await expect(modelCard.locator('.tag.error')).toHaveText('校验失败')
  await guidance.getByRole('button', { name: '选择匹配的基准数据' }).click()
  await expect(picker).toHaveValue('bank-reference')
  await picker.selectOption(baseline.id)
  const [validation] = await Promise.all([
    page.waitForRequest((request) =>
      request.url().endsWith('/api/models/' + modelId + '/validate'),
    ),
    dialog.getByRole('button', { name: '完成配置并校验', exact: true }).click(),
  ])
  expect(validation.postDataJSON()).toEqual({ dataset_id: baseline.id })
  await expect(dialog).toBeHidden()
  await expect(page).toHaveURL(/#\/models$/)
  await expect(modelCard.locator('.tag.ready')).toHaveText('可用')
  await expect(guidance).toHaveCount(0)
})

test('选择并下载仅类别或支持概率的适配器模板', async ({ page }) => {
  await page.goto('/#/models')
  const templateOpener = page.getByRole('button', { name: /下载适配器模板/ })
  await templateOpener.click()
  const dialog = page.getByRole('dialog', { name: '下载适配器模板' })
  const reminder = page.getByRole('dialog', { name: '下载后请修改模型文件名' })
  await expect(dialog.getByRole('radio', { name: /^仅类别预测/ })).toBeChecked()
  await dialog.getByRole('button', { name: '下载模板', exact: true }).click()
  await expect(reminder.getByText('model.joblib', { exact: true })).toBeVisible()
  await expect(reminder.locator('.adapter-steps > li')).toHaveCount(4)
  await expect(reminder).toContainText('实际模型文件名（含扩展名）')
  await expect(reminder.locator('p').first()).toBeFocused()
  const [basic] = await Promise.all([
    page.waitForEvent('download'),
    reminder.getByRole('button', { name: '继续下载', exact: true }).click(),
  ])
  expect(basic.suggestedFilename()).toBe('model_adapter.py')
  const basicCode = await readFile((await basic.path())!, 'utf8')
  expect(basicCode).toContain('def predict(X):')
  expect(basicCode).not.toContain('predict_proba')
  await expect(reminder).not.toBeVisible()
  await expect(templateOpener).toBeFocused()

  await templateOpener.click()
  await dialog.getByRole('radio', { name: /^支持概率预测/ }).check()
  await expect(dialog).toContainText('有有效真实标签时可计算 AUC / ROC')
  await page.screenshot({ path: 'test-results/adapter-template-desktop.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  const downloadTemplate = dialog.getByRole('button', { name: '下载模板', exact: true })
  await downloadTemplate.click()
  await reminder.getByRole('button', { name: '返回选择', exact: true }).click()
  await expect(dialog.getByRole('radio', { name: /^支持概率预测/ })).toBeChecked()
  await expect(downloadTemplate).toBeFocused()
  await downloadTemplate.click()
  await expect(reminder.getByRole('button', { name: '继续下载', exact: true })).toBeVisible()
  await expect
    .poll(async () =>
      page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    )
    .toBe(true)
  await page.screenshot({ path: 'test-results/adapter-template-mobile.png', fullPage: true })
  const [proba] = await Promise.all([
    page.waitForEvent('download'),
    reminder.getByRole('button', { name: '继续下载', exact: true }).click(),
  ])
  expect(proba.suggestedFilename()).toBe('model_adapter_proba.py')
  const probaCode = await readFile((await proba.path())!, 'utf8')
  expect(probaCode).toContain('def predict(X):')
  expect(probaCode).toContain('def predict_proba(X):')
  expect(probaCode).toContain('return model.predict_proba(X)')
})

test('固定基准对比每日实际 CSV，无模型无标签、字段校验、历史与复现', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/')
  await page.getByRole('button', { name: '实际数据对比', exact: true }).click()
  const baseline = page.getByRole('button', { name: '配置基准数据', exact: true })
  const configureObserved = page.getByRole('button', { name: '配置待检测数据', exact: true })
  const finish = page.getByRole('button', { name: '完成配置', exact: true })
  const config = page.getByRole('button', { name: /检测配置/ })
  const run = page.getByRole('button', { name: '运行实际检测', exact: true })
  const savedResult = page.getByRole('button', { name: '查看已保存结果', exact: true })
  await expect(page.locator('.workflow-node-label')).toHaveText([
    '基准数据',
    '待检测数据',
    '模型适配器',
  ])
  await baseline.click()
  const reference =
    'value,group\n' +
    Array.from({ length: 60 }, (_, i) => `${i},${['a', 'b', 'c'][i % 3]}`).join('\n')
  await page.getByLabel('导入基准 CSV', { exact: true }).setInputFiles({
    name: 'daily-reference.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(reference),
  })
  await expect(page.locator('#dataset-select option:checked')).toHaveText('daily-reference')
  await page.locator('#label-select').selectOption('')
  const referenceId = await page.locator('#dataset-select').inputValue()
  await finish.click()
  await page.getByRole('button', { name: '配置模型适配器', exact: true }).click()
  await expect(page.locator('#model-select option:checked')).toHaveText('仅分析数据漂移')
  await finish.click()
  await configureObserved.click()
  await expect(page.getByRole('switch')).toHaveCount(0)
  const observed =
    'group,value,extra\n' + Array.from({ length: 90 }, (_, i) => `c,${1000 + i},today`).join('\n')
  await page.getByLabel('导入待检测 CSV', { exact: true }).setInputFiles({
    name: 'observed-today.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(observed),
  })
  await expect(page.locator('#current-dataset-select option:checked')).toContainText(
    'observed-today',
  )
  await expect(page.locator('#current-label-select option:checked')).toHaveText(
    '无 · 尚未获得真实结果',
  )
  await page.locator('#comparison-name').fill('每日真实数据检测')
  await finish.click()
  await expect(page.locator('.workflow-run-stats')).toContainText('90')
  await run.click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  const experimentSummary = page.locator('.experiment-summary')
  await expect(experimentSummary).toHaveCount(0)
  await savedResult.click()
  await expect(experimentSummary).toContainText('基准 daily-reference → 待检测 observed-today')
  await expect(experimentSummary).toHaveAttribute('title', /daily-reference（60 行）/)
  await expect(experimentSummary).toHaveAttribute('title', /observed-today（90 行）/)
  await expect(page.getByRole('heading', { name: '实际数据字段漂移' })).toBeVisible()
  await expect(page.getByText('待检测数据的额外字段未参与对比：extra')).toBeVisible()
  const driftReport = page.getByRole('region', { name: '字段漂移报告' })
  const valueField = driftReport.getByRole('button', { name: 'value', exact: true })
  await valueField.click()
  await expect(valueField).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('img', { name: 'value基准和待检测分布柱状图' })).toBeVisible()
  await expect(driftReport).toContainText('基准缺失率')
  await expect(driftReport).toContainText('待检测缺失率')
  await expect(driftReport).toContainText('BH 校正后 p 值')
  await valueField.click()
  await expect(valueField).toHaveAttribute('aria-expanded', 'false')
  await page.getByRole('button', { name: '阈值校准', exact: false }).first().click()
  await expect(page.getByText('单次实际数据对比不自动校准阈值。', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: '报告与导出', exact: false }).click()
  await page.getByRole('button', { name: /展开全部（\d+ 行）/ }).click()
  await expect(page.locator('.code-block')).toContainText('observed-today')
  await page.getByRole('link', { name: /实验历史/ }).click()
  const row = page
    .locator('tr')
    .filter({ has: page.getByRole('button', { name: '每日真实数据检测', exact: true }) })
  await expect(row).toContainText('daily-reference')
  await expect(row).toContainText('observed-today')
  await page.getByRole('button', { name: '展开趋势' }).click()
  await clickTrendPoint(page, /实际数据对比 · 需关注字段数/, chartPalette.psi)
  await expect(page.getByRole('heading', { name: '实验报告' })).toBeVisible()
  await expect(page).toHaveURL(/tab=report/)
  await page.getByRole('link', { name: /实验历史/ }).click()
  await row.getByRole('button', { name: '复现实验', exact: true }).click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await savedResult.click()
  await expect(experimentSummary).toContainText('observed-today', {
    timeout: 45000,
  })
  await page.reload()
  await config.click()
  await baseline.click()
  await expect(page.locator('#dataset-select')).toHaveValue(referenceId)
  await finish.click()
  await savedResult.click()
  await expect(experimentSummary).toContainText('observed-today')
  // A new batch keeps the reference but requires new observations.
  await page.getByRole('button',{name:'检测下一批数据'}).click()
  await expect(page.locator('#current-dataset-select')).toHaveValue('')
  await expect(page.locator('.workflow-inputs')).toContainText('daily-reference')
  await expect(run).toBeDisabled()
  const invalid = reference.replace('value,group', 'wrong,group')
  await page.getByLabel('导入待检测 CSV', { exact: true }).setInputFiles({
    name: 'missing-field.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(invalid),
  })
  await expect(
    page.getByRole('dialog').getByText('待检测数据缺少基准特征字段：value', { exact: true }),
  ).toBeVisible()
  await finish.click()
  await expect(run).toBeDisabled()
  await configureObserved.click()
  await page.getByLabel('导入待检测 CSV', { exact: true }).setInputFiles({
    name: 'observed-tomorrow.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(reference),
  })
  await expect(page.locator('#current-dataset-select option:checked')).toContainText(
    'observed-tomorrow',
  )
  await page.locator('#comparison-name').fill('次日真实数据检测')
  await finish.click()
  await baseline.click()
  await expect(page.locator('#dataset-select')).toHaveValue(referenceId)
  await finish.click()
  await run.click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await savedResult.click()
  await expect(experimentSummary).toContainText('observed-tomorrow', {
    timeout: 45000,
  })
  await page.reload()
  await expect(experimentSummary).toContainText('observed-tomorrow')
  await page.screenshot({ path: 'test-results/real-comparison-desktop.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.reload()
  await expect(experimentSummary).toContainText('observed-tomorrow')
  await expect
    .poll(async () =>
      page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    )
    .toBe(true)
  await page.screenshot({ path: 'test-results/real-comparison-mobile.png', fullPage: true })
  expect(errors).toEqual([])
})
