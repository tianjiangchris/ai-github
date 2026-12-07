/**
 * 缩略图链路离线自检（不重启 DSH 也能跑）。
 *
 *   node scripts/thumb-selftest.mjs [--port 8919] [--project "D:/漫剧项目/xxx"]
 *
 * 干的事：把 index.js 里的 serveMedia 单独挂在 127.0.0.1:8919 上，
 * 对真实资产图逐条验：缩略图字节/压缩比/耗时、304 复验、原图与 Range 回归、
 * 并发首屏耗时。任何一条不过，退出码 1。
 */
import * as http from 'node:http'
import { createServer } from 'node:http'
import { existsSync, mkdirSync, readdirSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import { extname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createThumbService } from '../thumb.js'
import { attachThumbService, serveMedia } from '../index.js'

const args = process.argv.slice(2)
const getArg = (name, fallback) => {
  const hit = args.indexOf(name)
  return hit >= 0 && args[hit + 1] ? args[hit + 1] : fallback
}

const PORT = Number(getArg('--port', 8919))
const PROJECT = getArg('--project', 'D:/漫剧项目/我拿钱就走，九个姐姐全变病娇了')
const ROOT = 'D:/漫剧项目'
const PYTHON = process.env.DSH_MANJU_PYTHON ||
  join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe')
const WORKER = fileURLToPath(new URL('./thumb_worker.py', import.meta.url))
const CACHE = join(homedir(), 'Aurabot', 'qq-chats', '_jianshi', 'thumbs-selftest')

const results = []
const pass = (name, detail) => results.push({ ok: true, name, detail })
const fail = (name, detail) => results.push({ ok: false, name, detail })

function httpGet(url, headers = {}) {
  return new Promise((resolve, reject) => {
    const started = process.hrtime.bigint()
    const request = http.request(url, { method: 'GET', headers }, (res) => {
      let bytes = 0
      const chunks = []
      res.on('data', (chunk) => { bytes += chunk.length; chunks.push(chunk) })
      res.on('end', () => {
        resolve({
          status: res.statusCode,
          headers: res.headers,
          bytes,
          ms: Number(process.hrtime.bigint() - started) / 1e6,
          body: Buffer.concat(chunks),
        })
      })
    })
    request.on('error', reject)
    request.end()
  })
}

function listImages(dir, depth = 0) {
  if (!existsSync(dir) || depth > 2) return []
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    let info
    try { info = statSync(full) } catch { continue }
    if (info.isDirectory()) out.push(...listImages(full, depth + 1))
    else if (/\.(png|jpe?g|webp)$/i.test(extname(name))) out.push({ path: full, size: info.size })
  }
  return out
}

function pickSamples() {
  const wanted = ['05_多状态', '04_精修', '03_设定图', '05_多角度', '05_平面图']
  const pool = []
  for (const folder of wanted) pool.push(...listImages(join(PROJECT, folder)))
  pool.sort((a, b) => b.size - a.size)
  const picked = []
  const seen = new Set()
  for (const item of pool) {
    const key = item.path.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    picked.push(item)
    if (picked.length >= 5) break
  }
  return picked
}

function report() {
  for (const item of results) console.log((item.ok ? 'PASS ' : 'FAIL ') + item.name + ' — ' + item.detail)
  const failed = results.filter((item) => !item.ok)
  console.log('')
  console.log(`共 ${results.length} 项，通过 ${results.length - failed.length}，失败 ${failed.length}`)
  if (failed.length) process.exitCode = 1
}

async function main() {
  if (!existsSync(PYTHON)) {
    fail('环境', 'python 不存在：' + PYTHON)
    return report()
  }
  if (!existsSync(WORKER)) {
    fail('环境', 'worker 脚本不存在：' + WORKER)
    return report()
  }
  const samples = pickSamples()
  if (!samples.length) {
    fail('环境', '项目里没找到图片：' + PROJECT)
    return report()
  }
  mkdirSync(CACHE, { recursive: true })
  const thumbs = createThumbService({ python: PYTHON, script: WORKER, cacheDir: CACHE, workers: 2 })
  attachThumbService(thumbs, { warn: () => {} })

  const server = createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1')
    if (url.pathname !== '/api/monitor/media') {
      res.writeHead(404)
      res.end('nope')
      return
    }
    const target = String(url.searchParams.get('path') || '')
    serveMedia([ROOT], res, req, target, url.searchParams).catch((error) => {
      res.writeHead(500)
      res.end(String(error?.message ?? error))
    })
  })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(PORT, '127.0.0.1', resolve)
  })
  const base = 'http://127.0.0.1:' + PORT + '/api/monitor/media?path='

  let origTotal = 0
  let thumbTotal = 0
  for (const sample of samples) {
    const label = sample.path.split(/[\\/]/).slice(-2).join('/')
    origTotal += sample.size
    const url = base + encodeURIComponent(sample.path) + '&w=480'
    const first = await httpGet(url)
    const second = await httpGet(url)
    const etag = String(first.headers.etag || '')
    const third = etag ? await httpGet(url, { 'if-none-match': etag }) : { status: 0, ms: 0 }
    thumbTotal += first.bytes
    if (first.status === 200 && /image\/jpeg/.test(String(first.headers['content-type']))) {
      pass(label + ' 缩略图 200/JPEG', `${first.bytes} B / ${first.ms.toFixed(0)} ms，再次 ${second.ms.toFixed(0)} ms`)
    } else {
      fail(label + ' 缩略图 200/JPEG', `status=${first.status} type=${first.headers['content-type']} bytes=${first.bytes}`)
    }
    if (first.bytes <= 120 * 1024) pass(label + ' 单张 ≤120KB', first.bytes + ' B')
    else fail(label + ' 单张 ≤120KB', first.bytes + ' B')
    const ratio = sample.size / Math.max(1, first.bytes)
    if (ratio >= 20) pass(label + ' 压缩比 ≥20×', ratio.toFixed(0) + '×')
    else fail(label + ' 压缩比 ≥20×', ratio.toFixed(1) + '×')
    if (etag && /immutable/.test(String(first.headers['cache-control'] || ''))) pass(label + ' ETag+immutable', etag)
    else fail(label + ' ETag+immutable', `etag=${etag} cc=${first.headers['cache-control']}`)
    if (third.status === 304) pass(label + ' If-None-Match → 304', third.ms.toFixed(0) + ' ms')
    else fail(label + ' If-None-Match → 304', 'status=' + third.status)
    if (second.ms < 400) pass(label + ' 缓存命中 <400ms', second.ms.toFixed(0) + ' ms')
    else fail(label + ' 缓存命中 <400ms', second.ms.toFixed(0) + ' ms')
  }

  // 回归 1：不带 w 必须原样吐原图（PNG 全量）
  const rawUrl = base + encodeURIComponent(samples[0].path)
  const raw = await httpGet(rawUrl)
  const rawType = /image\/png/.test(String(raw.headers['content-type'])) || /image\/jpeg/.test(String(raw.headers['content-type']))
  if (raw.status === 200 && raw.bytes === samples[0].size && rawType) {
    pass('回归：不带 w 返回原图', `${raw.bytes} B / ${raw.ms.toFixed(0)} ms`)
  } else {
    fail('回归：不带 w 返回原图', `status=${raw.status} bytes=${raw.bytes} 期望 ${samples[0].size}`)
  }
  // 回归 2：Range 仍然可用（视频拖动靠它）
  const ranged = await httpGet(rawUrl, { range: 'bytes=0-99' })
  if (ranged.status === 206 && ranged.bytes === 100 && /bytes 0-99\//.test(String(ranged.headers['content-range'] || ''))) {
    pass('回归：Range 206', String(ranged.headers['content-range']))
  } else {
    fail('回归：Range 206', `status=${ranged.status} bytes=${ranged.bytes}`)
  }
  // 回归 3：目录外路径仍被拦
  const denied = await httpGet(base + encodeURIComponent('C:/Windows/win.ini') + '&w=480')
  if (denied.status === 403) pass('回归：目录外 403', 'ok')
  else fail('回归：目录外 403', 'status=' + denied.status)

  // 首屏并发：8 张一起要（用不同 q 绕开已有缓存，尽量走真实转换）
  const batch = []
  for (let i = 0; i < 8; i += 1) batch.push(samples[i % samples.length])
  const started = Date.now()
  await Promise.all(batch.map((item) => httpGet(base + encodeURIComponent(item.path) + '&w=480&q=71')))
  const batchMs = Date.now() - started
  if (batchMs < 8000) pass('并发 8 张首屏', batchMs + ' ms')
  else fail('并发 8 张首屏', batchMs + ' ms（>8s）')

  console.log('')
  console.log(`原图合计 ${(origTotal / 1048576).toFixed(1)} MB → 缩略图合计 ${(thumbTotal / 1024).toFixed(0)} KB（压缩 ${(origTotal / Math.max(1, thumbTotal)).toFixed(0)}×）`)
  server.close()
  thumbs.close()
  report()
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
