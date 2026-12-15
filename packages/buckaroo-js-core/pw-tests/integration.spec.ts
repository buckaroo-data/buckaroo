import { test, expect } from '@playwright/test';
import { Page } from '@playwright/test';
import { expectBuckarooGrid } from './jupyter-helpers';

const JUPYTER_BASE_URL = 'http://localhost:8889';
const JUPYTER_TOKEN = 'test-token-12345';
const DEFAULT_TIMEOUT = 8000; // 8 seconds for most operations
const NAVIGATION_TIMEOUT = 10000; // 10 seconds max for navigation

// Helper function to get cell content by row and column
async function getCellContent(page: Page, rowIndex: number, colId: string): Promise<string> {
  const cellSelector = `[row-index="${rowIndex}"] [col-id="${colId}"]`;
  const cell = page.locator(cellSelector);
  return await cell.textContent() || '';
}

test.describe('JupyterLab Connection Tests', () => {
  test('✅ JupyterLab server is running and accessible', async ({ page, request }) => {
    console.log('🔍 Checking JupyterLab server status...');
    
    // Test 1: Check if JupyterLab responds to HTTP requests
    const response = await request.get(`${JUPYTER_BASE_URL}/lab?token=${JUPYTER_TOKEN}`);
    expect(response.status()).toBe(200);
    console.log('✅ JupyterLab HTTP endpoint responds with status 200');
    
    // Test 2: Navigate to JupyterLab and verify it loads
    console.log('🌐 Navigating to JupyterLab...');
    await page.goto(`${JUPYTER_BASE_URL}/lab?token=${JUPYTER_TOKEN}`, { timeout: NAVIGATION_TIMEOUT });
    
    // Test 3: Check that page title indicates JupyterLab
    const title = await page.title();
    expect(title.toLowerCase()).toContain('jupyter');
    console.log(`✅ Page title: "${title}"`);
    
    // Test 4: Verify JupyterLab interface elements are present
    console.log('⏳ Waiting for JupyterLab UI to load...');
    // Wait for JupyterLab to be loaded - use domcontentloaded instead of networkidle
    // networkidle can timeout if JupyterLab keeps making background requests
    await page.waitForLoadState('domcontentloaded', { timeout: DEFAULT_TIMEOUT });
    // Wait for a specific JupyterLab element to ensure UI is ready
    await page.locator('[class*="jp-"]').first().waitFor({ state: 'attached', timeout: DEFAULT_TIMEOUT });
    
    // Check for JupyterLab-specific elements
    const jupyterElements = await page.locator('[class*="jp-"], [id*="jupyter"]').count();
    expect(jupyterElements).toBeGreaterThan(0);
    console.log(`✅ Found ${jupyterElements} JupyterLab UI elements`);
    
    // Test 5: Verify we can access the JupyterLab API
    const apiResponse = await request.get(`${JUPYTER_BASE_URL}/api/contents?token=${JUPYTER_TOKEN}`);
    expect(apiResponse.status()).toBe(200);
    const apiData = await apiResponse.json();
    expect(apiData).toHaveProperty('content');
    console.log('✅ JupyterLab API is accessible');
    
    console.log('🎉 SUCCESS: JupyterLab is running and Playwright can connect successfully!');
  });

  test('✅ Can access test notebook file via API', async ({ request }) => {
    console.log('🔍 Checking if test notebook exists...');
    
    const notebookName = process.env.TEST_NOTEBOOK || 'test_polars_widget.ipynb';
    const notebookResponse = await request.get(`${JUPYTER_BASE_URL}/api/contents/${notebookName}?token=${JUPYTER_TOKEN}`);
    expect(notebookResponse.status()).toBe(200);
    
    const notebookData = await notebookResponse.json();
    expect(notebookData).toHaveProperty('content');
    expect(notebookData.type).toBe('notebook');
    console.log(`✅ Test notebook file is accessible via API: ${notebookName}`);
  });
});

test.describe('Buckaroo Widget JupyterLab Integration', () => {
  test('🎯 Buckaroo widget renders ag-grid in JupyterLab', async ({ page, request }) => {
    // Capture console errors and warnings
    const consoleMessages: Array<{ type: string; text: string }> = [];
    page.on('console', (msg) => {
      const type = msg.type();
      const text = msg.text();
      if (type === 'error' || type === 'warning') {
        consoleMessages.push({ type, text });
        console.log(`🔴 Browser ${type}:`, text);
      }
    });
    
    // Capture page errors
    page.on('pageerror', (error) => {
      console.log('🔴 Page error:', error.message);
      consoleMessages.push({ type: 'pageerror', text: error.message });
    });
    
    // Navigate directly to the test notebook
    const notebookName = process.env.TEST_NOTEBOOK || 'test_polars_widget.ipynb';
    console.log(`📓 Opening test notebook: ${notebookName}...`);
    // Notebook 7 serves the same JupyterLab notebook at /notebooks/.
    const notebookPath = process.env.JUPYTER_NOTEBOOK_PATH || '/lab/tree/';
    await page.goto(`${JUPYTER_BASE_URL}${notebookPath}${notebookName}?token=${JUPYTER_TOKEN}`, { timeout: NAVIGATION_TIMEOUT });

    // Wait for notebook to load
    console.log('⏳ Waiting for notebook to load...');
    await page.waitForLoadState('domcontentloaded', { timeout: DEFAULT_TIMEOUT });
    // Use 'attached' instead of 'visible' as JupyterLab notebooks may have complex visibility states
    await page.locator('.jp-Notebook').first().waitFor({ state: 'attached', timeout: DEFAULT_TIMEOUT });
    console.log('✅ Notebook loaded');

    // A Shift+Enter that lands before the notebook has picked its kernel is lost (Notebook 7 opens a
    // Select Kernel dialog instead), so wait until the page is connected to this notebook's kernel.
    // Not execution_state: jupyter_server 1.x can leave it at 'starting' with the kernel connected.
    await expect.poll(async () => {
      const sessions = await (await request.get(`${JUPYTER_BASE_URL}/api/sessions?token=${JUPYTER_TOKEN}`)).json();
      return sessions.some((s: any) => s.path.endsWith(notebookName) && s.kernel?.connections > 0);
    }, { timeout: 20_000 }).toBe(true);
    console.log('✅ Kernel connected');

    // Find and run the first code cell
    console.log(`▶️ Executing widget code from ${notebookName}...`);
    // Wait for notebook to be fully interactive
    await page.waitForLoadState('domcontentloaded', { timeout: DEFAULT_TIMEOUT });
    // Click the first cell's prompt, as a user would, so the notebook has focus for Shift+Enter. A
    // dispatched click event doesn't move focus, and Notebook 7.7 on CI left it on the page root.
    await page.locator('.jp-Cell .jp-InputPrompt').first().click();
    await page.keyboard.press('Shift+Enter');

    // Wait for cell execution to complete
    console.log('⏳ Waiting for cell execution...');
    const outputArea = page.locator('.jp-OutputArea').first();
    await outputArea.waitFor({ state: 'attached', timeout: DEFAULT_TIMEOUT });
    // Wait for widget to render
    await page.waitForTimeout(800);
    console.log('✅ Cell executed');

    // Check for any error messages in the output
    // Target only stdout text output, not widget output (which also has .jp-OutputArea-output class)
    const stdoutOutputLocator = outputArea.locator('.jp-OutputArea-output[data-mime-type="application/vnd.jupyter.stdout"]').first();
    const outputText = await stdoutOutputLocator.textContent().catch(() => '');
    console.log('📄 Cell output:', outputText);

    if (outputText?.includes('❌') || outputText?.includes('ImportError') || outputText?.includes('ModuleNotFoundError')) {
        throw new Error(`Cell execution failed with error: ${outputText}`);
    }

    // Wait for the buckaroo widget to appear
    console.log('⏳ Waiting for buckaroo widget...');
    
    // Wait a moment for widget to render
    await page.waitForTimeout(500);
    
    await expectBuckarooGrid(page, notebookName);
  });
});
