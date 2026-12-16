import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Web 问数端：dev 端口 5175，/api 代理到本地后端 8001；
// 生产构建挂在站点 /data/ 下（nginx 托管），开发仍从根路径访问。
export default defineConfig(({ command }) => ({
  base: command === 'build' ? '/data/' : '/',
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5175,
    proxy: {
      '/api': 'http://127.0.0.1:8001',
    },
  },
}))
