/**
 * 缩略图服务 —— 把 2K/4K 原图（单张 3~8MB）按宽压成 15~40KB 的 JPEG，落到磁盘缓存。
 *
 * 为什么需要：手机端资产页一次展开就要几十张图，直接吐原图是几百 MB 的量级，
 * 在 WiFi 上表现为「非常卡、经常点不开」。
 *
 * 实现：常驻 python 子进程（Pillow），stdin/stdout 一行一条 JSON；并发槽位 2 个。
 * 缓存键 = 源文件路径 + mtime + 大小 + 宽度 + 质量，源图重出后自动换新键。
 * 生成失败一律向上抛，由调用方回落成原图（宁可慢，不能白屏）。
 */
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const DEFAULT_TIMEOUT_MS = 30000
const DEFAULT_WORKERS = 2

function clampInt(value, low, high, fallback) {
  const number = Number(value)
  if (!Number.isFinite(number)) return fallback
  return Math.max(low, Math.min(high, Math.round(number)))
}

class WorkerSlot {
  constructor(options) {
    this.python = options.python
    this.script = options.script
    this.timeoutMs = options.timeoutMs || DEFAULT_TIMEOUT_MS
    this.logger = options.logger
    this.child = null
    this.buffer = ''
    this.seq = 0
    this.inflight = null
  }

  start() {
    if (this.child) return this.child
    let child
    try {
      child = spawn(this.python, ['-I', '-X', 'utf8', '-u', this.script], {
        windowsHide: true,
        stdio: ['pipe', 'pipe', 'pipe'],
      })
    } catch (error) {
      throw new Error('缩略图进程起不来：' + String(error?.message ?? error))
    }
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    // 子进程中途挂掉时往 stdin 写会抛 EPIPE；没有监听会变成未捕获异常、拖垮宿主
    child.stdin.on('error', () => this.failAll(new Error('缩略图进程 stdin 断开')))
    child.stderr.on('data', (chunk) => {
      const text = String(chunk || '').trim()
      if (text) this.logger?.warn?.('[manju-jianshi] thumb worker: ' + text.slice(0, 400))
    })
    child.on('error', (error) => this.failAll(error))
    child.on('exit', () => {
      this.child = null
      this.failAll(new Error('缩略图进程退出'))
    })
    child.stdout.on('data', (chunk) => this.onData(chunk))
    this.buffer = ''
    this.child = child
    return child
  }

  onData(chunk) {
    this.buffer += chunk
    let cut
    while ((cut = this.buffer.indexOf('\n')) >= 0) {
      const line = this.buffer.slice(0, cut).trim()
      this.buffer = this.buffer.slice(cut + 1)
      if (!line) continue
      let reply
      try {
        reply = JSON.parse(line)
      } catch {
        continue
      }
      const pending = this.inflight
      if (!pending) continue
      this.inflight = null
      clearTimeout(pending.timer)
      if (reply.ok) pending.resolve(reply)
      else pending.reject(new Error(String(reply.error || '缩略图转换失败')))
    }
  }

  failAll(error) {
    const pending = this.inflight
    if (!pending) return
    this.inflight = null
    clearTimeout(pending.timer)
    pending.reject(error)
  }

  convert(request) {
    return new Promise((resolve, reject) => {
      let child
      try {
        child = this.start()
      } catch (error) {
        reject(error)
        return
      }
      const id = ++this.seq
      const timer = setTimeout(() => {
        this.inflight = null
        try { child.kill() } catch {}
        this.child = null
        reject(new Error('缩略图转换超时'))
      }, this.timeoutMs)
      this.inflight = { id, resolve, reject, timer }
      try {
        child.stdin.write(JSON.stringify({ id, ...request }) + '\n')
      } catch (error) {
        this.failAll(error)
        try { child.kill() } catch {}
        this.child = null
      }
    })
  }

  close() {
    this.failAll(new Error('缩略图服务已关闭'))
    const child = this.child
    this.child = null
    if (!child) return
    try { child.stdin.end() } catch {}
    try { child.kill() } catch {}
  }
}

export function createThumbService(options = {}) {
  const python = String(options.python || '')
  const script = String(options.script || '')
  const cacheDir = String(options.cacheDir || '')
  const logger = options.logger
  const slotCount = clampInt(options.workers, 1, 4, DEFAULT_WORKERS)
  const qualityDefault = clampInt(options.quality, 40, 95, 72)
  const slots = []
  const queue = []
  let closed = false

  const enabled = Boolean(python && script && cacheDir && existsSync(script))

  if (enabled) {
    try { mkdirSync(cacheDir, { recursive: true }) } catch {}
    for (let i = 0; i < slotCount; i += 1) {
      slots.push(new WorkerSlot({ python, script, timeoutMs: options.timeoutMs, logger }))
    }
  } else if (logger) {
    logger.warn?.('[manju-jianshi] 缩略图服务未启用（缺 python/脚本/缓存目录）：图片会按原图输出')
  }

  function pump() {
    if (closed) return
    for (const slot of slots) {
      while (!slot.inflight && queue.length) {
        const job = queue.shift()
        // 槽位空出来要再 pump 一次，否则并发超过槽位数时剩下的活永远排着（8 张一起要会卡死在队列里）
        slot.convert(job.request).then(job.resolve, job.reject).finally(() => pump())
      }
    }
  }

  function enqueue(request) {
    if (closed) return Promise.reject(new Error('缩略图服务已关闭'))
    return new Promise((resolve, reject) => {
      queue.push({ request, resolve, reject })
      pump()
    })
  }

  /**
   * 确保 src 的 width 宽缩略图存在，返回缓存文件路径与版本键（当 ETag 用）。
   */
  async function ensure(src, opts = {}) {
    if (!enabled) throw new Error('缩略图服务未启用')
    const width = clampInt(opts.width, 64, 2048, 480)
    const quality = clampInt(opts.quality, 40, 95, qualityDefault)
    const info = statSync(src)
    const key = createHash('sha1')
      .update(String(src).toLowerCase() + '|' + Math.floor(info.mtimeMs) + '|' + info.size + '|' + width + '|' + quality)
      .digest('hex')
    const folder = join(cacheDir, key.slice(0, 2))
    const file = join(folder, key + '.jpg')
    if (existsSync(file)) return { file, key, width, cached: true }
    try { mkdirSync(folder, { recursive: true }) } catch {}
    await enqueue({ src, out: file, w: width, q: quality })
    return { file, key, width, cached: false }
  }

  return {
    enabled,
    cacheDir,
    ensure,
    close() {
      closed = true
      for (const job of queue.splice(0)) job.reject(new Error('缩略图服务已关闭'))
      for (const slot of slots) slot.close()
    },
  }
}
