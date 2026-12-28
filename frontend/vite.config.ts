import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    allowedHosts: ['platform.localhost'],
    hmr: { clientPort: Number(process.env.HMR_PORT || '80') },
  },
})
