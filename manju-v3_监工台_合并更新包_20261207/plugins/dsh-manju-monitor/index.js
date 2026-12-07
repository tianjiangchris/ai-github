/**
 * dsh-manju-monitor — Host 半。
 *
 * 为超级工作台的【一键成片】页提供三样东西：
 *   1. /projects  扫描 projectRoots 下的漫剧项目（manju-v3；有 _config.json + 流水线目录，旧 v2 项目存档照扫）
 *   2. /status    调 manju_status.py 扫一个项目，返回 _监控/status.json
 *   3. /media     按 HTTP Range 输出项目内的图片/视频（Web 页面不能直接读本地文件）
 *   4. /open      资源管理器打开文件或目录
 *
 * 只读：不改项目里的任何文件，唯一写入是脚本自己写 _监控/status.json。
 */
import { spawn } from 'node:child_process'
import { createReadStream, existsSync } from 'node:fs'
import { copyFile, mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, extname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'dsh-manju-monitor'

const PREFIX = '/api/manju-monitor'
const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const WINDOWS_ROOTS = ['D:/漫剧项目']
const WINDOWS_FILE_ROOTS = ['D:/编剧项目', 'D:/漫剧项目', 'D:/爆款剧本库']
const DEFAULT_SCRIPT = join(PLUGIN_DIR, 'manju_status.py')

function isWindowsDrive(value) {
  return /^[A-Za-z]:[\\/]/.test(String(value || '').trim())
}

function findPython() {
  if (process.env.DSH_MANJU_PYTHON && existsSync(process.env.DSH_MANJU_PYTHON)) return process.env.DSH_MANJU_PYTHON
  const base = join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python')
  for (const rel of ['python.exe', 'bin/python3', 'python3']) {
    const candidate = join(base, rel)
    if (existsSync(candidate)) return candidate
  }
  return process.platform === 'win32' ? 'python' : 'python3'
}

function defaultRoots(windowsDefaults, fallbackRel) {
  if (process.platform === 'win32') return windowsDefaults
  return [join(homedir(), fallbackRel)]
}

const PYTHON = findPython()

function usablePython(configured) {
  const value = String(configured || '').trim()
  if (!value) return PYTHON
  if (existsSync(value)) return value
  if (process.platform !== 'win32' && (/python\.exe/i.test(value) || isWindowsDrive(value))) return PYTHON
  if (!/[\\/]/.test(value)) return value
  return PYTHON
}
const MEDIA_EXT = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.mp4', '.mov', '.webm', '.m4v'])
const MANJU_MARKERS = ['00_剧本分段', '01_总表', '02_提示词', '_jobs', '08_成片', '03_设定图']

function configuredRoots(value, windowsDefaults, fallbackRel) {
  const items = Array.isArray(value) ? value : typeof value === 'string' ? value.split(';') : []
  const raw = items.map((item) => (typeof item === 'string' ? item.trim() : '')).filter(Boolean)
  const chosen = process.platform === 'win32' ? raw : raw.filter((item) => !isWindowsDrive(item))
  const roots = chosen.length ? chosen : defaultRoots(windowsDefaults, fallbackRel)
  return roots.map((item) => resolve(item))
}

function rootsFrom(config) {
  return configuredRoots(config?.projectRoots, WINDOWS_ROOTS, '漫剧项目')
}

function within(base, target) {
  const b = resolve(base).toLowerCase()
  const t = resolve(target).toLowerCase()
  if (process.platform === 'win32') return t === b || t.startsWith(b.endsWith(sep) ? b : b + sep)
  return t === b || t.startsWith(b + sep)
}

function fileRootsFrom(config) {
  return configuredRoots(config?.fileRoots, WINDOWS_FILE_ROOTS, '漫剧项目')
}

function json(response, status, payload) {
  response.statusCode = status
  response.setHeader('content-type', 'application/json; charset=utf-8')
  response.setHeader('cache-control', 'no-store')
  response.end(JSON.stringify(payload))
}

function readBody(request) {
  return new Promise((resolveBody, reject) => {
    let size = 0
    const chunks = []
    request.on('data', (chunk) => {
      size += chunk.length
      if (size > 256 * 1024) {
        reject(new Error('body too large'))
        request.destroy()
        return
      }
      chunks.push(chunk)
    })
    request.on('end', () => {
      if (!chunks.length) return resolveBody({})
      try {
        resolveBody(JSON.parse(Buffer.concat(chunks).toString('utf8')))
      } catch (error) {
        reject(error)
      }
    })
    request.on('error', reject)
  })
}

function openInFileManager(target, reveal) {
  const platform = process.platform
  const program = platform === 'win32' ? 'explorer.exe' : platform === 'darwin' ? 'open' : 'xdg-open'
  const args = platform === 'win32' && reveal ? [`/select,${target}`] : [target]
  const child = spawn(program, args, { detached: true, stdio: 'ignore' })
  child.on('error', () => {})
  child.unref()
}

/* ------------------------------------------------------------------ 扫描 */

async function listProjects(roots) {
  const out = []
  for (const root of roots) {
    const exists = existsSync(root)
    const projects = []
    if (exists) {
      const entries = await readdir(root, { withFileTypes: true }).catch(() => [])
      for (const entry of entries) {
        if (!entry.isDirectory() || entry.name.startsWith('_') || entry.name.startsWith('.')) continue
        const dir = join(root, entry.name)
        const configPath = join(dir, '_config.json')
        if (!existsSync(configPath)) continue
        const names = (await readdir(dir).catch(() => []))
        if (!MANJU_MARKERS.some((marker) => names.includes(marker))) continue
        let title = entry.name
        let stage = ''
        try {
          const raw = await readFile(configPath, 'utf8')
          const cfg = JSON.parse(raw.replace(/^\uFEFF/, ''))
          if (cfg.title) title = cfg.title
          stage = cfg.stage ?? ''
        } catch {}
        const info = await stat(dir).catch(() => null)
        projects.push({
          name: entry.name,
          title,
          path: dir,
          stage,
          mtime: info?.mtime?.toISOString() ?? '',
        })
      }
      projects.sort((a, b) => b.mtime.localeCompare(a.mtime))
    }
    out.push({ path: root, exists, projects })
  }
  return out
}

const statusCache = new Map()

function runStatus(scriptPath, project, python = PYTHON) {
  return new Promise((resolveRun, reject) => {
    const child = spawn(python, ['-I', scriptPath, '--project', project, '--no-html'], {
      windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    })
    let err = ''
    let out = ''
    child.stdout.on('data', (chunk) => {
      out += chunk.toString('utf8')
    })
    child.stderr.on('data', (chunk) => {
      err += chunk.toString('utf8')
    })
    child.on('error', (error) => reject(error))
    child.on('close', (code) => {
      if (code === 0) resolveRun(out)
      else reject(new Error((err || out || `exit ${code}`).trim().slice(-900)))
    })
  })
}

async function readStatus(scriptPath, project, force, python = PYTHON) {
  const key = project.toLowerCase()
  const cached = statusCache.get(key)
  if (!force && cached && Date.now() - cached.at < 2000) return cached.payload
  await runStatus(scriptPath, project, python)
  const jsonPath = join(project, '_监控', 'status.json')
  const info = await stat(jsonPath)
  const data = JSON.parse((await readFile(jsonPath, 'utf8')).replace(/^\uFEFF/, ''))
  const payload = { project, path: jsonPath, mtime: info.mtime.toISOString(), status: data }
  statusCache.set(key, { at: Date.now(), payload })
  return payload
}

/* ------------------------------------------------------------------ 媒体 */

function parseRange(header, size) {
  const match = /^bytes=(\d*)-(\d*)$/.exec(String(header || '').trim())
  if (!match) return null
  let start = match[1] === '' ? null : Number(match[1])
  let end = match[2] === '' ? null : Number(match[2])
  if (start === null && end === null) return null
  if (start === null) {
    const suffix = Math.max(0, size - end)
    start = suffix
    end = size - 1
  } else if (end === null || end >= size) {
    end = size - 1
  }
  if (start < 0 || start > end || start >= size) return null
  return { start, end }
}

async function serveMedia(roots, response, request, target) {
  const resolved = resolve(target)
  const allowed = roots.some((root) => within(root, resolved))
  if (!allowed) return json(response, 403, { error: 'path outside allowed roots' })
  if (!MEDIA_EXT.has(extname(resolved).toLowerCase())) return json(response, 415, { error: 'unsupported media type' })
  const info = await stat(resolved).catch(() => null)
  if (!info?.isFile()) return json(response, 404, { error: 'not found' })
  const type = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.bmp': 'image/bmp',
    '.mp4': 'video/mp4',
    '.m4v': 'video/mp4',
    '.mov': 'video/quicktime',
    '.webm': 'video/webm',
  }[extname(resolved).toLowerCase()]
  response.setHeader('content-type', type)
  response.setHeader('accept-ranges', 'bytes')
  response.setHeader('cache-control', 'private, max-age=60')
  const range = parseRange(request.headers?.range, info.size)
  if (range) {
    response.statusCode = 206
    response.setHeader('content-range', `bytes ${range.start}-${range.end}/${info.size}`)
    response.setHeader('content-length', range.end - range.start + 1)
    createReadStream(resolved, { start: range.start, end: range.end }).pipe(response)
    return
  }
  response.statusCode = 200
  response.setHeader('content-length', info.size)
  if (request.method === 'HEAD') return response.end()
  createReadStream(resolved).pipe(response)
}

/* ------------------------------------------------------------------ HTTP */

async function handle(routes, request, response) {
  const url = new URL(request.url, `http://${request.headers.host ?? 'localhost'}`)
  const path = (url.pathname.slice(PREFIX.length) || '/').replace(/\/+$/, '') || '/'
  const query = Object.fromEntries(url.searchParams.entries())
  const { roots, fileRoots, python } = routes

  if (request.method === 'GET' && path === '/health') {
    return json(response, 200, {
      ok: true,
      plugin: 'dsh-manju-monitor',
      roots: roots.map((root) => ({ path: root, exists: existsSync(root) })),
      script: routes.scriptPath,
      scriptExists: existsSync(routes.scriptPath),
      python,
      node: process.version,
    })
  }

  if (request.method === 'GET' && path === '/projects') {
    return json(response, 200, { roots: await listProjects(roots) })
  }

  if (request.method === 'GET' && path === '/status') {
    const project = String(query.project ?? '').trim()
    if (!project) return json(response, 400, { error: 'project required' })
    const resolved = resolve(project)
    if (!roots.some((root) => within(root, resolved))) return json(response, 403, { error: 'project outside allowed roots' })
    if (!existsSync(join(resolved, '_config.json'))) return json(response, 404, { error: 'not a manju project' })
    try {
      return json(response, 200, await readStatus(routes.scriptPath, resolved, query.refresh === '1', python))
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if ((request.method === 'GET' || request.method === 'HEAD') && path === '/media') {
    const target = String(query.path ?? '').trim()
    if (!target) return json(response, 400, { error: 'path required' })
    try {
      return await serveMedia(roots, response, request, target)
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/open') {
    const body = await readBody(request)
    const target = String(body.path ?? '').trim()
    if (!target) return json(response, 400, { error: 'path required' })
    const resolved = resolve(target)
    if (!roots.some((root) => within(root, resolved))) return json(response, 403, { error: 'path outside allowed roots' })
    if (!existsSync(resolved)) return json(response, 404, { error: 'not found' })
    openInFileManager(resolved, Boolean(body.reveal))
    return json(response, 200, { ok: true, path: resolved })
  }

  if (request.method === 'GET' && path === '/files') {
    const dir = resolve(String(query.dir ?? fileRoots[0]))
    if (!fileRoots.some((root) => within(root, dir))) return json(response, 403, { error: 'dir outside allowed roots' })
    const info = await stat(dir).catch(() => null)
    if (!info?.isDirectory()) return json(response, 404, { error: 'not a directory' })
    const entries = await readdir(dir, { withFileTypes: true })
    const items = []
    for (const entry of entries) {
      if (entry.name.startsWith('.')) continue
      const full = join(dir, entry.name)
      if (entry.isDirectory()) {
        items.push({ name: entry.name, path: full, dir: true })
        continue
      }
      if (!['.md', '.txt'].includes(extname(entry.name).toLowerCase())) continue
      const st = await stat(full).catch(() => null)
      items.push({
        name: entry.name,
        path: full,
        dir: false,
        size: st?.size ?? 0,
        mtime: st?.mtime?.toISOString() ?? '',
      })
    }
    items.sort((a, b) => (a.dir === b.dir ? a.name.localeCompare(b.name, 'zh-Hans-CN') : a.dir ? -1 : 1))
    return json(response, 200, { dir, items })
  }

  if (request.method === 'GET' && path === '/text') {
    const target = resolve(String(query.path ?? ''))
    if (!fileRoots.some((root) => within(root, target))) return json(response, 403, { error: 'path outside allowed roots' })
    if (!['.md', '.txt'].includes(extname(target).toLowerCase())) return json(response, 415, { error: 'only .md/.txt' })
    const info = await stat(target).catch(() => null)
    if (!info?.isFile()) return json(response, 404, { error: 'not found' })
    if (info.size > 4 * 1024 * 1024) return json(response, 413, { error: 'file too large' })
    return json(response, 200, {
      path: target,
      text: await readFile(target, 'utf8'),
      mtime: info.mtime.toISOString(),
    })
  }

  if (request.method === 'POST' && path === '/text') {
    const body = await readBody(request)
    const target = resolve(String(body.path ?? ''))
    if (!fileRoots.some((root) => within(root, target))) return json(response, 403, { error: 'path outside allowed roots' })
    if (!['.md', '.txt'].includes(extname(target).toLowerCase())) return json(response, 415, { error: 'only .md/.txt' })
    const info = await stat(target).catch(() => null)
    if (info?.isFile()) {
      const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14)
      await copyFile(target, `${target}.bak-${stamp}`)
    }
    await mkdir(dirname(target), { recursive: true })
    await writeFile(target, String(body.content ?? ''), 'utf8')
    return json(response, 200, { ok: true, path: target })
  }

  return json(response, 404, { error: 'not found', path })
}

export function apply(ctx, config = {}) {
  const logger = ctx?.logger
  const roots = rootsFrom(config)
  const fileRoots = fileRootsFrom(config)
  const scriptPath = config?.scriptPath ? resolve(String(config.scriptPath)) : DEFAULT_SCRIPT
  const python = usablePython(config?.python)

  ctx.inject(['webServer'], (web) => {
    const handler = (request, response) => {
      Promise.resolve(handle({ roots, fileRoots, scriptPath, python }, request, response)).catch((error) => {
        logger?.warn?.(`[manju-monitor] ${error?.stack ?? error}`)
        if (!response.headersSent) response.statusCode = 500
        response.end(JSON.stringify({ error: String(error?.message ?? error) }))
      })
    }
    return ctx.effect(() => web.webServer.register({ kind: 'prefix', path: PREFIX, handler }), 'manju-monitor: routes')
  })
}

export { rootsFrom, within }
