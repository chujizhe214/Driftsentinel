import { test, expect } from '@playwright/test'

test('配置字段、检测前检查、真实批次去重与热力图联动', async ({ page, request }) => {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/#/datasets')
  await page.getByRole('button', { name: '收起侧栏' }).click()
  await page.reload()
  await page.getByRole('button', { name: '展开侧栏' }).click()
  await page.getByRole('button', { name: '导入 CSV', exact: true }).click()
  const csv = (name: string, index: number) => ({
    name: name + '.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'key,tier,value,channel,visits,amount\n' +
        Array.from({ length: 240 }, (_, i) =>
          [
            i,
            i % 4,
            i + index * 8,
            i % 3 ? 'web' : 'app',
            (i % 25) + (index % 3),
            (i % 40) + (index >= 4 ? index : 0),
          ].join(','),
        ).join('\n'),
    ),
  })
  await page.locator('input[type=file]').setInputFiles(csv('基准样本', 0))
  await page.getByLabel('key 检测设置').selectOption('id')
  await page.getByLabel('tier 检测设置').selectOption('categorical')
  const saved = page.waitForResponse((r) => r.request().method() === 'PATCH')
  await page.getByRole('button', { name: '保存设置' }).click()
  const dataset = await (await saved).json()
  expect(dataset.field_settings).toEqual({ key: 'id', tier: 'categorical' })
  await page.getByRole('link', { name: '实验工作台', exact: true }).click()
  await page.getByRole('button', { name: '配置漂移场景' }).click()
  await page.getByLabel('数值均值偏移强度百分比').fill('24.5')
  await expect(page.getByRole('slider').first()).toHaveValue('24.5')
  await page.getByRole('button', { name: '数值均值偏移添加同强度字段' }).click()
  await expect(page.getByLabel('数值均值偏移强度百分比').nth(1)).toHaveValue('24.5')
  await page.getByRole('button', { name: '完成配置' }).click()
  await page.getByRole('button', { name: '实际数据对比', exact: true }).click()
  await page.getByRole('button', { name: '配置待检测数据' }).click()
  const transfer=await page.evaluateHandle((payload)=>{
    const data=new DataTransfer()
    data.items.add(new File([payload],'批次01.csv',{type:'text/csv'}))
    return data
  },csv('批次01',1).buffer.toString())
  await page.getByRole('button',{name:'导入待检测 CSV',exact:true}).dispatchEvent('drop',{dataTransfer:transfer})
  await expect(page.getByRole('dialog')).toContainText('5 个检测字段匹配')
  const first = await page.locator('#current-dataset-select').inputValue()
  const ids: string[] = []
  const resources = [first, dataset.id]
  try {
    for (const n of [1, 1, 2, 3, 4, 5, 6]) {
      const current =
        n === 1
          ? first
          : (
              await (
                await request.post('/api/datasets?role=current', {
                  multipart: { file: csv('批次0' + n, n) },
                })
              ).json()
            ).id
      if (n > 1) resources.push(current)
      const response = await request.post('/api/experiments', {
        data: {
          mode: 'compare',
          dataset_id: dataset.id,
          current_dataset_id: current,
          name: '趋势测试 ' + n,
        },
      })
      expect(response.status()).toBe(202)
      const { id } = await response.json()
      ids.push(id)
      await expect
        .poll(async () => (await (await request.get('/api/experiments/' + id)).json()).status)
        .toBe('completed')
      if (ids.length === 1) {
        await page.goto('/#/trends')
        const status = page.locator('.heat.single td button').first()
        await expect(status).toBeVisible()
        expect((await status.boundingBox())!.width).toBeLessThanOrEqual(142)
        await page.screenshot({ path: 'test-results/single.png', fullPage: true, style: '.toast-stack { visibility: hidden }' })
        await page.goto('/#/history')
      }
    }
    await page.goto('/#/compare')
    await page.reload()
    const experiment = page.locator('main select').first()
    await expect(experiment.locator(`option[value="${ids[0]}"]`)).toHaveCount(1)
    await experiment.click()
    await page.screenshot({ path: 'test-results/options.png' })
    await page.keyboard.press('Escape')
    await experiment.selectOption(ids[0])
    await expect(experiment).toHaveValue(ids[0])
    await page.goto('/#/trends')
    await expect(page.locator('.heat tbody tr')).toHaveCount(5)
    await expect(page.locator('.heat.single')).toHaveCount(0)
    await expect(page.locator('.heat tbody tr').first().locator('td')).toHaveCount(6)
    await page.getByLabel('搜索趋势字段').fill('tier')
    await expect(page.locator('.heat tbody tr')).toHaveCount(1)
    await page.locator('.heat td button').first().click()
    await expect(page.locator('.info-strip')).toContainText('批次01')
    await page.getByLabel('搜索趋势字段').clear()
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.locator('.heat tbody').getByRole('button', { name: 'value', exact: true }).click()
    await expect(page.getByRole('combobox',{name:'趋势字段'})).toHaveValue('value')
    await page.screenshot({ path: 'test-results/trends.png', fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.getByRole('button', { name: /查看该批实验/ }).click()
    await expect(page.locator('.experiment-summary')).toContainText('批次01')
    expect(errors).toEqual([])
  } finally {
    for (const id of ids) await request.delete('/api/experiments/' + id)
    for (const id of resources) await request.delete('/api/datasets/' + id)
  }
})
