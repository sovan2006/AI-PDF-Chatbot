import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

const apiProxy = {
  '/api': {
    target: process.env.DOCUMIND_DEV_PROXY || 'http://127.0.0.1:8000',
    changeOrigin: true,
  },
}

export default defineConfig({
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
})
