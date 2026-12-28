import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [tailwindcss(), react()],
  // Plotly is imported lazily. Without this the dev server finds it late and
  // reloads the page, losing the conversation.
  optimizeDeps: { include: ['plotly.js/dist/plotly.min.js'] },
})
