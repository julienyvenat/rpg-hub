import {defineConfig} from '@playwright/test';
const python = process.env.HUB_TEST_PYTHON || 'python3';
export default defineConfig({
  testDir: './tests', testMatch: 'sso.spec.ts', timeout: 60000, workers: 1,
  use: {baseURL: 'http://127.0.0.1:8765', viewport: {width: 390, height: 844}, headless: true,
    launchOptions: process.env.HUB_TEST_CHROMIUM ? {executablePath: process.env.HUB_TEST_CHROMIUM} : {}},
  webServer: [['hub', 8765], ['characters', 8766], ['codex', 8767]].map(([service, port]) => ({
    command: `${python} -m uvicorn sso_server:${service} --app-dir tests --host 127.0.0.1 --port ${port} --no-access-log`,
    env: {PYTHONPATH: '..', HUB_FRONTEND_DIR: `${process.cwd()}/dist`, HUB_CHARACTERS_ORIGIN: 'http://127.0.0.1:8766', HUB_CODEX_ORIGIN: 'http://127.0.0.1:8767'},
    url: `http://127.0.0.1:${port}/healthz`, reuseExistingServer: false,
  })),
});
