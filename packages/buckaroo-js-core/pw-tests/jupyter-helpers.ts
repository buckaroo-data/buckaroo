import { APIRequestContext, expect, Page } from '@playwright/test';

export async function waitForAgGrid(outputArea: any, timeout = 5000) {
  // Wait for ag-grid to be present and rendered
  await outputArea.locator('.ag-root-wrapper').first().waitFor({ state: 'attached', timeout });
  await outputArea.locator('.ag-cell').first().waitFor({ state: 'attached', timeout });
}

// A Shift+Enter that lands before the notebook has its kernel session does nothing (Notebook 7 opens a
// Select Kernel dialog instead), so wait until the page is connected to this notebook's kernel.
// Not execution_state: jupyter_server 1.x can leave it at 'starting' with the kernel connected.
export async function waitForKernelConnected(request: APIRequestContext, baseUrl: string, token: string, notebookName: string) {
  await expect.poll(async () => {
    const sessions: { path: string; kernel?: { connections?: number } }[] =
      await (await request.get(`${baseUrl}/api/sessions?token=${token}`)).json();
    return sessions.some((s) => s.path.endsWith(notebookName) && (s.kernel?.connections ?? 0) > 0);
  }, { timeout: 20_000 }).toBe(true);
  console.log('✅ Kernel connected');
}

// The checks each integration notebook makes once its cell has run, in JupyterLab or classic Notebook:
// the widget is on the page and its grid shows the notebook's DataFrame.
export async function expectBuckarooGrid(page: Page, notebookName: string) {
  // Wait for the widget instead of checking once after a fixed sleep: a kernel's first cell in a
  // freshly installed environment can take seconds. Whole page, since the widget may be in a
  // different output area than expected.
  const started = Date.now();
  await page.locator('[class*="buckaroo"], .ag-root-wrapper, .ag-row').first()
    .waitFor({ state: 'attached', timeout: 20_000 })
    .catch(() => { throw new Error('Widget failed to render. Found 0 buckaroo elements, 0 ag-grid elements.'); });
  const buckarooElements = await page.locator('[class*="buckaroo"]').count();
  const agGridElements = await page.locator('.ag-root-wrapper, .ag-row').count();
  console.log(`✅ Found ${buckarooElements} buckaroo elements, ${agGridElements} ag-grid elements on page after ${Date.now() - started} ms`);

  // Wait for ag-grid to render
  console.log('⏳ Waiting for ag-grid to render...');
  await waitForAgGrid(page);
  console.log('✅ ag-grid rendered successfully');

  // Verify the grid structure on the page
  const rows = page.locator('.ag-row');
  const rowCount = await rows.count();
  expect(rowCount).toBeGreaterThan(0);

  const headers = page.locator('.ag-header-cell-text');
  const headerCount = await headers.count();
  expect(headerCount).toBeGreaterThan(0);

  const cells = page.locator('.ag-cell');
  const cellCount = await cells.count();
  expect(cellCount).toBeGreaterThan(0);

  // Verify expected column headers appear
  const headerTexts = await headers.allTextContents();
  expect(headerTexts).toContain('name');
  expect(headerTexts).toContain('age');
  expect(headerTexts).toContain('score');

  // Verify data appears in cells
  const nameCell = page.locator('.ag-cell').filter({ hasText: 'Alice' });
  const ageCell = page.locator('.ag-cell').filter({ hasText: '25' });
  const scoreCell = page.locator('.ag-cell').filter({ hasText: '85.5' });

  await expect(nameCell).toBeVisible();
  await expect(ageCell).toBeVisible();
  await expect(scoreCell).toBeVisible();

  // Summary stats histograms render in pinned rows for full Buckaroo widgets,
  // but not for DFViewer which skips the analysis pipeline.
  const isDFViewer = notebookName.includes('dfviewer');
  if (!isDFViewer) {
    const histograms = page.locator('.histogram-component');
    await expect(histograms.first()).toBeVisible({ timeout: 10_000 });
    expect(await histograms.count()).toBeGreaterThan(0);
    console.log(`✅ Found ${await histograms.count()} histogram(s)`);
  } else {
    console.log(`⏭️ Skipping histogram check for DFViewer notebook: ${notebookName}`);
  }

  console.log(`🎉 SUCCESS: Widget from ${notebookName} rendered ag-grid with ${rowCount} rows, ${headerCount} columns, and ${cellCount} cells`);
  console.log('📊 Verified data: Alice (age 25, score 85.5)');
}
