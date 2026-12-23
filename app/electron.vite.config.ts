import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'electron-vite'

const here = import.meta.dirname

export default defineConfig({
  main: {
    build: { outDir: 'out/main', rollupOptions: { input: { index: resolve(here, 'electron/main.ts') } } }
  },
  preload: {
    build: {
      outDir: 'out/preload',
      // Sandboxed preloads must be CommonJS.
      rollupOptions: {
        input: { index: resolve(here, 'electron/preload.ts') },
        output: { format: 'cjs', entryFileNames: '[name].cjs' }
      }
    }
  },
  renderer: {
    root: here,
    plugins: [react()],
    server: { host: '127.0.0.1', watch: { ignored: ['**/.worktrees/**', '**/out/**'] } },
    // Found one by one while the window loads, these reload it halfway and leave two Reacts and a blank page.
    optimizeDeps: {
      include: [
        'react',
        'react-dom/client',
        'three',
        'postprocessing',
        'zustand',
        'zustand/vanilla',
        'lucide-react'
      ]
    },
    build: { outDir: 'out/renderer', rollupOptions: { input: { index: resolve(here, 'index.html') } } }
  }
})
