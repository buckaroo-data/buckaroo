import { test } from '@playwright/test';
import { expectBuckarooGrid } from './jupyter-helpers';

// The integration notebooks in classic Jupyter Notebook (6.x), whose frontend is not JupyterLab's.
// Same grid checks as integration.spec.ts.
const JUPYTER_BASE_URL = 'http://localhost:8889';
const JUPYTER_TOKEN = 'test-token-12345';

test('Buckaroo widget renders ag-grid in classic Notebook', async ({ page }) => {
  page.on('console', (msg) => {
    if (msg.type() === 'error') console.log('🔴 Browser error:', msg.text());
  });
  page.on('pageerror', (error) => console.log('🔴 Page error:', error.message));

  const notebookName = process.env.TEST_NOTEBOOK || 'test_buckaroo_widget.ipynb';
  console.log(`📓 Opening ${notebookName} in classic Notebook...`);
  await page.goto(`${JUPYTER_BASE_URL}/notebooks/${notebookName}?token=${JUPYTER_TOKEN}`);

  // The notebooks carry no kernelspec, so classic Notebook picks the default kernel after the page
  // opens and restarts the session; cells run before the kernel answers kernel_info are lost.
  await page.waitForFunction(() => {
    const nb = (window as any).Jupyter?.notebook;
    return !!(nb?.metadata?.kernelspec && nb.kernel?.is_connected() && nb.kernel.info_reply?.status === 'ok');
  }, null, { timeout: 30_000 });
  await page.evaluate(() => (window as any).Jupyter.notebook.execute_all_cells());

  console.log('⏳ Waiting for buckaroo widget...');
  const widgetOrError = page.locator('.output_area .ag-root-wrapper, .output_area .output_error');
  await widgetOrError.first().waitFor({ state: 'attached', timeout: 20_000 });
  const errors = await page.locator('.output_area .output_error').allInnerTexts();
  if (errors.length > 0) throw new Error(`Cell execution failed: ${errors.join('\n')}`);

  await expectBuckarooGrid(page, notebookName);
});
