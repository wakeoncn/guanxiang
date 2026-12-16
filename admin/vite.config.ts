import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// 管理控制台：dev 端口 5174，/api 代理到本地后端 8001；
// 生产构建挂在站点 /console/ 下（nginx 托管），开发仍从根路径访问。
export default defineConfig(({ command }) => ({
  base: command === 'build' ? '/console/' : '/',
  plugins: [react()],
  server: {
    port: 5174,
    proxy: {
      '/api': 'http://127.0.0.1:8001',
    },
  },
}))
