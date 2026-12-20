import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  use: { baseURL: "http://127.0.0.1:18765", headless: true, channel: process.platform==='win32'?"msedge":undefined },
  webServer: {
    command: process.env.ICD_E2E_PYTHON?`"${process.env.ICD_E2E_PYTHON}" e2e/server.py`:process.platform==='win32'?'"..\\.venv\\Scripts\\python.exe" e2e/server.py':"../.venv/bin/python e2e/server.py",
    url: "http://127.0.0.1:18765",
    reuseExistingServer: false,
    timeout: 30000,
  },
});
