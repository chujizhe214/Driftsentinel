import { expect, test } from '@playwright/test'

test('首屏运行、模板持久化、历史隔离和可比性检查', async ({ page, request }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.goto('/')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  await expect(button('运行压力测试')).toBeInViewport({ ratio: 1 })
  await button('实验模板').click()
  await page.getByLabel('模板名称').fill('稳定性复测')
  await button('保存为模板').click()
  await button('实际数据对比').click()
  await page.reload()
  await button('实验模板').click()
  await button('加载').click()
  await expect(button('运行压力测试')).toBeEnabled()
  await expect(page.getByText(/沿用保存的规则/)).toBeVisible()
  const ids: string[] = []
  try {
    for (const seed of [42, 42, 43]) {
      const submitted = await request.post('/api/experiments', {
        data: {
          name: '对比校验' + ids.length,
          dataset_id: 'bank-reference',
          model_id: 'bank-logistic-v1',
          label: 'y',
          samples: 250,
          sweep: false,
          seed,
          scenarios: [{ id: 'shift', type: 'mean_shift', field: 'duration', strength: 20 }],
        },
      })
      expect(submitted.status()).toBe(202)
      const { id } = await submitted.json()
      ids.push(id)
      await expect
        .poll(async () => (await (await request.get('/api/experiments/' + id)).json()).status)
        .toBe('completed')
    }
    await page.reload()
    await button('实际数据对比').click()
    const tabs = page.getByRole('navigation', { name: '实验流程' })
    const position = await tabs.boundingBox()
    await page.screenshot({ path: 'test-results/workflow-config.png', clip: { x: 222, y: 60, width: 1144, height: 170 } })
    await page.locator('.recent-item').first().click()
    const picker = page.getByRole('combobox', { name: '切换实验' })
    await expect(picker).toBeVisible()
    expect(await tabs.boundingBox()).toEqual(position)
    for (const [index, name] of ['阈值校准', '报告与导出', '结果分析'].entries()) {
      await button(name).click()
      await picker.selectOption(ids[index])
      await expect(picker).toHaveValue(ids[index])
      await expect(button(name)).toHaveAttribute('aria-pressed', 'true')
      expect(await tabs.boundingBox()).toEqual(position)
    }
    await expect(page.getByRole('heading', { name: '漂移压力测试' })).toBeVisible()
    await page.screenshot({ path: 'test-results/workflow-results.png', clip: { x: 222, y: 60, width: 1144, height: 170 } })
    await button('实验详情说明').click()
    await expect(page.getByRole('tooltip')).toContainText('模型：')
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 390, height: 844 })
    const mobilePosition = await tabs.boundingBox()
    await button('场景配置').click()
    await expect(button('运行实际检测')).toBeVisible()
    expect(await tabs.boundingBox()).toEqual(mobilePosition)
    await button('结果分析').click()
    await expect(picker).toHaveValue(ids[2])
    await page.setViewportSize({ width: 1366, height: 768 })
    await expect(button('运行实际检测')).toHaveCount(0)
    await page.getByLabel('搜索场景或字段').fill('impossible')
    await expect(page.getByText('未找到匹配的场景')).toBeVisible()
    await button('场景配置').click()
    await expect(button('运行实际检测')).toBeVisible()
    await page.getByRole('link', { name: '实验对比' }).click()
    const selects = page.locator('.page-content select')
    await selects.nth(0).selectOption(ids[0])
    await selects.nth(1).selectOption(ids[1])
    await expect(page.getByText('相同场景的表现')).toBeVisible()
    await expect(page.getByRole('img', { name: '相同扰动场景的指标对比' })).toBeVisible()
    await selects.nth(1).selectOption(ids[2])
    await expect(page.locator('.info-strip')).toContainText('随机种子')
    await expect(page.getByText('相同场景的表现')).toHaveCount(0)
  } finally {
    for (const id of ids) await request.delete('/api/experiments/' + id)
  }
})
