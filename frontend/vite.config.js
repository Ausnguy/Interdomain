import process from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const api = process.env.API_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', proxy: { '/v1': { target: api, ws: true } } },
})
