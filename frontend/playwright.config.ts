import {defineConfig} from '@playwright/test';
export default defineConfig({
  testDir: './tests', testMatch: 'hub.spec.ts', timeout: 60000, workers: 1,
  use: {baseURL: 'http://127.0.0.1:8765', viewport: {width: 390, height: 844}, headless: true,
    launchOptions: process.env.HUB_TEST_CHROMIUM ? {executablePath: process.env.HUB_TEST_CHROMIUM} : {}},
  webServer: {command: `${process.env.HUB_TEST_PYTHON || 'python3'} -m uvicorn server:app --app-dir tests --host 127.0.0.1 --port 8765`,
    env: {PYTHONPATH: '..', HUB_FRONTEND_DIR: `${process.cwd()}/dist`}, url: 'http://127.0.0.1:8765/healthz', reuseExistingServer: false},
});
