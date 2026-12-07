import { defineConfig, devices } from '@playwright/test';
import * as path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const PORT = 8765;
// scripts/test_playwright_wasm_marimo.sh exports tests/notebooks/marimo_wasm_pw_test.py here
const WASM_DIR = process.env.WASM_NOTEBOOK_DIR
  ? path.resolve(process.env.WASM_NOTEBOOK_DIR)
  : path.resolve(__dirname, 'wasm-notebook-output');

export default defineConfig({
  testDir: './pw-tests',
  testMatch: ['wasm-marimo.spec.ts'],
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  workers: 1,
  reporter: 'html',
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: 'on-first-retry',
    ...devices['Desktop Chrome'],
  },
  // Longer timeout for WASM: Pyodide init and installing the wheel plus its dependencies can be slow
  timeout: 180_000,

  projects: [
    {
      name: 'chromium-wasm-marimo',
      use: { ...devices['Desktop Chrome'] },
    },
  ],

  webServer: {
    command: `npx --yes serve -l ${PORT} -s ${WASM_DIR} --no-clipboard`,
    port: PORT,
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
});
