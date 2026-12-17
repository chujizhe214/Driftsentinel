import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const backend = 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  optimizeDeps: { entries: ['index.html'] },
  server: {
    port: 5173,
    // Python environments, datasets and per-run test workspaces can contain tens of thousands of files.
    watch: {
      ignored: [
        '**/.venv/**',
        '**/__pycache__/**',
        '**/.pytest_cache/**',
        '**/.pytest-tmp/**',
        '**/test-workspace/**',
        '**/localdata/**',
        '**/Test-model-datas/**',
      ],
    },
    proxy: {
      '/api': {
        target: backend,
        configure(proxy) {
          proxy.on('proxyReq', (outgoing, request) => {
            // Map only same-origin requests from the loopback dev server to the backend origin.
            const { origin, host } = request.headers
            const port = request.socket.localPort
            const isViteOrigin =
              origin === `http://127.0.0.1:${port}` || origin === `http://localhost:${port}`
            if (isViteOrigin && origin === `http://${host}`) outgoing.setHeader('Origin', backend)
          })
        },
      },
      '/docs': backend,
      '/openapi.json': backend,
    },
  },
  preview: { port: 4174 },
})
