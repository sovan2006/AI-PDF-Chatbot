import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  use: { baseURL: 'http://localhost:4174' },
  webServer: {
    command: 'pnpm dev --host localhost --port 4174 --strictPort',
    url: 'http://localhost:4174',
    env: { VITE_DOCUMIND_MODE:'demo' },
    reuseExistingServer: false,
  },
})
