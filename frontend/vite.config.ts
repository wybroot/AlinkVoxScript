import process from 'node:process'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: {
      '/api': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
      },
      '/healthz': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
      },
    },
  },
  test: { environment: 'node' },
})
