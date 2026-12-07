import { test, expect, Page } from '@playwright/test';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';

/**
 * Buckaroo rendering in marimo WASM (Pyodide), against the wheel CI built.
 *
 * The notebook (tests/notebooks/marimo_wasm_pw_test.py) runs
 * micropip.install("buckaroo", deps=False). Pyodide asks the package index
 * for buckaroo; this test answers that request with the wheel in
 * BUCKAROO_WHEEL, so the code under test is the code in the repo and not the
 * release on PyPI. micropip resolves the wheel's dependencies against the
 * packages Pyodide bundles, so a dependency pin Pyodide cannot satisfy fails here.
 *
 * Full test suite saved in https://github.com/buckaroo-data/buckaroo/issues/513
 * for re-enabling once WASM test infrastructure is more stable.
 */

const WHEEL_PATH = process.env.BUCKAROO_WHEEL;
if (!WHEEL_PATH || !fs.existsSync(WHEEL_PATH)) {
  throw new Error(
    `BUCKAROO_WHEEL must point at a built wheel (got ${JSON.stringify(WHEEL_PATH)}). ` +
      'Run scripts/full_build.sh, or download the buckaroo-build artifact from CI.'
  );
}
const WHEEL_BYTES = fs.readFileSync(WHEEL_PATH);
const WHEEL_NAME = path.basename(WHEEL_PATH);
// buckaroo-<version>-py3-none-any.whl
const WHEEL_VERSION = WHEEL_NAME.split('-')[1];
const WHEEL_SHA256 = crypto.createHash('sha256').update(WHEEL_BYTES).digest('hex');
const WHEEL_URL = `http://localhost:8765/__built_wheel__/${WHEEL_NAME}`;

let sharedPage: Page;

// Collect all browser console output for CI debugging
const consoleLogs: string[] = [];
const pageErrors: string[] = [];
const indexRequests: string[] = [];
let wheelServed = 0;

test.describe('Buckaroo in Marimo WASM (Pyodide)', () => {
  test.describe.configure({ mode: 'serial' });

  test.beforeAll(async ({ browser }) => {
    sharedPage = await browser.newPage();
    const context = sharedPage.context();

    // micropip (the version bundled with Pyodide) asks one of two PyPI endpoints
    // for a package's files; answer both with the built wheel as the only release.
    const wheelFile = {
      filename: WHEEL_NAME,
      url: WHEEL_URL,
      hashes: { sha256: WHEEL_SHA256 },
      digests: { sha256: WHEEL_SHA256 },
      size: WHEEL_BYTES.length,
      packagetype: 'bdist_wheel',
      python_version: 'py3',
      requires_python: '>=3.11',
      'requires-python': '>=3.11',
      yanked: false,
    };
    await context.route(/pypi\.org\/pypi\/buckaroo\/json/, async (route) => {
      indexRequests.push(route.request().url());
      await route.fulfill({
        contentType: 'application/json',
        headers: { 'access-control-allow-origin': '*' },
        body: JSON.stringify({
          info: { name: 'buckaroo', version: WHEEL_VERSION },
          releases: { [WHEEL_VERSION]: [wheelFile] },
          urls: [wheelFile],
        }),
      });
    });
    await context.route(/pypi\.org\/simple\/buckaroo\/?(\?.*)?$/, async (route) => {
      indexRequests.push(route.request().url());
      await route.fulfill({
        contentType: 'application/vnd.pypi.simple.v1+json',
        headers: { 'access-control-allow-origin': '*' },
        body: JSON.stringify({
          meta: { 'api-version': '1.0' },
          name: 'buckaroo',
          versions: [WHEEL_VERSION],
          files: [wheelFile],
        }),
      });
    });
    await context.route('**/__built_wheel__/**', async (route) => {
      wheelServed += 1;
      await route.fulfill({
        contentType: 'application/octet-stream',
        headers: { 'access-control-allow-origin': '*' },
        body: WHEEL_BYTES,
      });
    });

    // Capture all console messages for debugging
    sharedPage.on('console', (msg) => {
      const text = `[${msg.type()}] ${msg.text()}`;
      consoleLogs.push(text);
    });

    sharedPage.on('pageerror', (err) => {
      pageErrors.push(`[PAGE ERROR] ${err.message}`);
    });

    await sharedPage.goto('/');
    // Wait for Pyodide init + buckaroo widget + AG-Grid render
    await sharedPage.locator('.buckaroo_anywidget').first().waitFor({ state: 'visible', timeout: 120_000 });
    await sharedPage.locator('.ag-cell').first().waitFor({ state: 'visible', timeout: 30_000 });
  });

  test.afterAll(async () => {
    // Print all captured console output for CI debugging
    if (consoleLogs.length > 0) {
      console.log('\n=== Browser Console Output ===');
      for (const log of consoleLogs) {
        console.log(log);
      }
      console.log('=== End Console Output ===\n');
    }
    if (pageErrors.length > 0) {
      console.log('\n=== Page Errors ===');
      for (const err of pageErrors) {
        console.log(err);
      }
      console.log('=== End Page Errors ===\n');
    }
    await sharedPage?.close();
  });

  test('Pyodide installed the wheel CI built', async () => {
    expect(indexRequests.length, 'Pyodide never asked the package index for buckaroo').toBeGreaterThan(0);
    expect(wheelServed, 'the built wheel was never downloaded by Pyodide').toBeGreaterThan(0);
    // the notebook prints buckaroo.__version__ from inside Pyodide
    await expect(sharedPage.getByText(`buckaroo version: ${WHEEL_VERSION}`)).toBeVisible();
  });

  test('page loads and WASM widgets render with data', async () => {
    // At least one buckaroo widget rendered
    const widgets = await sharedPage.locator('.buckaroo_anywidget').all();
    expect(widgets.length).toBeGreaterThanOrEqual(1);

    // Column headers carry the dataframe's column names
    const headers = await sharedPage.locator('.ag-header-cell-text').allTextContents();
    for (const name of ['name', 'age', 'score', 'meta']) {
      expect(headers, `header ${name}`).toContain(name);
    }

    // The values arrived and were decoded: the first widget's body holds the rows
    const body = sharedPage.locator('.buckaroo_anywidget').first();
    const cellText = (await body.locator('.ag-cell').allTextContents()).join(' | ');
    for (const value of ['Alice', 'Eve', '88.5', '30']) {
      expect(cellText, `cell ${value}`).toContain(value);
    }

    // to_parquet did not fall over
    const failures = consoleLogs.concat(pageErrors).filter((l) => /is required for parquet serialization|Traceback|ImportError|error serializing/i.test(l));
    expect(failures, failures.join('\n')).toEqual([]);
  });
});
