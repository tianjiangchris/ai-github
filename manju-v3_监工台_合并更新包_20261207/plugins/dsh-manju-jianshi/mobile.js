// 手机版监工台：一次配对长期有效 + 光年移动台同款监工页（状态/问题/产出物/拍板）
// 数据：jianshi.py / manju_status.py；图片经 /api/monitor/media 走 Range。
import { createServer } from 'node:http'
import { createHash, randomBytes } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, statSync, writeFileSync } from 'node:fs'
import { dirname, extname, join, resolve } from 'node:path'
import { networkInterfaces } from 'node:os'
import { fileURLToPath } from 'node:url'

const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const UI_DIR = join(PLUGIN_DIR, 'mobile-ui')

const TOKEN_TTL_MS = 365 * 24 * 3600 * 1000
const MAX_FAILS = 20
const LOCK_MS = 15 * 60 * 1000
const COOKIE_NAME = 'mjt'

const UI_TYPES = {
  'app.js': 'text/javascript; charset=utf-8',
  'style.css': 'text/css; charset=utf-8',
  'view-monitor.css': 'text/css; charset=utf-8',
  'view-monitor.js': 'text/javascript; charset=utf-8',
  'icon-192.png': 'image/png',
  'icon-512.png': 'image/png',
  'icon-maskable-512.png': 'image/png',
  'manifest.webmanifest': 'application/manifest+json; charset=utf-8',
  'sw.js': 'text/javascript; charset=utf-8',
}

function lanAddresses() {
  const nets = networkInterfaces() || {}
  const out = []
  for (const [iface, list] of Object.entries(nets)) {
    for (const item of list || []) {
      if (item && item.family === 'IPv4' && !item.internal) out.push({ iface, address: item.address })
    }
  }
  return out
}

function primaryAddress() {
  const list = lanAddresses()
  const wifi = list.find((item) => item.address.startsWith('192.168.')) || list.find((item) => item.address.startsWith('10.'))
  return (wifi || list[0] || { address: '127.0.0.1' }).address
}

function readBody(request) {
  return new Promise((resolveBody) => {
    let data = ''
    request.on('data', (chunk) => { if (data.length < 2e6) data += chunk })
    request.on('end', () => {
      try { resolveBody(JSON.parse(data || '{}')) } catch { resolveBody({}) }
    })
    request.on('error', () => resolveBody({}))
  })
}

function within(base, target) {
  const b = resolve(base).toLowerCase()
  const t = resolve(target).toLowerCase()
  const sep = process.platform === 'win32' ? '\\' : '/'
  return t === b || t.startsWith(b.endsWith(sep) ? b : b + sep)
}

function cleanDecisionLine(line) {
  return String(line || '').trim().replace(/^[-*]\s*/, '').trim()
}

const DECISION_READY = /待用户授权|留待用户|等用户|待授权|等确认|需用户|待拍板/
const DECISION_DONE = /用户已(同意|跳过)/

function decisionId(body) {
  return createHash('sha1').update(String(body), 'utf8').digest('hex').slice(0, 10)
}

function parseDecision(raw) {
  const body = cleanDecisionLine(raw)
  if (!body || body.indexOf('｜') < 0) return null
  const parts = body.split('｜').map((part) => part.trim())
  if (parts.length < 4) return null
  const done = DECISION_DONE.test(body)
  const choice = parts[3] || ''
  return {
    id: decisionId(body),
    raw: body,
    at: parts[0] || '',
    issue: parts[1] || '',
    options: parts[2] || '',
    choice,
    reason: parts[4] || '',
    scope: parts.slice(5).join('｜'),
    pending: !done && /^B/i.test(choice) && DECISION_READY.test(body),
    done,
  }
}

function parseDecisions(text, limit = 30) {
  const rows = String(text || '').split(/\r?\n/).filter((line) => line.trim())
  const parsed = []
  for (const raw of rows.slice(-limit)) {
    const item = parseDecision(raw)
    if (item) parsed.push(item)
  }
  return parsed.reverse()
}

export function startMobileServer(deps) {
  const logger = deps.logger
  const portBase = Math.max(1024, Number(deps.port || 8900))
  const state = { port: 0, code: '' }
  const tokens = new Map()
  const fails = { count: 0, until: 0 }
  const judgeCache = new Map()
  const statusCache = new Map()
  let server = null
  let closed = false

  const authFile = deps.statePath ? resolve(String(deps.statePath)) : ''

  const loadAuth = () => {
    if (!authFile || !existsSync(authFile)) return
    try {
      const data = JSON.parse(readFileSync(authFile, 'utf8'))
      if (/^\d{6}$/.test(String(data.code || ''))) state.code = String(data.code)
      const now = Date.now()
      for (const [token, exp] of Object.entries(data.tokens || {})) {
        if (Number(exp) > now) tokens.set(token, Number(exp))
      }
    } catch {}
  }

  const saveAuth = () => {
    if (!authFile) return
    try {
      mkdirSync(dirname(authFile), { recursive: true })
      const data = { code: state.code, tokens: Object.fromEntries(tokens), updatedAt: new Date().toISOString() }
      const tmp = authFile + '.tmp'
      writeFileSync(tmp, JSON.stringify(data, null, 1), 'utf8')
      renameSync(tmp, authFile)
    } catch (error) {
      logger?.warn?.('[manju-jianshi] mobile auth save failed: ' + String(error?.message ?? error))
    }
  }

  const rotate = () => {
    state.code = String(Math.floor(100000 + Math.random() * 900000))
    saveAuth()
  }

  loadAuth()
  if (!state.code) rotate()

  const allowed = (request) => {
    const cookie = String(request.headers.cookie || '')
    const m = cookie.match(/(?:^|;\s*)mjt=([a-f0-9]{16,})/)
    const header = String(request.headers['x-mobile-token'] || '')
    const token = m ? m[1] : header
    const exp = tokens.get(token)
    return Boolean(exp && exp > Date.now())
  }

  const sendJson = (response, status, data) => {
    response.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
    response.end(JSON.stringify(data))
  }

  const serveText = (response, type, text) => {
    response.writeHead(200, { 'content-type': type, 'cache-control': 'no-store' })
    response.end(text)
  }

  const serveUi = (name, response) => {
    const type = UI_TYPES[name]
    if (!type) return false
    const full = join(UI_DIR, name)
    if (!existsSync(full)) return false
    const staticCache = name === 'sw.js' || /\.(js|css)$/i.test(name) ? 'no-cache' : 'public, max-age=86400'
    response.writeHead(200, { 'content-type': type, 'cache-control': staticCache })
    response.end(readFileSync(full))
    return true
  }

  const readConfig = (project) => {
    try {
      const data = JSON.parse(deps.readText(join(project, '_config.json')))
      return data && typeof data === 'object' ? data : {}
    } catch {
      return {}
    }
  }

  const projectMeta = (project, name) => {
    const cfg = readConfig(project)
    let mtime = 0
    try { mtime = Math.floor(statSync(project).mtimeMs / 1000) } catch {}
    return {
      name: name || project.split(/[\\/]/).filter(Boolean).pop() || project,
      title: cfg.title || name || project,
      path: project,
      stage: cfg.stage || '',
      style: cfg.style || '',
      aspect: cfg.aspect || '',
      genre: cfg.genre || '',
      mtime,
      watch: deps.watchOf(project),
      stop: deps.stopOf(project),
    }
  }

  const scanProjects = () => {
    const out = []
    const roots = deps.roots || []
    for (const root of roots) {
      if (!existsSync(root)) continue
      const projects = []
      let names = []
      try { names = readdirSync(root) } catch {}
      for (const name of names) {
        if (name.startsWith('_') || name.startsWith('.')) continue
        const dir = join(root, name)
        let info
        try { info = statSync(dir) } catch { continue }
        if (!info.isDirectory() || !existsSync(join(dir, '_config.json'))) continue
        projects.push(projectMeta(dir, name))
      }
      projects.sort((a, b) => (b.mtime || 0) - (a.mtime || 0))
      out.push({ root, projects })
    }
    for (const root of deps.extraRoots || []) {
      if (!existsSync(root)) continue
      const walk = (dir, depth) => {
        if (depth > 2) return
        let entries = []
        try { entries = readdirSync(dir, { withFileTypes: true }) } catch { return }
        for (const entry of entries) {
          if (!entry.isDirectory() || entry.name.startsWith('_') || entry.name.startsWith('.')) continue
          const full = join(dir, entry.name)
          if (existsSync(join(full, '_config.json'))) out.push({ root: dir, projects: [projectMeta(full, entry.name)] })
          walk(full, depth + 1)
        }
      }
      walk(root, 0)
    }
    return { ok: true, roots: out, total: out.reduce((n, item) => n + item.projects.length, 0), scanned_at: new Date().toISOString() }
  }

  const projectList = () => scanProjects().roots.flatMap((item) => item.projects)

  const guardProject = (project) => {
    const roots = (deps.roots || []).concat(deps.extraRoots || [])
    return roots.some((root) => within(root, project))
  }

  const normalizeJudge = (raw) => {
    const rep = raw && Array.isArray(raw.projects) ? raw.projects[0] : null
    if (rep) {
      if (rep.user_stop && typeof rep.user_stop === 'object' && !rep.user_stop.stopped) rep.user_stop = false
      if (rep.watch === undefined) rep.watch = true
    }
    return raw
  }

  const invalidate = (project) => {
    judgeCache.delete(project)
    statusCache.delete(project)
  }

  const judgeOf = async (project, refresh) => {
    const cached = judgeCache.get(project)
    if (!refresh && cached && Date.now() - cached.at < 30000) return cached
    const data = await deps.judgeProject(project)
    const hit = { at: Date.now(), data: normalizeJudge(data) }
    judgeCache.set(project, hit)
    return hit
  }

  const statusOf = async (project, refresh) => {
    const cached = statusCache.get(project)
    if (!refresh && cached && Date.now() - cached.at < 60000) return cached
    const data = await deps.statusOf(project)
    const hit = { at: Date.now(), data }
    statusCache.set(project, hit)
    return hit
  }

  const handle = async (request, response) => {
    const url = new URL(request.url, 'http://mobile')
    const path = url.pathname.replace(/\/+$/, '') || '/'

    if (request.method === 'GET' && path === '/') {
      return serveText(response, 'text/html; charset=utf-8', readFileSync(join(UI_DIR, 'index.html'), 'utf8'))
    }
    if (request.method === 'GET' && path === '/manifest.webmanifest') {
      if (serveUi('manifest.webmanifest', response)) return
    }
    if (request.method === 'GET' && path === '/sw.js') {
      if (serveUi('sw.js', response)) return
    }
    if (request.method === 'GET' && path.startsWith('/icon-')) {
      const name = path.slice(1)
      if (UI_TYPES[name] && serveUi(name, response)) return
    }
    if (request.method === 'GET' && path.startsWith('/static/')) {
      const name = path.slice('/static/'.length)
      if (UI_TYPES[name] && serveUi(name, response)) return
      return sendJson(response, 404, { error: 'not found' })
    }

    if (request.method === 'POST' && path === '/api/pair') {
      if (Date.now() < fails.until) return sendJson(response, 429, { error: '尝试过多，请 15 分钟后再试' })
      const body = await readBody(request)
      const code = String(body.code || '').trim()
      if (!state.code || code !== state.code) {
        fails.count += 1
        if (fails.count >= MAX_FAILS) { fails.until = Date.now() + LOCK_MS; fails.count = 0 }
        return sendJson(response, 403, { error: '连接码不对' })
      }
      const token = randomBytes(16).toString('hex')
      tokens.set(token, Date.now() + TOKEN_TTL_MS)
      saveAuth()
      response.writeHead(200, {
        'content-type': 'application/json; charset=utf-8',
        'cache-control': 'no-store',
        'set-cookie': 'mjt=' + token + '; Path=/; HttpOnly; SameSite=Lax; Max-Age=' + Math.floor(TOKEN_TTL_MS / 1000),
      })
      response.end(JSON.stringify({ ok: true }))
      return
    }

    if (request.method === 'GET' && path === '/api/auth') {
      if (!allowed(request)) return sendJson(response, 401, { error: '未配对' })
      return sendJson(response, 200, { ok: true })
    }

    if (!allowed(request)) return sendJson(response, 401, { error: '未配对' })

    try {
      if (path === '/api/monitor/projects') {
        return sendJson(response, 200, scanProjects())
      }

      if (path === '/api/monitor/judge') {
        const project = resolve(String(url.searchParams.get('path') || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        if (!existsSync(join(project, '_config.json'))) return sendJson(response, 404, { ok: false, error: 'not a manju project' })
        const hit = await judgeOf(project, url.searchParams.get('refresh') === '1')
        const meta = projectMeta(project)
        return sendJson(response, 200, { ok: true, cached: false, ms: 0, project: meta, result: hit.data })
      }

      if (path === '/api/monitor/status') {
        const project = resolve(String(url.searchParams.get('path') || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        const hit = await statusOf(project, url.searchParams.get('refresh') === '1')
        if (!hit.data || hit.data.error) return sendJson(response, 500, { ok: false, error: (hit.data && hit.data.error) || '产出物读取失败' })
        return sendJson(response, 200, { ok: true, cached: false, ms: 0, status: hit.data })
      }

      if (path === '/api/monitor/decisions') {
        const project = resolve(String(url.searchParams.get('path') || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        const file = join(project, '_jobs', '决策记录.md')
        const exists = existsSync(file)
        const lines = exists ? parseDecisions(deps.readText(file), 30) : []
        return sendJson(response, 200, { ok: true, file, exists, lines, pending: lines.filter((item) => item.pending) })
      }

      if (request.method === 'POST' && path === '/api/monitor/decide') {
        const body = await readBody(request)
        const project = resolve(String(body.path || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        const choice = String(body.choice || '')
        if (choice !== 'agree' && choice !== 'skip') return sendJson(response, 400, { ok: false, error: 'choice 只能是 agree / skip' })
        const file = join(project, '_jobs', '决策记录.md')
        if (!existsSync(file)) return sendJson(response, 400, { ok: false, error: '没有决策记录文件' })
        const text = deps.readText(file)
        const rows = String(text || '').split(/\r?\n/)
        let hit = -1
        for (let i = 0; i < rows.length; i += 1) {
          const parsed = parseDecision(rows[i])
          if (parsed && parsed.id === String(body.id || '')) { hit = i; break }
        }
        if (hit < 0) return sendJson(response, 400, { ok: false, error: '没找到这条决策（可能已被电脑端处理）' })
        if (/用户已/.test(rows[hit])) return sendJson(response, 200, { ok: true, already: true })
        const stamp = new Date().toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-')
        rows[hit] = rows[hit].replace(/\s+$/, '') + '；用户已' + (choice === 'agree' ? '同意' : '跳过') + '（手机版 ' + stamp + '）'
        writeFileSync(file, rows.join('\n') + '\n', 'utf8')
        invalidate(project)
        return sendJson(response, 200, { ok: true })
      }

      if (request.method === 'POST' && path === '/api/monitor/watch') {
        const body = await readBody(request)
        const project = resolve(String(body.path || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        const enabled = body.enabled !== false
        deps.setWatch(project, enabled)
        deps.syncSchedule?.()
        invalidate(project)
        return sendJson(response, 200, { ok: true, watch: enabled })
      }

      if (request.method === 'POST' && path === '/api/monitor/stop') {
        const body = await readBody(request)
        const project = resolve(String(body.path || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        const stopped = body.stopped !== false
        deps.setUserStop(project, stopped)
        deps.syncSchedule?.()
        invalidate(project)
        return sendJson(response, 200, { ok: true, stop: stopped })
      }

      if (request.method === 'POST' && path === '/api/monitor/issue') {
        const body = await readBody(request)
        const project = resolve(String(body.path || ''))
        if (!guardProject(project)) return sendJson(response, 403, { error: 'project outside allowed roots' })
        if (String(body.action || '') !== 'handled') return sendJson(response, 400, { ok: false, error: '不支持的 action' })
        const data = await deps.markIssueHandled(project, String(body.issueId || ''))
        invalidate(project)
        return sendJson(response, 200, { ok: true, ...data })
      }

      if (path === '/api/monitor/text') {
        const target = resolve(String(url.searchParams.get('path') || ''))
        if (!guardProject(target)) return sendJson(response, 403, { error: 'path outside allowed roots' })
        if (!existsSync(target)) return sendJson(response, 404, { ok: false, error: '文件不存在' })
        let size = 0
        try { size = statSync(target).size } catch {}
        return sendJson(response, 200, { ok: true, text: deps.readText(target), path: target, size })
      }

      if (path === '/api/monitor/media') {
        const target = String(url.searchParams.get('path') || '')
        await deps.serveMedia(response, request, target, url.searchParams)
        return
      }

      return sendJson(response, 404, { error: 'not found' })
    } catch (error) {
      logger?.warn?.('[manju-jianshi] mobile error: ' + String(error?.stack ?? error))
      if (!response.headersSent) sendJson(response, 500, { ok: false, error: String(error?.message ?? error) })
      else response.end()
    }
  }

  const listen = () => new Promise((resolveListen, reject) => {
    const tryPort = (candidate) => {
      const s = createServer((req, res) => { handle(req, res) })
      s.once('error', (error) => {
        if (!closed && candidate < portBase + 20) { tryPort(candidate + 1); return }
        reject(error)
      })
      s.listen(candidate, '0.0.0.0', () => {
        server = s
        state.port = candidate
        resolveListen({ port: candidate, url: 'http://' + primaryAddress() + ':' + candidate })
      })
    }
    tryPort(portBase)
  })

  function currentInfo() {
    return {
      url: 'http://' + primaryAddress() + ':' + state.port,
      port: state.port,
      code: state.code,
      expiresAt: 0,
      pairPersist: true,
      paired: tokens.size,
      ips: lanAddresses().map((item) => 'http://' + item.address + ':' + state.port),
    }
  }

  const ready = listen().catch((error) => {
    logger?.warn?.('[manju-jianshi] mobile server failed: ' + String(error?.message ?? error))
    return null
  })

  return {
    ready,
    info: () => currentInfo(),
    rotate,
    close: () => {
      closed = true
      try { server?.close() } catch {}
    },
  }
}
