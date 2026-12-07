/**
 * 缩略图调试服（不重启 DSH 也能验媒体链路）。
 *
 *   node scripts/thumb-devserver.mjs [--port 8919]
 *
 * 把 index.js 的 serveMedia 挂在 127.0.0.1:<port>，路由与手机版一致：
 *   /api/monitor/media?path=<绝对路径>[&w=480][&q=72]
 * 只用于本地验收/排障，不对外网开放。
 */
import { createServer } from 'node:http'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createThumbService } from '../thumb.js'
import { attachThumbService, serveMedia } from '../index.js'

const args = process.argv.slice(2)
const getArg = (name, fallback) => {
  const hit = args.indexOf(name)
  return hit >= 0 && args[hit + 1] ? args[hit + 1] : fallback
}
const PORT = Number(getArg('--port', 8919))
const ROOT = getArg('--root', 'D:/漫剧项目')
const PYTHON = process.env.DSH_MANJU_PYTHON ||
  join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe')
const WORKER = fileURLToPath(new URL('./thumb_worker.py', import.meta.url))
const CACHE = join(homedir(), 'Aurabot', 'qq-chats', '_jianshi', 'thumbs-dev')

const thumbs = createThumbService({ python: PYTHON, script: WORKER, cacheDir: CACHE, workers: 2 })
attachThumbService(thumbs, console)

const server = createServer((request, response) => {
  const url = new URL(request.url, 'http://127.0.0.1')
  if (url.pathname !== '/api/monitor/media') {
    response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
    response.end('只挂 /api/monitor/media')
    return
  }
  const target = String(url.searchParams.get('path') || '')
  serveMedia([ROOT], response, request, target, url.searchParams).catch((error) => {
    if (!response.headersSent) response.writeHead(500)
    response.end(String(error?.message ?? error))
  })
})

server.listen(PORT, '127.0.0.1', () => {
  console.log('[thumb-dev] http://127.0.0.1:' + PORT + '/api/monitor/media?path=...&w=480  root=' + ROOT)
})

const shutdown = () => {
  server.close()
  thumbs.close()
  process.exit(0)
}
process.on('SIGINT', shutdown)
process.on('SIGTERM', shutdown)
