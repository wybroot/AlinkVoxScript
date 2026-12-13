import process from 'node:process'
import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

const storageHost = 'localhost:' + (process.env.MINIO_PORT || '59000')

export default defineConfig({
  plugins: [vue()],
  server: {
    host: process.env.FRONTEND_HOST || '0.0.0.0',
    port: Number(process.env.FRONTEND_PORT || 5180),
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
        configure(proxy) {
          proxy.on('proxyRes', ({ headers }) => {
            const url = headers.location
            if (url?.startsWith('http://' + storageHost + '/voxnote/'))
              headers.location = url.slice(('http://' + storageHost).length)
          })
        },
      },
      // Keep the signed Host intact without publishing MinIO on the LAN.
      '^/voxnote/[^?]+[?].*X-Amz-Signature=': {
        target: process.env.MINIO_PROXY_TARGET || 'http://' + storageHost,
        headers: { host: storageHost },
      },
      '/ws': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
        ws: true,
      },
      '/healthz': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8000',
      },
    },
  },
  test: { environment: 'node' },
})
