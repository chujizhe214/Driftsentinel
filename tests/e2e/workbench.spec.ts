import { test, expect } from '@playwright/test'
import type { Page } from '@playwright/test'
import { resolve } from 'node:path'
import { readFile } from 'node:fs/promises'
import { chartPalette } from '../../src/chartPalette'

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

test('完整实验：配置、计算、分布、校准、报告、历史与复现', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '漂移压力测试', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '加载示例' }).click()
  await page.getByRole('button', { name: '配置漂移场景', exact: true }).click()
  await expect(page.getByRole('switch')).toHaveCount(5)
  await page.getByRole('switch', { name: '极端值注入', exact: true }).click()
  await page.getByRole('checkbox', { name: /增加多字段组合压力场景/ }).check()
  await page.getByRole('button', { name: '完成配置', exact: true }).click()
  await expect(page.locator('.workflow-run-stats')).toContainText('17')
  await page.getByRole('button', { name: '运行压力测试', exact: true }).click()
  await expect(
    page.locator('.toast.success').getByText('实验已完成，结果已保存到本机'),
  ).toBeVisible({ timeout: 45000 })
  await expect(page.locator('#result-scenario')).toHaveCount(0)
  await page.getByRole('button', { name: '查看已保存结果', exact: true }).click()
  await expect(page.locator('#result-scenario option')).toHaveCount(17)
  await expect(page.getByRole('heading', { name: '分层结论' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '混淆矩阵', exact: true })).toBeVisible()
  const driftReport = page.getByRole('region', { name: '字段漂移报告' })
  const duration = driftReport.getByRole('button', { name: 'duration', exact: true })
  await duration.click()
  await expect(duration).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('img', { name: 'duration基准和场景分布柱状图' })).toBeVisible()
  const currentDistribution = driftReport.getByRole('button', { name: '当前场景', exact: true })
  await currentDistribution.click()
  await expect(currentDistribution).toHaveAttribute('aria-pressed', 'false')
  await duration.click()
  await expect(duration).toHaveAttribute('aria-expanded', 'false')
  await page.getByRole('button', { name: '阈值校准', exact: false }).first().click()
  await expect(page.getByRole('heading', { name: '各阈值的实际检测结果' })).toBeVisible()
  await page.getByRole('button', { name: '报告与导出', exact: false }).click()
  await page.getByRole('button', { name: 'JSON', exact: true }).click()
  await expect(page.locator('.code-block')).toContainText('"schema_version"')
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: '下载 JSON', exact: true }).click()
  expect((await downloaded).suggestedFilename()).toMatch(/\.json$/)
  await page.reload()
  await expect(page.locator('.code-block')).toContainText('model_name')
  await page.getByRole('link', { name: /实验历史/ }).click()
  await expect(
    page.getByRole('button', { name: /Bank Marketing · 稳定性实验/ }).first(),
  ).toBeVisible()
  await page.getByRole('button', { name: '查看报告', exact: true }).click()
  await expect(page.getByRole('heading', { name: '实验报告' })).toBeVisible()
  await expect(page).toHaveURL(/tab=report/)
  await page.getByRole('link', { name: /实验历史/ }).click()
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
  await expect(page.getByText('03 · 性能变化 无法确认')).toBeVisible()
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

test('选择并下载仅类别或支持概率的适配器模板', async ({ page }) => {
  await page.goto('/#/models')
  await page.getByRole('button', { name: '适配器模板', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '下载适配器模板' })
  const reminder = page.getByRole('dialog', { name: '下载后请修改模型文件名' })
  await expect(dialog.getByRole('radio', { name: /^仅类别预测/ })).toBeChecked()
  await dialog.getByRole('button', { name: '下载模板', exact: true }).click()
  await expect(reminder.getByText('model.joblib', { exact: true })).toBeVisible()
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
  await expect(page.getByRole('button', { name: '适配器模板', exact: true })).toBeFocused()

  await page.getByRole('button', { name: '适配器模板', exact: true }).click()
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
  await expect(page.locator('.comparison-identity')).toHaveCount(0)
  await savedResult.click()
  await expect(page.locator('.comparison-identity')).toContainText('待检测：observed-today', {
    timeout: 45000,
  })
  await expect(page.locator('.comparison-identity')).toContainText('60 行')
  await expect(page.locator('.comparison-identity')).toContainText('90 行')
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
  await expect(page.locator('.code-block')).toContainText('observed-today')
  await page.getByRole('link', { name: /实验历史/ }).click()
  const row = page
    .locator('tr')
    .filter({ has: page.getByRole('button', { name: '每日真实数据检测', exact: true }) })
  await expect(row).toContainText('daily-reference')
  await expect(row).toContainText('observed-today')
  await clickTrendPoint(page, /实际数据对比 · 需关注字段数/, chartPalette.psi)
  await expect(page.getByRole('heading', { name: '实验报告' })).toBeVisible()
  await expect(page).toHaveURL(/tab=report/)
  await page.getByRole('link', { name: /实验历史/ }).click()
  await row.getByRole('button', { name: '复现实验', exact: true }).click()
  await expect(page.getByText('实验已完成，结果已保存到本机')).toBeVisible({ timeout: 45000 })
  await savedResult.click()
  await expect(page.locator('.comparison-identity')).toContainText('observed-today', {
    timeout: 45000,
  })
  await page.reload()
  await config.click()
  await baseline.click()
  await expect(page.locator('#dataset-select')).toHaveValue(referenceId)
  await finish.click()
  await savedResult.click()
  await expect(page.locator('.comparison-identity')).toContainText('observed-today')
  // Invalid current columns never change the fixed reference or enable a run.
  await config.click()
  await configureObserved.click()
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
  await expect(page.locator('.comparison-identity')).toContainText('observed-tomorrow', {
    timeout: 45000,
  })
  await page.reload()
  await expect(page.locator('.comparison-identity')).toContainText('observed-tomorrow')
  await page.screenshot({ path: 'test-results/real-comparison-desktop.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.reload()
  await expect(page.locator('.comparison-identity')).toContainText('observed-tomorrow')
  await expect
    .poll(async () =>
      page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    )
    .toBe(true)
  await page.screenshot({ path: 'test-results/real-comparison-mobile.png', fullPage: true })
  expect(errors).toEqual([])
})
