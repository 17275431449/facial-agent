import { defineConfig } from '@playwright/test';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
export default defineConfig({
  testDir: './tests/browser', fullyParallel: false, workers: 1,
  outputDir: join(tmpdir(), 'huamei-facial-console-browser'),
  use: { baseURL: 'http://127.0.0.1:14779', trace: 'retain-on-failure' },
  projects: [{ name: 'desktop', use: { viewport: { width: 1280, height: 950 } } }, { name: 'mobile', use: { viewport: { width: 390, height: 844 } } }],
  webServer: { command: 'npm run dev -- --port 14779', url: 'http://127.0.0.1:14779/facial/', reuseExistingServer: false },
});
