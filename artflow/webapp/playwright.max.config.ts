import { defineConfig, devices } from "@playwright/test";
export default defineConfig({
  testDir: "./tests/max",
  timeout: 35000,
  use: { ...devices["iPhone 13"], browserName: "chromium",
    baseURL: "http://127.0.0.1:4178",
    launchOptions: process.env.MAX_E2E_CHROME ? { executablePath: process.env.MAX_E2E_CHROME } : {},
  },
  webServer: {
    command: "npm run preview -- --host 127.0.0.1 --port 4178",
    url: "http://127.0.0.1:4178/app/", reuseExistingServer: false, timeout: 30000,
  },
});
