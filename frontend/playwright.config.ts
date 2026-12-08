// Offline browser tests (e2e/): the built frontend in Chromium against the real API (backend/tests/e2e_server.py), with
// synthetic documents, a fake model and the `odos_test` PostgreSQL database. Nothing leaves the machine and nothing can
// be billed. See Documentation/ci.md.
import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

const API_PORT = 8765;
const WEB_PORT = 4173;

export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  fullyParallel: false,
  workers: 1, // one API process with one database
  retries: 0, // a flaky test is a defect to fix, not to hide
  forbidOnly: !!process.env.CI,
  timeout: 60_000,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: { baseURL: `http://127.0.0.1:${WEB_PORT}`, trace: "retain-on-failure", screenshot: "only-on-failure" },
  // PLAYWRIGHT_CHANNEL=chrome uses an installed Google Chrome instead of Playwright's Chromium (local runs only)
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], channel: process.env.PLAYWRIGHT_CHANNEL || undefined } }],
  webServer: [
    {
      command: `"${process.env.ODOS_E2E_PYTHON || "python"}" tests/e2e_server.py`,
      cwd: fileURLToPath(new URL("../backend", import.meta.url)),
      url: `http://127.0.0.1:${API_PORT}/openapi.json`,
      env: { ODOS_E2E_API_PORT: String(API_PORT) },
      reuseExistingServer: false, // never test against a server someone else started
      timeout: 60_000,
    },
    {
      command: `npx vite build && npx vite preview --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
      url: `http://127.0.0.1:${WEB_PORT}`,
      env: { ODOS_API_URL: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
