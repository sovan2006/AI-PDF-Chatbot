import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

function validateProductionApiBase(value: string | undefined) {
  const configured = value?.trim()
  if (!configured) {
    throw new Error('Production build requires VITE_API_BASE_URL. Set it to the public HTTPS FastAPI origin in Netlify and rebuild.')
  }
  let url: URL
  try {
    url = new URL(configured)
  } catch {
    throw new Error('VITE_API_BASE_URL must be an absolute backend URL, such as https://api.example.com.')
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || url.pathname !== '/' ||
      /^(localhost|127(?:\.\d{1,3}){3}|\[::1\])$/i.test(url.hostname)) {
    throw new Error('Production VITE_API_BASE_URL must be a public HTTPS origin only (no /api path, credentials, query, or fragment).')
  }
}

const apiProxy = {
  '/api': {
    target: process.env.DOCUMIND_DEV_PROXY || 'http://127.0.0.1:8000',
    changeOrigin: true,
  },
}

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  if (command === 'build' && mode === 'production') validateProductionApiBase(env.VITE_API_BASE_URL)

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, './src'),
      },
    },
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes('node_modules/react/') || id.includes('node_modules/react-dom/')) return 'vendor-react'
            if (id.includes('node_modules/katex/') || id.includes('node_modules/rehype-katex/')) return 'vendor-katex'
            if (id.includes('node_modules/highlight.js/') || id.includes('node_modules/rehype-highlight/') || id.includes('node_modules/lowlight/')) return 'vendor-highlight'
            if (id.includes('node_modules/react-markdown/') || id.includes('node_modules/remark-') || id.includes('node_modules/mdast-') || id.includes('node_modules/micromark')) return 'vendor-markdown'
            if (id.includes('node_modules/motion')) return 'vendor-motion'
            return undefined
          },
        },
      },
    },
    server: {
      proxy: apiProxy,
      port: parseInt(process.env.PORT || '5173', 10),
    },
    preview: {
      proxy: apiProxy,
      port: parseInt(process.env.PORT || '4173', 10),
    },
  }
})
