/**
 * dsh-manju-jianshi — Host 半。
 *
 * 给左侧面板「监工台」提供数据：
 *   1. /align   跑 manju-v2-jianshi 的版本对齐（wb 版 manju-v3 与快照比对）
 *   2. /judge   对一个项目跑监工判定（阶段链、停点、异常、下一步），输出 jianshi.py --json
 *   3. /projects 扫描 projectRoots 下的 manju 项目
 *   4. /media   按 HTTP Range 输出项目内图片/视频（页面不能直接读本地文件）
 *   5. /open    资源管理器打开文件或目录
 *
 * 只读：不改项目文件。监工脚本本身也是只读的。
 */
import { spawn } from 'node:child_process'
import { appendFileSync, createReadStream, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync } from 'node:fs'
import { readFile, readdir, stat } from 'node:fs/promises'
import { appendFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { dirname, extname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'
import { startMobileServer } from './mobile.js'
import { createThumbService } from './thumb.js'

export const name = '@local/dsh-manju-jianshi'

const PREFIX = '/api/manju-jianshi'
const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url))
const HOME = homedir()
const MANJU_STATUS_CANDIDATES = [
  process.env.MANJU_STATUS_SCRIPT,
  join(homedir(), '.dsh', 'profiles', 'desktop', 'node_modules', '@local', 'dsh-manju-monitor', 'manju_status.py'),
  'C:/Users/Administrator/Aurabot/qq-chats/dsh-manju-monitor/manju_status.py',
].filter(Boolean)

const WINDOWS_ROOTS = ['D:/漫剧项目']
const WINDOWS_EXTRA_ROOTS = ['D:/漫剧项目/_售卖验收']
// 便携：默认用当前用户 home 下的路径；老机器上已存在的 _jianshi 状态目录继续沿用
const LEGACY_DATA_DIR = 'C:/Users/Administrator/Aurabot/qq-chats/_jianshi'
const DEFAULT_DATA_DIR = join(HOME, '.dsh', 'plugin-data', 'dsh-manju-jianshi')
let DATA_DIR = existsSync(LEGACY_DATA_DIR) ? LEGACY_DATA_DIR : DEFAULT_DATA_DIR
const dataFile = (name) => join(DATA_DIR, name)
const DEFAULT_JIANSHI = join(HOME, '.dsh', 'skills', 'manju-v2-jianshi', 'scripts', 'jianshi.py')
function findLibtv() {
  const candidates = [
    process.env.DSH_LIBTV_EXE,
    join(HOME, '.libtv', 'libtv'),
    join(HOME, '.libtv', 'libtv.exe'),
    'C:/Users/Administrator/.libtv/libtv.EXE',
  ]
  for (const item of candidates) if (item && existsSync(item)) return item
  return process.platform === 'win32' ? 'C:/Users/Administrator/.libtv/libtv.EXE' : join(HOME, '.libtv', 'libtv')
}
const LIBTV_EXE = findLibtv()
const REDO_JOBS = new Map()
const NODE_JOBS = new Map()
const MANJU_V3_SCRIPTS = join(HOME, '.workbuddy', 'skills', 'manju-v3', 'scripts')
const STITCH_SCRIPT = join(HOME, '.workbuddy', 'skills', 'manju-v3', 'scripts', 'stitch_assets.py')
const ASSET_STAGES = [
  { dir: '03_设定图', label: '设定图', jobs: ['p2.json', 'p2b.json'] },
  { dir: '04_精修', label: '精修', jobs: ['p3a.json', 'p3b.json'] },
  { dir: '05_多状态', label: '多状态', jobs: ['p3b.json'] },
]
function isWindowsDrive(value) {
  return /^[A-Za-z]:[\\/]/.test(String(value || '').trim())
}

function findPython() {
  if (process.env.DSH_MANJU_PYTHON && existsSync(process.env.DSH_MANJU_PYTHON)) return process.env.DSH_MANJU_PYTHON
  const base = join(HOME, '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python')
  for (const rel of ['python.exe', 'bin/python3', 'python3']) {
    const candidate = join(base, rel)
    if (existsSync(candidate)) return candidate
  }
  return process.platform === 'win32' ? 'python' : 'python3'
}

function configuredRoots(value, windowsDefaults, fallbackRel) {
  const items = Array.isArray(value) ? value : typeof value === 'string' ? value.split(';') : []
  const raw = items.map((item) => (typeof item === 'string' ? item.trim() : '')).filter(Boolean)
  const chosen = process.platform === 'win32' ? raw : raw.filter((item) => !isWindowsDrive(item))
  const roots = chosen.length ? chosen : (process.platform === 'win32' ? windowsDefaults : [join(HOME, fallbackRel)])
  return roots.map((item) => resolve(item))
}

const DEFAULT_PYTHON = findPython()

function usablePython(configured) {
  const value = String(configured || '').trim()
  if (!value) return DEFAULT_PYTHON
  if (existsSync(value)) return value
  if (process.platform !== 'win32' && (/python\.exe/i.test(value) || isWindowsDrive(value))) return DEFAULT_PYTHON
  if (!/[\\/]/.test(value)) return value
  return DEFAULT_PYTHON
}

function firstExisting(paths) {
  for (const item of paths) if (item && existsSync(item)) return item
  return ''
}

/** WorkBuddy 的 node 与 CLI 在每个人机器上版本/安装位置不同，这里按常见位置自动找，失败再由配置兜底。 */
function findWbNode() {
  const dir = join(HOME, '.workbuddy', 'binaries', 'node', 'versions')
  try {
    for (const version of readdirSync(dir)) {
      for (const rel of ['node.exe', 'bin/node']) {
        const candidate = join(dir, version, rel)
        if (existsSync(candidate)) return candidate
      }
    }
  } catch {}
  return ''
}

function findWbCli() {
  return firstExisting([
    process.env.DSH_WB_CLI,
    'D:/program files/wb/WorkBuddy/resources/app.asar.unpacked/cli/dist/codebuddy-lite-wb.mjs',
    'C:/Program Files/wb/WorkBuddy/resources/app.asar.unpacked/cli/dist/codebuddy-lite-wb.mjs',
    join(HOME, 'AppData', 'Local', 'Programs', 'wb', 'WorkBuddy', 'resources', 'app.asar.unpacked', 'cli', 'dist', 'codebuddy-lite-wb.mjs'),
    join(HOME, 'AppData', 'Local', 'Programs', 'WorkBuddy', 'resources', 'app.asar.unpacked', 'cli', 'dist', 'codebuddy-lite-wb.mjs'),
  ])
}

const WB_NODE = process.env.DSH_WB_NODE || findWbNode()
const WB_CLI = process.env.DSH_WB_CLI || findWbCli()
/** 传给 jianshi.py 的环境（便携路径）；apply 时按配置填充。 */
let JIANSHI_ENV = {}

function normPathKey(value) {
  return String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

function readForgotten() {
  try {
    const doc = JSON.parse(readFileSync(dataFile('forgotten-projects.json'), 'utf8'))
    return Array.isArray(doc) ? doc : []
  } catch {
    return []
  }
}

function writeForgotten(list) {
  try {
    writeFileSync(dataFile('forgotten-projects.json'), JSON.stringify([...new Set(list)], null, 1), 'utf8')
    return true
  } catch {
    return false
  }
}

function isForgotten(project) {
  const key = normPathKey(project)
  return readForgotten().some((item) => normPathKey(item) === key)
}

function readAligned() {
  try {
    return JSON.parse(readFileSync(dataFile('aligned-projects.json'), 'utf8'))
  } catch {
    return {}
  }
}

function markAligned(project, version) {
  const marks = readAligned()
  marks[project] = { at: new Date().toISOString(), version }
  try {
    writeFileSync(dataFile('aligned-projects.json'), JSON.stringify(marks, null, 1), 'utf8')
  } catch {}
}

function readWatchStates() {
  try {
    return JSON.parse(readFileSync(dataFile('watch-state.json'), 'utf8'))
  } catch {
    return {}
  }
}

/** 用户手动停止标记（硬边界）：一次写文件，jianshi.py 与 /nudge 都读它。 */
function readUserStops() {
  try {
    return JSON.parse(readFileSync(dataFile('user-stop.json'), 'utf8'))
  } catch {
    return {}
  }
}

function writeUserStops(marks) {
  return writeUserStopsFile(dataFile('user-stop.json'), marks)
}

function writeUserStopsFile(file, marks) {
  try {
    writeFileSync(file, JSON.stringify(marks, null, 1), 'utf8')
    return true
  } catch {
    return false
  }
}
const IMAGE_EXT = new Set(['.png', '.jpg', '.jpeg', '.webp', '.bmp'])
const MEDIA_EXT = new Set([...IMAGE_EXT, '.gif', '.mp4', '.mov', '.webm', '.m4v'])
const MEDIA_TYPES = {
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
}
const RESET_DIRS = ['01_总表', '02_提示词', '03_设定图', '04_精修', '05_多状态', '06_分镜', '07_音色', '08_成片', '_jobs', '_监控', '_审查']
const MANJU_MARKERS = ['00_剧本分段', '01_总表', '02_提示词', '_jobs', '08_成片', '03_设定图']

function rootsFrom(config) {
  return configuredRoots(config?.projectRoots, WINDOWS_ROOTS, '漫剧项目')
}

function within(base, target) {
  const b = resolve(base).toLowerCase()
  const t = resolve(target).toLowerCase()
  if (process.platform === 'win32') return t === b || t.startsWith(b.endsWith(sep) ? b : b + sep)
  return t === b || t.startsWith(b + sep)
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
  try {
    const child = spawn(program, args, { detached: true, stdio: 'ignore' })
    child.on('error', () => {})
    child.unref()
  } catch {}
}

/** 跑 jianshi.py，返回解析后的 JSON。 */
function runJianshi(ctx, python, script, args, timeoutMs = 90000) {
  return new Promise((resolveRun, reject) => {
    if (!existsSync(script)) {
      reject(new Error(`监工脚本不存在：${script}`))
      return
    }
    const child = spawn(python, ['-I', '-X', 'utf8', script, ...args], {
      windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', ...JIANSHI_ENV },
    })
    let out = ''
    let err = ''
    let done = false
    const timer = setTimeout(() => {
      if (done) return
      done = true
      try { child.kill() } catch {}
      reject(new Error(`监工脚本超时（${Math.round(timeoutMs / 1000)}s）`))
    }, timeoutMs)
    child.stdout.on('data', (chunk) => { out += chunk.toString('utf8') })
    child.stderr.on('data', (chunk) => { err += chunk.toString('utf8') })
    child.on('error', (error) => {
      if (done) return
      done = true
      clearTimeout(timer)
      reject(error)
    })
    child.on('close', (code) => {
      if (done) return
      done = true
      clearTimeout(timer)
      if (code !== 0 && !out.trim()) {
        reject(new Error((err || out || `exit ${code}`).trim().slice(-900)))
        return
      }
      try {
        resolveRun(JSON.parse(out))
      } catch {
        reject(new Error(`监工脚本输出不是 JSON：${(err || out).trim().slice(-500)}`))
      }
    })
  })
}

function extraRootsFrom(config) {
  return configuredRoots(config?.extraRoots, WINDOWS_EXTRA_ROOTS, join('漫剧项目', '_售卖验收'))
}

async function scanNested(root) {
  const projects = []
  const walk = async (dir, depth) => {
    if (depth > 2) return
    const entries = await readdir(dir, { withFileTypes: true }).catch(() => [])
    for (const entry of entries) {
      if (!entry.isDirectory()) continue
      // 跳过 _ 开头/隐藏目录（_等价测试 等），避免测试副本刷满下拉
      if (entry.name.startsWith('_') || entry.name.startsWith('.')) continue
      const full = join(dir, entry.name)
      if (existsSync(join(full, '_config.json'))) {
        const names = await readdir(full).catch(() => [])
        if (MANJU_MARKERS.some((marker) => names.includes(marker))) {
          let title = entry.name
          let stage = ''
          try {
            const cfg = JSON.parse((await readFile(join(full, '_config.json'), 'utf8')).replace(/^\uFEFF/, ''))
            if (cfg.title) title = cfg.title
            stage = cfg.stage ?? ''
          } catch {}
          const info = await stat(full).catch(() => null)
          projects.push({
            name: entry.name,
            title,
            path: full,
            stage,
            mtime: info?.mtime?.toISOString() ?? '',
          })
        }
      }
      await walk(full, depth + 1)
    }
  }
  await walk(root, 0)
  projects.sort((a, b) => b.mtime.localeCompare(a.mtime))
  return projects
}

/** 巡检与监工开关联动：有在制项目在监工 → 开巡检；全部暂停/停止 → 关巡检。 */
async function syncMonitorSchedule(ctx, python, script) {
  try {
    const schedule = ctx && typeof ctx.get === 'function' ? ctx.get('schedule') : null
    if (!schedule || typeof schedule.catalog !== 'function') return { ok: false, reason: 'schedule-service-unavailable' }
    const out = await runJianshi(null, python, script, ['--json'], 120000)
    const projects = (out && out.projects) || []
    const watching = projects.filter((p) => p && p.watch !== false && !(p.user_stop && p.user_stop.stopped))
    const wantActive = watching.length > 0
    const catalog = await schedule.catalog()
    const target = (catalog || []).find((item) => String(item.title || '').includes('wb 漫剧监工巡检'))
    if (!target) return { ok: false, reason: 'task-not-found' }
    const isActive = target.status === 'active'
    if (isActive !== wantActive) {
      await schedule.edit({ id: target.id, action: 'update', patch: { active: wantActive } })
      try {
        appendFileSync(dataFile('action-log.jsonl'), JSON.stringify({
          at: new Date().toISOString(),
          action: 'monitor-sync',
          result: wantActive ? 'opened' : 'closed',
          note: 'watching=' + watching.length,
        }) + '\n', 'utf8')
      } catch {}
    }
    return { ok: true, active: wantActive, changed: isActive !== wantActive, watching: watching.length }
  } catch (error) {
    return { ok: false, reason: String(error?.message ?? error) }
  }
}

/* ------------------------------------------------------------------ 扫描 */

async function listProjects(roots, extraRoots = []) {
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
        const names = await readdir(dir).catch(() => [])
        if (!MANJU_MARKERS.some((marker) => names.includes(marker))) continue
        if (isForgotten(dir)) continue
        let title = entry.name
        let stage = ''
        try {
          const cfg = JSON.parse((await readFile(configPath, 'utf8')).replace(/^\uFEFF/, ''))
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
  for (const root of extraRoots) {
    const exists = existsSync(root)
    const projects = exists ? await scanNested(root) : []
    out.push({ path: root, exists, projects })
  }
  // 每个项目带监工状态（给下拉列表标点）
  const watch = readWatchStates()
  const stops = readUserStops()
  const decorate = (p) => ({
    ...p,
    watch: watch[p.path]?.enabled !== false,
    stop: Boolean(stops[p.path]?.stopped),
  })
  return out.map((root) => ({ ...root, projects: (root.projects || []).map(decorate) }))
}

/* ------------------------------------------------------------------ 媒体 */

function parseRange(header, size) {
  const match = /^bytes=(\d*)-(\d*)$/.exec(String(header || '').trim())
  if (!match) return null
  let start = match[1] === '' ? null : Number(match[1])
  let end = match[2] === '' ? null : Number(match[2])
  if (start === null && end === null) return null
  if (start === null) {
    start = Math.max(0, size - end)
    end = size - 1
  } else if (end === null || end >= size) {
    end = size - 1
  }
  if (start < 0 || start > end || start >= size) return null
  return { start, end }
}

let THUMBS = null
let MEDIA_LOGGER = null

function mediaEtag(info) {
  return '"' + info.size.toString(16) + '-' + Math.floor(info.mtimeMs).toString(16) + '"'
}

function isNotModified(request, etag) {
  const header = String(request.headers?.['if-none-match'] || '')
  if (!header) return false
  return header.split(',').some((item) => {
    const value = item.trim()
    return value === etag || value === 'W/' + etag
  })
}

function sendFile(response, request, file, type, etag, info, cacheControl) {
  const base = { etag, 'cache-control': cacheControl, 'accept-ranges': 'bytes' }
  if (isNotModified(request, etag)) {
    response.writeHead(304, base)
    response.end()
    return
  }
  const range = request.headers?.range ? parseRange(request.headers.range, info.size) : null
  if (range) {
    response.writeHead(206, {
      ...base,
      'content-type': type,
      'content-range': `bytes ${range.start}-${range.end}/${info.size}`,
      'content-length': range.end - range.start + 1,
    })
    if (request.method === 'HEAD') return response.end()
    pipeFile(createReadStream(file, { start: range.start, end: range.end }), response)
    return
  }
  response.writeHead(200, {
    ...base,
    'content-type': type,
    'content-length': info.size,
    'last-modified': new Date(info.mtimeMs).toUTCString(),
  })
  if (request.method === 'HEAD') return response.end()
  pipeFile(createReadStream(file), response)
}

/** 文件在这期间被删/占用时别让读流出未捕获异常把宿主带崩。 */
function pipeFile(stream, response) {
  stream.on('error', () => {
    try { response.destroy() } catch {}
  })
  stream.pipe(response)
}

async function serveMedia(roots, response, request, target, params) {
  const resolved = resolve(target)
  if (!roots.some((root) => within(root, resolved))) return json(response, 403, { error: 'path outside allowed roots' })
  const ext = extname(resolved).toLowerCase()
  if (!MEDIA_EXT.has(ext)) return json(response, 415, { error: 'unsupported media type' })
  const info = await stat(resolved).catch(() => null)
  if (!info?.isFile()) return json(response, 404, { error: 'not found' })
  // 手机端带 w=<宽度> 要缩略图：2K 原图 3~8MB，缩略图 15~40KB。转换失败回落原图，宁慢不白屏。
  const width = Number(params?.get?.('w') || 0)
  if (THUMBS && THUMBS.enabled && IMAGE_EXT.has(ext) && Number.isFinite(width) && width > 0) {
    try {
      const hit = await THUMBS.ensure(resolved, { width, quality: Number(params?.get?.('q') || 72) })
      const thumbInfo = await stat(hit.file)
      if (thumbInfo.isFile()) {
        sendFile(response, request, hit.file, 'image/jpeg', '"' + hit.key + '"', thumbInfo, 'public, max-age=604800, immutable')
        return
      }
    } catch (error) {
      MEDIA_LOGGER?.warn?.('[manju-jianshi] thumbnail fallback: ' + String(error?.message ?? error))
    }
  }
  sendFile(response, request, resolved, MEDIA_TYPES[ext], mediaEtag(info), info, 'private, max-age=3600')
}

/* ------------------------------------------------------------------ HTTP */

const judgeCache = new Map()

/* ------------------------------------------------------------------ 纠正 wb（nudge） */
const nudgeJobs = new Map()
let nudgeSeq = 0

/** 从监工判定的会话清单里挑一个下发目标：项目绑定会话优先，其次标题命中，最后最近活动。 */
const PRIMARY_FILE = dataFile('primary-sessions.json')
const readPrimarySessions = () => {
  try { return JSON.parse(readFileSync(PRIMARY_FILE, 'utf8')) || {} } catch { return {} }
}

function pickSession(judge, sessionId, projectPath) {
  const sessions = (judge && judge.sessions && judge.sessions.sessions) || []
  if (sessionId) {
    // 支持 8 位前缀：wb CLI 的 --resume 需要完整 UUID，传前缀会 resume 失败、被迫新建会话
    const hit = sessions.find((item) => item.id === sessionId) ||
      sessions.find((item) => item.id && String(item.id).startsWith(sessionId))
    return hit || { id: sessionId, cwd: '', title: '', minutes_ago: null }
  }
  const primaryId = readPrimarySessions()[projectPath]
  if (primaryId) {
    const hit = sessions.find((item) => item.id === primaryId)
    if (hit) return hit
    return { id: primaryId, cwd: '', title: '主会话', minutes_ago: null }
  }
  const norm = (value) => String(value || '').toLowerCase().replace(/\//g, '\\')
  const proj = norm(projectPath).replace(/\\+$/, '')
  const projName = proj.split('\\').filter(Boolean).pop() || ''
  if (proj) {
    const bound = sessions.filter((item) => item.cwd && norm(item.cwd).replace(/\\+$/, '').startsWith(proj))
    if (bound.length) return bound[0]
  }
  const keyword = projName.slice(0, 4)
  if (keyword) {
    const titleHit = sessions.find((item) => String(item.title || '').includes(keyword))
    if (titleHit) return titleHit
  }
  const candidates = sessions.filter((item) => typeof item.minutes_ago === 'number' && item.minutes_ago <= 360)
  const preferred = candidates.find((item) => /manju|漫剧|V2/i.test(item.title || ''))
  return preferred || candidates[0] || sessions[0] || null
}

/** 拼一条能直接交给 wb 会话的纠偏指令（按 manju-v3 口径）。 */
function buildNudgePrompt(rep, project) {
  const anomalies = (rep && rep.anomalies) || []
  const warnings = (rep && rep.warnings) || []
  const lines = []
  lines.push('【监工纠偏指令 · manju-v3】')
  lines.push('项目：' + project)
  if (rep) {
    lines.push('当前判定：' + (rep.next_step ? '停在「' + rep.next_step + '」之前，链路有缺口' : '链路完整'))
    lines.push('最后改动：' + (rep.last_change || '-') + '（' + Math.round(rep.minutes_since_change || 0) + ' 分钟前）')
    if (rep.chain) {
      const c = rep.chain
      lines.push('阶段链：分镜 ' + (c['分镜稿'] ?? '-') + ' / 封存 ' + (c['封存'] ?? '-') + ' / 分组 ' + (c['分组'] ?? '-') +
        ' / 场景coverage ' + (c.scene_coverage ? '有' : '无') + ' / 视频节点 ' + (c['视频节点'] ?? 0) + ' / 成片 ' + (c['成片mp4'] ?? 0))
    }
  }
  if (anomalies.length) {
    lines.push('必须处理：')
    for (const item of anomalies) lines.push('- ' + item[0] + '：' + item[1])
  }
  if (warnings.length) {
    lines.push('提醒：')
    for (const item of warnings.slice(0, 6)) lines.push('- ' + item[0] + '：' + item[1])
  }
  lines.push('要求：这是「续跑指令」，不是单步任务。按本项目流程（manju-v3）从当前第一个缺口继续往下推进，')
  lines.push('停点按模式：一键成片/继续推进只按 v3 两停点（开工五问已在监工台点过，实际只剩首轮资产终态确认；确认后分镜、建节点、全量视频、成片都继续）；资产段/分镜段/两个都要/小样测试做到本段末停（资产段=停点②汇总+音色试听；分镜段=分镜稿+封存+分组；小样测试=测试集跑完）。中间不要停、不要问用户、不要等确认、不要新建会话；')
  lines.push('失败处置按 v3：视频节点审核不通过不重试、不降画质、不拆尾段，直接删节点重建后再提；图片/音色原样重提 1 次，仍拦截按「审核拦截改写」改到通过，非角色最多 5 轮（未成年/性/极端血腥 2 轮）；角色资产卡审转子任务、只改语法、不设上限；没生成成功的非角色资产重跑同一节点最多 2 次；角色资产失败不 retry，记录并隔离依赖；额度/算力错误立即停批并报告；')
  lines.push('用户手工改的分镜稿是新基准：走 storyboard.py rebaseline 重封存，不许退回旧稿；')
  lines.push('每个自主决定追加一行到项目的 _jobs/决策记录.md；')
  lines.push('结束前把「停在哪一步、下一步是什么、需要用户拍板什么」写入 <项目>/_jobs/接续.md，监工下一轮按它接力，不要让流程断掉。')
  lines.push('做完或在真停点才停。')
  return lines.join('\n')
}

function runAutomation(job) {
  job.mode = 'automation'
  job.status = 'automation'
  job.message = job.message || '已写入 wb 内部 automation（客户交付路径，不需要 CLI 登录）'
  try {
    const promptFile = join(PLUGIN_DIR, '_nudge_prompt.txt')
    writeFileSync(promptFile, job.prompt, 'utf8')
    const py = spawn(
      DEFAULT_PYTHON,
      [join(PLUGIN_DIR, 'scripts', 'nudge_automation.py'), '--project', job.project, '--prompt-file', promptFile],
      { windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8' } },
    )
    py.stdout.on('data', (chunk) => { job.automationOutput = (job.automationOutput || '') + chunk.toString('utf8') })
    py.stderr.on('data', (chunk) => { job.automationOutput = (job.automationOutput || '') + chunk.toString('utf8') })
  } catch (error) {
    job.status = 'error'
    job.message = '写 automation 失败：' + String(error?.message ?? error)
  }
  return job
}

function runNudge(job, wb = {}) {
  job.status = 'running'
  job.startedAt = Date.now()
  job.output = ''
  const args = [wb.cli || WB_CLI, '--resume', job.sessionId, '-p', job.prompt, '-y', '--output-format', 'text']
  let child
  try {
    child = spawn(wb.node || WB_NODE, args, {
      cwd: job.cwd && existsSync(job.cwd) ? job.cwd : undefined,
      windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    })
  } catch (error) {
    job.status = 'error'
    job.error = String(error?.message ?? error)
    return
  }
  job.child = child
  const append = (chunk) => {
    job.output = (job.output + chunk.toString('utf8')).slice(-24000)
  }
  child.stdout.on('data', append)
  child.stderr.on('data', append)
  child.on('error', (error) => {
    job.status = 'error'
    job.error = String(error?.message ?? error)
  })
  child.on('close', (code) => {
    job.status = code === 0 ? 'done' : 'failed'
    job.exitCode = code
    job.endedAt = Date.now()
    // CLI 通道不通（会话在 wb app 侧、CLI 未登录）→ 降级写 wb 定时任务
    if (/No conversation found|Authentication required|not logged in/i.test(job.output || '')) {
      job.mode = 'automation'
      job.status = 'automation'
      job.message = 'CLI 通道不可用（wb 会话不在 CLI 侧 / CLI 未登录），已写入 wb 定时任务；重启 wb 后自动执行'
      runAutomation(job)
    }
  })
  job.timer = setTimeout(() => {
    if (job.status === 'running') {
      try { child.kill() } catch {}
      job.status = 'timeout'
      job.endedAt = Date.now()
    }
  }, 15 * 60 * 1000)
}

function nudgeView(job) {
  return {
    id: job.id,
    project: job.project,
    sessionId: job.sessionId,
    sessionTitle: job.sessionTitle,
    status: job.status,
    mode: job.mode || 'cli',
    message: job.message || '',
    automationOutput: (job.automationOutput || '').slice(-800),
    exitCode: job.exitCode ?? null,
    error: job.error || '',
    startedAt: job.startedAt,
    endedAt: job.endedAt ?? null,
    prompt: job.prompt,
    outputTail: (job.output || '').slice(-3000),
  }
}

/** 读一个文本文件的最后几行，给「怎么解决的」用。 */
async function readLastLines(file, maxLines = 24) {
  try {
    const text = await readFile(file, 'utf8')
    const lines = text
      .split(/\r?\n/)
      .map((line) => line.trimEnd())
      .filter((line) => line.trim() && !line.trim().startsWith('# '))
      .slice(-maxLines)
    return { file, exists: true, lines }
  } catch {
    return { file, exists: false, lines: [] }
  }
}

async function handle(routes, request, response) {
  const url = new URL(request.url, `http://${request.headers.host ?? 'localhost'}`)
  const path = (url.pathname.slice(PREFIX.length) || '/').replace(/\/+$/, '') || '/'
  const query = Object.fromEntries(url.searchParams.entries())
  const { roots, extraRoots, python, script, wb, ctx, mobile } = routes

  if (request.method === 'GET' && path === '/mobile/info') {
    return json(response, 200, mobile ? mobile.info() : { error: '手机版未启用' })
  }

  if (request.method === 'POST' && path === '/mobile/rotate') {
    mobile?.rotate()
    return json(response, 200, mobile ? mobile.info() : { error: '手机版未启用' })
  }

  if (request.method === 'GET' && path === '/health') {
    return json(response, 200, {
      ok: true,
      plugin: '@local/dsh-manju-jianshi',
      roots: roots.map((root) => ({ path: root, exists: existsSync(root) })),
      script,
      scriptExists: existsSync(script),
      python,
      node: process.version,
    })
  }

  if (request.method === 'GET' && path === '/projects') {
    return json(response, 200, { roots: await listProjects(roots, extraRoots) })
  }

  if (request.method === 'POST' && path === '/resync') {
    const body = await readBody(request).catch(() => ({}))
    try {
      const out = await runJianshi(null, python, script, ['--resync'], 120000)
      if (out && out.ok) {
        const project = String(body.project ?? '').trim()
        if (project) markAligned(resolve(project), out.version)
      }
      judgeCache.clear()
      return json(response, 200, out)
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/align') {
    try {
      const data = await runJianshi(null, python, script, ['--align', '--json'], 90000)
      return json(response, 200, data)
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/judge') {
    const project = resolve(String(query.project ?? '').trim())
    if (!String(query.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    if (!existsSync(join(project, '_config.json'))) return json(response, 404, { error: 'not a manju project' })
    const key = project.toLowerCase()
    // 新项目首次监工：先扫描 manju-v3 技能、重新对齐监工颗粒度，再判定
    if (query.resync === '1' || !readAligned()[project]) {
      try {
        const out = await runJianshi(null, python, script, ['--resync'], 120000)
        if (out && out.ok) markAligned(project, out.version)
      } catch {}
    }
    const cached = judgeCache.get(key)
    if (query.refresh !== '1' && cached && Date.now() - cached.at < 5000) return json(response, 200, cached.payload)
    try {
      const payload = await runJianshi(null, python, script, ['--project', project, '--json'], 120000)
      judgeCache.set(key, { at: Date.now(), payload })
      return json(response, 200, payload)
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/status') {
    const project = resolve(String(query.project ?? '').trim())
    if (!String(query.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const status = await routes.statusOf(project)
      return json(response, 200, { status })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/decisions') {
    const project = resolve(String(query.project ?? '').trim())
    if (!String(query.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const decisions = await readLastLines(join(project, '_jobs', '决策记录.md'), 24)
    const auditLog = await readLastLines(routes.auditLog, 12)
    return json(response, 200, { project, decisions, audit_log: auditLog })
  }

  if (request.method === 'GET' && path === '/nudge/preview') {
    const project = resolve(String(query.project ?? '').trim())
    if (!String(query.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const judge = await runJianshi(null, python, script, ['--project', project, '--json'], 120000)
      const rep = (judge.projects || [])[0] || null
      const session = pickSession(judge, String(query.sessionId ?? '').trim() || undefined, project)
      if (!session) return json(response, 404, { error: '没有可用的 wb 会话' })
      return json(response, 200, {
        session,
        prompt: buildNudgePrompt(rep, project),
        busy: typeof session.minutes_ago === 'number' && session.minutes_ago <= 2,
        sessions: (judge.sessions && judge.sessions.sessions) || [],
      })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/nudge') {
    const body = await readBody(request)
    if (!wb?.cli || !wb?.node) {
      return json(response, 500, {
        error: '未找到 WorkBuddy CLI / node：请在插件配置里填 wbCli、wbNode，或设置环境变量 DSH_WB_CLI、DSH_WB_NODE',
      })
    }
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    if (!existsSync(join(project, '_config.json'))) return json(response, 404, { error: 'not a manju project' })
    try {
      const judge = await runJianshi(null, python, script, ['--project', project, '--json'], 120000)
      const rep = (judge.projects || [])[0] || null
      if (rep && rep.user_stop && rep.user_stop.stopped) {
        return json(response, 409, {
          error: '用户已手动停止该项目，监工不接手、不 nudge；先解除手动停止标记再下发',
        })
      }
      const session = pickSession(judge, body.sessionId ? String(body.sessionId) : undefined, project)
      if (!session) return json(response, 404, { error: '没有可用的 wb 会话' })
      if (typeof session.minutes_ago === 'number' && session.minutes_ago <= 2) {
        return json(response, 409, {
          error: `目标会话 ${String(session.id).slice(0, 8)} 正在运行（${session.minutes_ago} 分钟前有活动），等它空闲再下发`,
        })
      }
      const id = 'nudge-' + (++nudgeSeq) + '-' + Date.now()
      const job = {
        id,
        project,
        sessionId: session.id,
        sessionTitle: session.title || '',
        cwd: session.cwd || '',
        prompt: body.prompt ? String(body.prompt) : buildNudgePrompt(rep, project),
      }
      nudgeJobs.set(id, job)
      if (nudgeJobs.size > 20) {
        const first = nudgeJobs.keys().next().value
        nudgeJobs.delete(first)
      }
      runNudge(job, wb)
      return json(response, 200, {
        ok: true,
        id,
        session: session.id,
        sessionTitle: session.title || '',
        status: job.status,
        prompt: job.prompt,
      })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/nudge/status') {
    const job = nudgeJobs.get(String(query.id ?? ''))
    if (!job) return json(response, 404, { error: 'nudge not found' })
    return json(response, 200, nudgeView(job))
  }

  if (request.method === 'POST' && path === '/watch') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const states = readWatchStates()
    states[project] = {
      enabled: body.enabled !== false,
      at: new Date().toISOString(),
      note: String(body.note ?? ''),
    }
    if (!writeUserStopsFile(dataFile('watch-state.json'), states)) return json(response, 500, { error: '写监工开关失败' })
    judgeCache.clear()
    const schedule = await syncMonitorSchedule(ctx, python, script)
    return json(response, 200, { ok: true, project, enabled: body.enabled !== false, states, schedule })
  }

  if (request.method === 'POST' && path === '/reset-project') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
      const archiveRoot = join(project, '_重置归档', stamp)
      mkdirSync(archiveRoot, { recursive: true })
      const moved = []
      for (const dir of RESET_DIRS) {
        const from = join(project, dir)
        if (!existsSync(from)) continue
        try {
          renameSync(from, join(archiveRoot, dir))
          moved.push(dir)
        } catch {}
      }
      judgeCache.clear()
      return json(response, 200, { ok: true, project, archive: archiveRoot, moved })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/unforget') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    const key = normPathKey(project)
    const rest = readForgotten().filter((item) => normPathKey(item) !== key)
    writeForgotten(rest)
    judgeCache.clear()
    return json(response, 200, { ok: true, project, forgotten: rest.length })
  }

  if (request.method === 'GET' && path === '/forgotten') {
    return json(response, 200, { projects: readForgotten() })
  }

  if (request.method === 'GET' && path === '/videos') {
    const project = resolve(String(query.project ?? '').trim())
    if (!query.project) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const outDir = join(project, '08_成片')
      const episodes = []
      let eps = []
      try { eps = (await readdir(outDir, { withFileTypes: true })).filter((d) => d.isDirectory() && /^EP\d+$/i.test(d.name)) } catch {}
      for (const dir of eps) {
        const ep = dir.name.toUpperCase()
        const files = []
        try {
          for (const f of await readdir(join(outDir, dir.name))) {
            if (!/\.mp4$/i.test(f)) continue
            const info = await stat(join(outDir, dir.name, f)).catch(() => null)
            files.push('08_成片/' + dir.name + '/' + f)
          }
        } catch {}
        files.sort((a, b) => String(a).localeCompare(String(b), 'zh-Hans-CN', { numeric: true }))
        // 作业状态（时长/状态/url）
        const jobs = []
        const vf = join(project, '_jobs', `ep${ep.replace(/\D/g, '').padStart(2, '0')}_video.json`)
        if (existsSync(vf)) {
          try {
            const doc = JSON.parse(readFileSync(vf, 'utf8'))
            for (const j of doc.jobs || []) {
              if (!j || typeof j !== 'object') continue
              jobs.push({
                group: j.g || '', name: j.name || '', dur: Number(j.dur) || 0,
                state: j.state || '', url: j.url || '', tail: j.tail_node || '',
              })
            }
          } catch {}
        }
        episodes.push({ ep, files, scenes: [{ scene: '全部', jobs }] })
      }
      episodes.sort((a, b) => a.ep.localeCompare(b.ep, 'zh-Hans-CN', { numeric: true }))
      return json(response, 200, { project, episodes, at: Date.now() })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/blockings') {
    const project = resolve(String(query.project ?? '').trim())
    if (!query.project) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const file = join(project, '_jobs', 'p4s.json')
    if (!existsSync(file)) return json(response, 200, { project, items: [], note: '还没有 p4s 作业（站位图未编译）' })
    try {
      const doc = JSON.parse(readFileSync(file, 'utf8'))
      const items = []
      for (const job of doc.jobs || []) {
        if (!job || typeof job !== 'object') continue
        if (job.kind !== 'p4s') continue
        const out = job.out ? join(project, job.out) : ''
        items.push({
          jobId: job.job_id,
          ep: job.ep,
          code: job.code,
          name: job.name,
          groups: job.groups || [],
          state: job.state,
          verdict: job.visual_verdict || '',
          note: job.visual_note || job.note || '',
          file: out && existsSync(out) ? out : '',
          url: job.url || '',
        })
      }
      items.sort((a, b) => (Number(a.ep) - Number(b.ep)) || String(a.code).localeCompare(String(b.code)))
      return json(response, 200, { project, items })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/storyboards') {
    const project = resolve(String(query.project ?? '').trim())
    if (!query.project) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const dir = join(project, '06_分镜')
      const items = []
      let names = []
      try { names = await readdir(dir) } catch {}
      for (const name of names) {
        if (!/\.md$/i.test(name) || name.startsWith('_')) continue
        const full = join(dir, name)
        const info = await stat(full).catch(() => null)
        if (!info || !info.isFile()) continue
        let text = ''
        try { text = readFileSync(full, 'utf8') } catch {}
        const ep = name.replace(/\.md$/i, '')
        const board = boardInfo(project, ep, text)
        const sha = createHash('sha256').update(text).digest('hex')
        const shots = (text.match(/^▲/gm) || []).length
        items.push({
          ep,
          file: full,
          bytes: info.size,
          mtime: info.mtimeMs,
          shots: shots || board.shots,
          segments: board.groups,
          seconds: board.seconds,
          sealed: board.sealed,
          seal: board.seal,
          dialogue: board.dialogue,
          groupMismatch: Boolean(board.groupMismatch),
          groupJsonShots: board.groupJsonShots ?? null,
          groups: board.groups,
          flags: board.flags,
          nodes: board.nodes,
          userEditAt: board.userEditAt,
          groupList: board.groupList,
          // 稿子已改过、分组还是旧版：下次建节点前必须先覆盖
          dirty: board.dirty || Boolean(board.sourceSha && sha !== board.sourceSha),
        })
      }
      items.sort((a, b) => a.ep.localeCompare(b.ep, 'zh-Hans-CN', { numeric: true }))
      return json(response, 200, { project, items })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/storyboard') {
    const project = resolve(String(query.project ?? '').trim())
    const ep = String(query.ep ?? '').trim()
    if (!query.project || !ep) return json(response, 400, { error: 'project and ep required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const file = join(project, '06_分镜', `${ep}.md`)
    if (!existsSync(file)) return json(response, 404, { error: 'not found', file })
    try {
      const text = readFileSync(file, 'utf8')
      const sha = createHash('sha256').update(text).digest('hex')
      const board = boardInfo(project, ep, text)
      return json(response, 200, {
        ep, file, text, sha256: sha.slice(0, 16),
        groups: board.groups, shots: board.shots, seconds: board.seconds,
        flags: board.flags, nodes: board.nodes,
        sealed: board.sealed, seal: board.seal, dialogue: board.dialogue,
        groupMismatch: Boolean(board.groupMismatch), groupJsonShots: board.groupJsonShots ?? null,
        userEditAt: board.userEditAt,
        groupList: board.groupList,
        groupsDetail: boardGroupDetail(project, ep, text),
        dirty: board.dirty || Boolean(board.sourceSha && sha !== board.sourceSha),
      })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  /**
   * 保存导演稿＝用户改稿优先（2026-12-03 用户定）：
   * 写盘后，已封存的集立刻跑 storyboard.py rebaseline --ep N 重定基准
   * （重封存；已分过组的集自动重跑 ④a 分组）。重定基准失败也保留用户已保存的稿子。
   */
  if (request.method === 'POST' && path === '/storyboard') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    const ep = String(body.ep ?? '').trim()
    if (!body.project || !ep || typeof body.text !== 'string') return json(response, 400, { error: 'project, ep, text required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const file = join(project, '06_分镜', `${ep}.md`)
    const sha = createHash('sha256').update(body.text).digest('hex')
    try {
      if (existsSync(file)) {
        const bak = `${file}.bak-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}`
        writeFileSync(bak, readFileSync(file))
      }
      writeFileSync(file, body.text, 'utf8')
      let rebaseline = null
      const num = Number(String(ep).replace(/\D/g, ''))
      const sealPath = join(project, '_jobs', 'storyboard', `${ep}.seal.json`)
      if (Number.isFinite(num) && num > 0 && existsSync(sealPath)) {
        const r = await runManjuScript(python, 'storyboard.py', ['rebaseline', '--project', project, '--ep', String(num)], 240000)
        const log = ((r.out || '') + (r.err ? '\n[stderr]\n' + r.err : '')).trim().slice(-5000)
        const board = boardInfo(project, ep)
        rebaseline = {
          ok: r.code === 0 || r.code === 1,
          code: r.code,
          log,
          groups: board.groups,
          flags: board.flags,
          nodes: board.nodes,
        }
      }
      try {
        const logFile = join(project, '_jobs', '_manual_edits.json')
        let doc = { edits: [] }
        if (existsSync(logFile)) { try { doc = JSON.parse(readFileSync(logFile, 'utf8')) } catch { doc = { edits: [] } } }
        if (!Array.isArray(doc.edits)) doc.edits = []
        doc.edits.push({
          at: new Date().toISOString(), ep, file, kind: 'storyboard-edit', sha256: sha.slice(0, 16),
          rebaseline: rebaseline ? { ok: rebaseline.ok, code: rebaseline.code, groups: rebaseline.groups } : null,
        })
        writeFileSync(logFile, JSON.stringify(doc, null, 1), 'utf8')
      } catch {}
      return json(response, 200, {
        ok: true, ep, file, sha256: sha.slice(0, 16), bytes: Buffer.byteLength(body.text, 'utf8'),
        rebaseline,
      })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  /** 把用户改稿覆盖进已建好的视频节点（不新建节点、不花积分、已出片的组不动）。 */
  if (request.method === 'POST' && path === '/storyboard/nodes') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    const ep = String(body.ep ?? '').trim()
    if (!body.project || !ep) return json(response, 400, { error: 'project and ep required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const board = boardInfo(project, ep)
    if (!board.nodes) return json(response, 400, { error: '这一集还没有视频节点：等 ⑤ 建节点时会直接用你的版本，不用单独覆盖' })
    try {
      const job = startNodeSync(project, ep, python)
      return json(response, 200, { ok: true, id: job.id })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/storyboard/nodes-status') {
    const job = NODE_JOBS.get(String(query.id ?? ''))
    if (!job) return json(response, 404, { error: 'job not found' })
    return json(response, 200, {
      id: job.id, ep: job.ep, status: job.status, log: job.log, error: job.error,
      startedAt: job.startedAt, finishedAt: job.finishedAt,
    })
  }

  if (request.method === 'POST' && path === '/forget') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const key = String(project).replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
    const same = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase() === key
    const report = { project, removed: {} }
    const dropKeys = (file, label) => {
      try {
        const doc = JSON.parse(readFileSync(dataFile(file), 'utf8'))
        let n = 0
        for (const k of Object.keys(doc || {})) {
          if (same(k) || String(k).toLowerCase().startsWith(key + '|')) { delete doc[k]; n += 1 }
        }
        writeFileSync(dataFile(file), JSON.stringify(doc, null, 1), 'utf8')
        report.removed[label] = n
      } catch {
        report.removed[label] = 0
      }
    }
    dropKeys('watch-state.json', 'watch')
    dropKeys('user-stop.json', 'userStop')
    dropKeys('aligned-projects.json', 'aligned')
    dropKeys('issue-state.json', 'issueState')
    dropKeys('handled.json', 'handled')
    try {
      const file = dataFile('launch-tasks.json')
      const doc = JSON.parse(readFileSync(file, 'utf8'))
      const before = (doc.tasks || []).length
      doc.tasks = (doc.tasks || []).filter((task) => !same(task.project))
      writeFileSync(file, JSON.stringify(doc, null, 1), 'utf8')
      report.removed.tasks = before - doc.tasks.length
    } catch {
      report.removed.tasks = 0
    }
    writeForgotten([...readForgotten(), project])
    report.removed.forgotten = true
    judgeCache.clear()
    return json(response, 200, { ok: true, ...report })
  }

  if (request.method === 'GET' && path === '/watch') {
    return json(response, 200, { states: readWatchStates() })
  }

  if (request.method === 'POST' && path === '/issue-queue') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!project || !roots.some((root) => within(root, project))) {
      return json(response, 400, { error: 'project required / outside allowed roots' })
    }
    const issueId = String(body.issueId ?? 'other')
    const title = String(body.title ?? '')
    const detail = String(body.detail ?? '')
    const file = dataFile('dsh-task-queue.json')
    let list = []
    try { list = JSON.parse(readFileSync(file, 'utf8')) || [] } catch {}
    const key = project + '|' + issueId + '|' + title
    if (list.some((item) => (item.project + '|' + item.issueId + '|' + item.title) === key)) {
      return json(response, 200, { ok: true, queued: false, duplicate: true })
    }
    list.push({ project, issueId, title, detail, at: new Date().toISOString(), done: false })
    if (list.length > 200) list = list.slice(-200)
    writeFileSync(file, JSON.stringify(list, null, 1), 'utf8')
    return json(response, 200, { ok: true, queued: true })
  }

  if (request.method === 'POST' && path === '/issue-handled') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    const issueId = String(body.issueId ?? '').trim()
    if (!project || !issueId) return json(response, 400, { error: 'project and issueId required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    let handled = {}
    try {
      handled = JSON.parse(readFileSync(dataFile('handled.json'), 'utf8'))
    } catch {}
    // 与 python 的 normcase 对齐：小写 + 反斜杠
    const key = project.toLowerCase().replace(/\//g, '\\') + '|' + issueId
    handled[key] = Date.now() / 1000
    try {
      writeFileSync(dataFile('handled.json'), JSON.stringify(handled, null, 1), 'utf8')
    } catch (error) {
      return json(response, 500, { error: '写 handled 标记失败：' + String(error?.message ?? error) })
    }
    judgeCache.clear()
    return json(response, 200, { ok: true, key })
  }

  if (request.method === 'GET' && path === '/user-stop') {
    return json(response, 200, { marks: readUserStops() })
  }

  if (request.method === 'POST' && path === '/user-stop') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!String(body.project ?? '').trim()) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    const marks = readUserStops()
    if (body.stopped === false) {
      delete marks[project]
    } else {
      marks[project] = { stopped: true, at: new Date().toISOString(), note: String(body.note ?? '用户手动停止') }
    }
    if (!writeUserStops(marks)) return json(response, 500, { error: '写标记失败' })
    judgeCache.clear()
    const schedule = await syncMonitorSchedule(ctx, python, script)
    return json(response, 200, { ok: true, project, stopped: body.stopped !== false, marks, schedule })
  }

  if (request.method === 'GET' && path === '/text') {
    const target = String(query.path ?? '').trim()
    if (!target) return json(response, 400, { error: 'path required' })
    const resolved = resolve(target)
    if (!roots.some((root) => within(root, resolved))) return json(response, 403, { error: 'path outside allowed roots' })
    try {
      const info = await stat(resolved)
      if (!info.isFile()) return json(response, 400, { error: 'not a file' })
      if (info.size > 512 * 1024) return json(response, 413, { error: 'file too large' })
      const text = await readFile(resolved, 'utf8')
      response.writeHead(200, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' })
      response.end(text)
      return undefined
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if ((request.method === 'GET' || request.method === 'HEAD') && path === '/media') {
    const target = String(query.path ?? '').trim()
    if (!target) return json(response, 400, { error: 'path required' })
    try {
      return await serveMedia(roots, response, request, target, url.searchParams)
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/open') {
    const body = await readBody(request)
    const target = resolve(String(body.path ?? '').trim())
    if (!body.path) return json(response, 400, { error: 'path required' })
    if (!roots.some((root) => within(root, target))) return json(response, 403, { error: 'path outside allowed roots' })
    if (!existsSync(target)) return json(response, 404, { error: 'not found' })
    openInFileManager(target, Boolean(body.reveal))
    return json(response, 200, { ok: true, path: target })
  }

  if (request.method === 'POST' && path === '/task') {
    try {
      const body = await readBody(request)
      const record = {
        project: String(body.project || '').trim(),
        kind: String(body.kind || '').trim(),
        sessionId: String(body.sessionId || '').trim(),
        at: Date.now(),
      }
      if (!record.project || !record.sessionId) return json(response, 400, { error: 'project and sessionId required' })
      // 派活 = 要监工它：如果之前被“移出监工台”，这里自动恢复，否则永远扫不到
      let unforgiven = false
      try {
        const key = normPathKey(record.project)
        const rest = readForgotten().filter((item) => normPathKey(item) !== key)
        if (rest.length !== readForgotten().length) {
          writeForgotten(rest)
          unforgiven = true
        }
      } catch {}
      const file = dataFile('launch-tasks.json')
      let doc = { tasks: [] }
      try { doc = JSON.parse(readFileSync(file, 'utf8')) } catch {}
      if (!Array.isArray(doc.tasks)) doc.tasks = []
      doc.tasks.unshift(record)
      doc.tasks = doc.tasks.slice(0, 300)
      writeFileSync(file, JSON.stringify(doc, null, 1), 'utf8')
      judgeCache.clear()
      return json(response, 200, { ok: true, count: doc.tasks.length, unforgiven })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/tasks') {
    try {
      const file = dataFile('launch-tasks.json')
      let doc = { tasks: [] }
      try { doc = JSON.parse(readFileSync(file, 'utf8')) } catch {}
      const project = String(query.project || '').trim()
      const list = (doc.tasks || []).filter((x) => !project || samePath(x.project, project)).slice(0, 40)
      return json(response, 200, { tasks: list })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/runners') {
    try {
      const minutes = Math.max(1, Math.min(720, Number(query.minutes || 30)))
      const project = String(query.project || '').trim()
      const all = await listDshSessions(minutes)
      if (!project) return json(response, 200, { minutes, scoped: false, sessions: all })
      // 按项目隔离：只认「监工台派给这个项目」的会话，不拿全机活动凑数
      const file = dataFile('launch-tasks.json')
      let doc = { tasks: [] }
      try { doc = JSON.parse(readFileSync(file, 'utf8')) } catch {}
      const mine = (doc.tasks || []).filter((x) => samePath(x.project, project))
      const sessions = []
      for (const task of mine) {
        const live = await sessionActivity(String(task.sessionId))
        sessions.push({
          id: task.sessionId,
          kind: task.kind,
          launchedAt: task.at,
          minutesAgo: live.minutesAgo,
          active: live.active,
        })
      }
      return json(response, 200, { minutes, scoped: true, project, sessions })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/logo') {
    const file = join(PLUGIN_DIR, 'logo.png')
    if (!existsSync(file)) return json(response, 404, { error: 'logo missing' })
    try {
      const data = readFileSync(file)
      response.writeHead(200, { 'Content-Type': 'image/png', 'Cache-Control': 'public, max-age=600' })
      response.end(data)
      return
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  // ---- 修图：资产图列表 / 提示词读写 / 重出 ----
  if (request.method === 'GET' && path === '/assets') {
    const project = resolve(String(query.project ?? '').trim())
    if (!query.project) return json(response, 400, { error: 'project required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      return json(response, 200, await listAssets(project))
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/prompt') {
    const project = resolve(String(query.project ?? '').trim())
    if (!query.project || !query.sid) return json(response, 400, { error: 'project and sid required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      return json(response, 200, readStatePrompt(project, String(query.sid)))
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/prompt') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!body.project || !body.sid || typeof body.text !== 'string') return json(response, 400, { error: 'project, sid, text required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      return json(response, 200, writeStatePrompt(project, String(body.sid), body.text))
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'POST' && path === '/redo') {
    const body = await readBody(request)
    const project = resolve(String(body.project ?? '').trim())
    if (!body.project || !body.sid) return json(response, 400, { error: 'project and sid required' })
    if (!roots.some((root) => within(root, project))) return json(response, 403, { error: 'project outside allowed roots' })
    try {
      const job = startRedo(project, String(body.sid), String(body.imageFile ?? ''), String(body.prompt ?? ''), python, String(body.type ?? ''))
      return json(response, 200, { ok: true, id: job.id, node: job.node, out: job.out })
    } catch (error) {
      return json(response, 500, { error: String(error?.message ?? error) })
    }
  }

  if (request.method === 'GET' && path === '/redo-status') {
    const job = REDO_JOBS.get(String(query.id ?? ''))
    if (!job) return json(response, 404, { error: 'job not found' })
    return json(response, 200, { id: job.id, status: job.status, node: job.node, out: job.out, url: job.url, error: job.error, overridden: job.overridden || [], startedAt: job.startedAt, finishedAt: job.finishedAt })
  }

  return json(response, 404, { error: 'not found', path })
}


function samePath(a, b) {
  const norm = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
  return norm(a) === norm(b)
}

// 单个会话的活动时间（不限窗口）：返回 { minutesAgo, active }
async function sessionActivity(sessionId) {
  const root = join(HOME, '.dsh', 'sessions')
  const now = Date.now()
  let newest = 0
  let workspaces = []
  try {
    workspaces = await readdir(root, { withFileTypes: true })
  } catch {
    return { minutesAgo: null, active: false }
  }
  for (const ws of workspaces) {
    if (!ws.isDirectory()) continue
    const dir = join(root, ws.name, 'session-' + sessionId)
    if (!existsSync(dir)) continue
    try {
      const inner = await readdir(dir, { withFileTypes: true })
      for (const f of inner) {
        const fi = await stat(join(dir, f.name)).catch(() => null)
        if (fi && fi.mtimeMs > newest) newest = fi.mtimeMs
      }
      const di = await stat(dir).catch(() => null)
      if (di && di.mtimeMs > newest) newest = di.mtimeMs
    } catch {}
  }
  if (!newest) return { minutesAgo: null, active: false }
  const minutesAgo = Math.round((now - newest) / 60000)
  return { minutesAgo, active: minutesAgo <= 5 }
}

// ---------------- 本台（DSH）会话活动 ----------------
async function listDshSessions(minutes) {
  const root = join(HOME, '.dsh', 'sessions')
  const now = Date.now()
  const out = []
  let workspaces = []
  try {
    workspaces = await readdir(root, { withFileTypes: true })
  } catch {
    return []
  }
  for (const ws of workspaces) {
    if (!ws.isDirectory()) continue
    const wsPath = join(root, ws.name)
    let entries = []
    try {
      entries = await readdir(wsPath, { withFileTypes: true })
    } catch {
      continue
    }
    for (const item of entries) {
      if (!item.isDirectory() || !item.name.startsWith('session-')) continue
      const full = join(wsPath, item.name)
      let newest = 0
      try {
        const inner = await readdir(full, { withFileTypes: true })
        for (const f of inner) {
          const fi = await stat(join(full, f.name)).catch(() => null)
          if (fi && fi.mtimeMs > newest) newest = fi.mtimeMs
        }
      } catch {}
      if (!newest) {
        const info = await stat(full).catch(() => null)
        if (!info) continue
        newest = info.mtimeMs
      }
      const ageMs = now - newest
      if (ageMs > minutes * 60000) continue
      out.push({
        id: item.name.replace(/^session-/, ''),
        workspace: ws.name,
        mtime: newest,
        minutesAgo: Math.round(ageMs / 60000),
      })
    }
  }
  out.sort((a, b) => b.mtime - a.mtime)
  return out.slice(0, 12)
}

/**
 * 用户优先：用户在修图页重出了某张图 → 把作业文件里对应的那条作业标 done + user_override，
 * 流程侧（run_jobs / mcp_jobs / reconcile）看到 done 就不会再重出、不会覆盖用户的图。
 * 返回被标记的作业名列表。
 */
function markUserOverride(project, sid, out, nodeName) {
  const marked = []
  const wantOut = String(out || '').replace(/\\/g, '/').toLowerCase()
  for (const jobFile of ['p2.json', 'p2b.json', 'p3a.json', 'p3b.json', 'p3g.json']) {
    const full = join(project, '_jobs', jobFile)
    if (!existsSync(full)) continue
    let doc
    try { doc = JSON.parse(readFileSync(full, 'utf8')) } catch { continue }
    const jobs = doc.jobs
    if (!Array.isArray(jobs)) continue
    let changed = false
    for (const job of jobs) {
      const jobOut = String(job.out || '').replace(/\\/g, '/').toLowerCase()
      const sameOut = wantOut && jobOut && jobOut === wantOut
      const sameNode = nodeName && String(job.name || '') === String(nodeName)
      if (!sameOut && !sameNode) continue
      job.state = 'done'
      job.user_override = true
      job.user_override_at = new Date().toISOString()
      changed = true
      marked.push(job.name || sid)
    }
    if (changed) {
      try {
        const bak = full + '.bak-user-override-' + new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
        writeFileSync(bak, JSON.stringify(doc, null, 1), 'utf8')
      } catch {}
      try { writeFileSync(full, JSON.stringify(doc, null, 1), 'utf8') } catch {}
    }
  }
  return marked
}

// ---------------- 修图：看图 / 提示词 / 重出 ----------------

function projectMeta(project) {
  try {
    return JSON.parse(readFileSync(join(project, '_config.json'), 'utf8'))
  } catch {
    return {}
  }
}

function sidOf(name) {
  const m = /^([CSPOP]\d{2,4}-\d+)/i.exec(String(name || ''))
  return m ? m[1].toUpperCase() : ''
}

function stageDirOf(stage) {
  const hit = ASSET_STAGES.find((s) => s.dir === stage)
  return hit ? hit.dir : '04_精修'
}

async function walkImages(dir) {
  const out = []
  const stack = [dir]
  while (stack.length) {
    const cur = stack.pop()
    let entries = []
    try {
      entries = await readdir(cur, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      const full = join(cur, entry.name)
      if (entry.isDirectory()) stack.push(full)
      else if (/\.(png|jpg|jpeg|webp)$/i.test(entry.name)) out.push(full)
    }
  }
  return out
}

function classifyAsset(file) {
  const base = file.split(/[\\/]/).pop() || ''
  const dir = file.includes('04_精修') ? '04_精修' : file.includes('05_多状态') ? '05_多状态' : '03_设定图'
  if (dir === '03_设定图') return { type: 'poster', label: '设计画报', editable: true, sid: sidOf(base) }
  if (dir === '05_多状态') return { type: 'state', label: '多状态', editable: true, sid: sidOf(base) }
  if (base.includes('资产合图')) return { type: 'merge', label: '合图（自动拼合，不可改）', editable: false, sid: sidOf(base.replace('_资产合图', '')) }
  if (base.includes('面部')) return { type: 'face', label: '头部三视图 21:9', editable: true, sid: sidOf(base.replace('_面部', '')) }
  if (base.includes('三视图')) return { type: 'body', label: '全身三视图 4:3', editable: true, sid: sidOf(base.replace('_三视图', '')) }
  return { type: 'other', label: '其它', editable: true, sid: sidOf(base) }
}

function charNameMap(project) {
  const map = {}
  try {
    const doc = JSON.parse(readFileSync(join(project, '01_总表', 'assets.json'), 'utf8'))
    for (const asset of doc.assets || []) {
      const id = String(asset.id || '').toUpperCase()
      for (const state of asset.states || []) {
        const sid = String(state.sid || '').toUpperCase()
        if (!sid) continue
        const prefix = sid.split('-')[0]
        if (prefix === id) map[sid] = { charId: id, name: asset.name || id, stateName: state.name || '' }
      }
      // 首状态没在 states 里时也兜底
      if (!map[id + '-1']) map[id + '-1'] = { charId: id, name: asset.name || id, stateName: '首状态' }
    }
  } catch {}
  return map
}

async function listAssets(project) {
  const names = charNameMap(project)
  const byChar = new Map()
  const order = []
  for (const stage of ASSET_STAGES) {
    const dir = join(project, stage.dir)
    const files = await walkImages(dir)
    for (const file of files) {
      const base = file.split(/[\\/]/).pop() || ''
      if (/^_preview_|^preview_|^thumb_/i.test(base)) continue
      const cls = classifyAsset(file)
      const sid = cls.sid || ''
      if (!sid) continue
      const charId = sid.split('-')[0]
      if (!byChar.has(charId)) {
        const meta = names[sid] || names[charId + '-1'] || {}
        byChar.set(charId, { charId, name: meta.name || charId, states: new Map(), order: byChar.size })
        order.push(charId)
      }
      const ch = byChar.get(charId)
      if (!ch.states.has(sid)) ch.states.set(sid, { sid, stateName: (names[sid] || {}).stateName || '', items: [] })
      const info = await stat(file).catch(() => null)
      ch.states.get(sid).items.push({
        file,
        name: base,
        sid: cls.sid || sid,
        type: cls.type,
        label: cls.label,
        editable: cls.editable,
        stage: stage.dir,
        out: `${stage.dir}/${base}`,
        mtime: info ? info.mtimeMs : 0,
        size: info ? info.size : 0,
      })
    }
  }
  const typeOrder = { poster: 1, face: 2, body: 3, merge: 4, state: 5, other: 6 }
  const characters = order.map((charId) => {
    const ch = byChar.get(charId)
    const states = [...ch.states.values()]
      .map((st) => ({ ...st, items: st.items.sort((a, b) => (typeOrder[a.type] || 9) - (typeOrder[b.type] || 9)) }))
      .sort((a, b) => a.sid.localeCompare(b.sid))
    return { charId, name: ch.name, states }
  })
  const meta = projectMeta(project)
  return { project, canvas: meta.libtv_project || '', characters }
}

function promptPathFor(project, sid) {
  return join(project, '02_提示词', `${sid}.md`)
}

function readStatePrompt(project, sid) {
  const file = promptPathFor(project, sid)
  const exists = existsSync(file)
  const text = exists ? readFileSync(file, 'utf8') : ''
  // 顺带找对应作业里真正投给模型的 prompt（可能与 02 不同：资产段是脚本生成的 B/F 提示词）
  const jobs = []
  for (const stage of ASSET_STAGES) {
    for (const jobFile of stage.jobs) {
      const full = join(project, '_jobs', jobFile)
      if (!existsSync(full)) continue
      try {
        const doc = JSON.parse(readFileSync(full, 'utf8'))
        for (const job of doc.jobs || []) {
          if (sidOf(job.name || '') !== sid) continue
          jobs.push({ stage: stage.dir, file: full, name: job.name, state: job.state, prompt: String(job.prompt || ''), out: job.out || '', node_id: job.node_id || '' })
        }
      } catch {}
    }
  }
  return { sid, file, exists, text, sha256: exists ? createHash('sha256').update(text).digest('hex').slice(0, 16) : '', jobs }
}

function writeStatePrompt(project, sid, text) {
  const file = promptPathFor(project, sid)
  mkdirSync(dirname(file), { recursive: true })
  if (existsSync(file)) {
    const bak = `${file}.bak-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}`
    writeFileSync(bak, readFileSync(file))
  }
  writeFileSync(file, text, 'utf8')
  // 记录人工改动（重出/巡检据此区分“人工修图”与“违规改图”）
  try {
    const logFile = join(project, '_jobs', '_manual_edits.json')
    let doc = { edits: [] }
    if (existsSync(logFile)) {
      try { doc = JSON.parse(readFileSync(logFile, 'utf8')) } catch { doc = { edits: [] } }
    }
    if (!Array.isArray(doc.edits)) doc.edits = []
    doc.edits.push({ at: new Date().toISOString(), sid, file, sha256: createHash('sha256').update(text).digest('hex').slice(0, 16), kind: 'prompt-edit' })
    writeFileSync(logFile, JSON.stringify(doc, null, 1), 'utf8')
  } catch {}
  return { ok: true, file, sha256: createHash('sha256').update(text).digest('hex').slice(0, 16), bytes: Buffer.byteLength(text, 'utf8') }
}

function findJobForSid(project, sid, imageFile) {
  const base = String(imageFile || '').split(/[\\/]/).pop() || ''
  const wantStage = /04_精修/.test(String(imageFile)) ? '04_精修' : /05_多状态/.test(String(imageFile)) ? '05_多状态' : '03_设定图'
  for (const stage of ASSET_STAGES) {
    if (stage.dir !== wantStage) continue
    for (const jobFile of stage.jobs) {
      const full = join(project, '_jobs', jobFile)
      if (!existsSync(full)) continue
      try {
        const doc = JSON.parse(readFileSync(full, 'utf8'))
        for (const job of doc.jobs || []) {
          if (sidOf(job.name || '') !== sid) continue
          if (wantStage === '03_设定图' && base.replace(/\.(png|jpg)$/i, '') !== job.name) continue
          if (wantStage !== '03_设定图') {
            const outBase = String(job.out || '').split(/[\\/]/).pop() || ''
            if (outBase && outBase !== base) continue
          }
          return { file: full, job, doc }
        }
      } catch {}
    }
  }
  // 兜底：名字对不上时按 sid 随便取一条
  for (const stage of ASSET_STAGES) {
    for (const jobFile of stage.jobs) {
      const full = join(project, '_jobs', jobFile)
      if (!existsSync(full)) continue
      try {
        const doc = JSON.parse(readFileSync(full, 'utf8'))
        for (const job of doc.jobs || []) if (sidOf(job.name || '') === sid) return { file: full, job, doc }
      } catch {}
    }
  }
  return null
}

function spawnCapture(cmd, args, timeoutMs = 300000) {
  return new Promise((resolvePromise) => {
    let out = ''
    let err = ''
    let child
    try {
      child = spawn(cmd, args, { windowsHide: true })
    } catch (error) {
      return resolvePromise({ code: -1, out: '', err: String(error?.message ?? error) })
    }
    const timer = setTimeout(() => {
      try { child.kill() } catch {}
    }, timeoutMs)
    child.stdout?.on('data', (chunk) => { out += chunk.toString('utf8') })
    child.stderr?.on('data', (chunk) => { err += chunk.toString('utf8') })
    child.on('error', (error) => { clearTimeout(timer); resolvePromise({ code: -1, out, err: String(error?.message ?? error) }) })
    child.on('close', (code) => { clearTimeout(timer); resolvePromise({ code: code ?? -1, out, err }) })
  })
}

/** 跑 manju-v3 脚本（storyboard / group_storyboard / build_video_nodes），带 libtv 的 PATH。 */
function runManjuScript(python, scriptName, args, timeoutMs = 240000) {
  const script = join(MANJU_V3_SCRIPTS, scriptName)
  if (!existsSync(script)) return Promise.resolve({ code: -1, out: '', err: `脚本不存在：${script}` })
  const env = { ...process.env, PYTHONIOENCODING: 'utf-8' }
  const libtvDir = dirname(LIBTV_EXE)
  if (existsSync(libtvDir)) env.PATH = libtvDir + ';' + (process.env.PATH ?? process.env.Path ?? '')
  return new Promise((resolvePromise) => {
    let out = ''
    let err = ''
    let child
    try {
      child = spawn(python, ['-I', '-X', 'utf8', script, ...args], { windowsHide: true, env })
    } catch (error) {
      return resolvePromise({ code: -1, out: '', err: String(error?.message ?? error) })
    }
    const timer = setTimeout(() => { try { child.kill() } catch {} }, timeoutMs)
    child.stdout?.on('data', (chunk) => { out += chunk.toString('utf8') })
    child.stderr?.on('data', (chunk) => { err += chunk.toString('utf8') })
    child.on('error', (error) => { clearTimeout(timer); resolvePromise({ code: -1, out, err: String(error?.message ?? error) }) })
    child.on('close', (code) => { clearTimeout(timer); resolvePromise({ code: code ?? -1, out, err }) })
  })
}

/** 李元袖 G 组稿（real 16:9）的只读解析：组数 / 镜数 / 秒数 / 组目录。不依赖 ④a 的 groups.json。 */
const G_GROUP = /^###\s*G(\d+)\s*[｜|]\s*(.*?)\s*$/
const G_GROUP_TAIL = /[（(]\s*约?\s*([\d.]+)\s*秒\s*(?:[，,、]\s*(\d+)\s*镜)?\s*[）)]\s*$/
const G_SHOT = /^镜头\s*\d+\s*[（(]\s*([\d.]+)\s*[–—\-~～至到]\s*([\d.]+)\s*秒?\s*[）)]/
const G_SCENE = /^###\s*(\d+-\d+)\s+(.+?)\s*$/

function isGScript(text) {
  return /^###\s*G\d+\s*[｜|]/m.test(String(text || '')) && String(text || '').includes('【生成需求】')
}

export function parseGScript(text) {
  const lines = String(text || '').split('\n')
  const list = []
  let scene = ''
  let cur = null
  const flush = () => {
    if (!cur) return
    list.push({
      g: cur.g,
      title: cur.title,
      seconds: Math.round((cur.lastEnd || cur.declaredSeconds || 0) * 10) / 10,
      shots: cur.shots,
      scene: cur.scene,
      refNames: cur.refNames,
    })
    cur = null
  }
  for (const raw of lines) {
    const s = raw.trim()
    if (/^###\s*G\d+\s*[｜|]/.test(s)) {
      flush()
      const m = s.match(G_GROUP)
      if (!m) continue
      const tail = m[2].match(G_GROUP_TAIL)
      cur = {
        g: 'G' + Number(m[1]),
        title: tail ? m[2].slice(0, tail.index).trim() : m[2].trim(),
        scene,
        shots: 0,
        lastEnd: 0,
        declaredSeconds: tail ? Number(tail[1]) || 0 : 0,
        refNames: [],
      }
      continue
    }
    if (cur) {
      const sm = s.match(G_SHOT)
      if (sm) {
        cur.shots += 1
        cur.lastEnd = Math.max(cur.lastEnd, Number(sm[2]) || 0)
      }
      if (/^【参考】/.test(s)) {
        for (const r of s.matchAll(/［([^］]+)］/g)) {
          if (r[1] && !cur.refNames.includes(r[1])) cur.refNames.push(r[1])
        }
      }
    }
    const sc = s.match(G_SCENE)
    if (sc) scene = sc[2].trim()
  }
  flush()
  const groups = list.length
  const shots = list.reduce((n, g) => n + g.shots, 0)
  const seconds = Math.round(list.reduce((n, g) => n + (Number(g.seconds) || 0), 0) * 10) / 10
  return { groups, shots, seconds, groupList: list }
}

function dialogueInfo(project, ep) {
  try {
    const doc = JSON.parse(readFileSync(join(project, '_jobs', 'storyboard', `${ep}.dialogue.json`), 'utf8'))
    const issues = Array.isArray(doc.issues) ? doc.issues : []
    const open = issues.filter((x) => !x || !x.resolved)
    return {
      issues: open.length,
      missing: open.filter((x) => x && x.kind === 'missing').length,
      replace: open.filter((x) => x && x.kind === 'replace').length,
      scriptLines: Number(doc.script_lines) || 0,
      shots: Number(doc.shots) || 0,
    }
  } catch {
    return null
  }
}

/** 一集分镜的下游状态：分组数 / 镜数 / 秒数 / flags / 节点数 / 封存 / 台词审核。 */
export function boardInfo(project, ep, textOverride) {
  const d = join(project, '_jobs', 'storyboard')
  const num = String(ep).replace(/\D/g, '')
  const out = {
    groups: 0, shots: 0, seconds: 0, flags: 0, sourceSha: '', nodes: 0,
    userEditAt: '', groupList: [], sealed: false, dirty: false, seal: null, dialogue: null,
  }
  let text = textOverride
  if (text == null) {
    try { text = readFileSync(join(project, '06_分镜', `${ep}.md`), 'utf8') } catch { text = '' }
  }
  const mdSha = text ? createHash('sha256').update(text).digest('hex') : ''
  const gScript = isGScript(text) ? parseGScript(text) : null
  let gjList = null
  try {
    const gj = join(d, `${ep}.groups.json`)
    if (existsSync(gj)) {
      const doc = JSON.parse(readFileSync(gj, 'utf8'))
      gjList = Array.isArray(doc.groups) ? doc.groups : []
      out.flags = Array.isArray(doc.flags) ? doc.flags.length : 0
      out.sourceSha = String(doc.source_sha256 || '')
      out.sealed = true
    }
  } catch {}
  if (gScript) {
    // G 稿以导演稿为准；groups.json 只补 refs/光感，不拿它的镜数覆盖稿子
    out.groups = gScript.groups
    out.shots = gScript.shots
    out.seconds = gScript.seconds
    out.groupList = gScript.groupList
    if (gjList) {
      const gjShots = gjList.reduce((sum, g) => sum + (Array.isArray(g && g.shots) ? g.shots.length : 0), 0)
      out.groupJsonGroups = gjList.length
      out.groupJsonShots = gjShots
      // 分组文件与导演稿不一致：监工台必须报出来，不能静默按分组文件显示
      out.groupMismatch = gjList.length !== gScript.groups || gjShots !== gScript.shots
    }
  } else if (gjList) {
    out.groups = gjList.length
    out.shots = gjList.reduce((sum, g) => sum + (Array.isArray(g && g.shots) ? g.shots.length : 0), 0)
    out.seconds = Math.round(gjList.reduce((sum, g) => sum + (Number(g && g.seconds) || 0), 0) * 10) / 10
    // 轻量组目录（左侧树 + 顶部组条用）；细节（refs/光感）只在单集接口回
    out.groupList = gjList.map((g) => ({
      g: String(g && g.g || ''),
      title: String(g && g.title || ''),
      seconds: Number(g && g.seconds) || 0,
      shots: Array.isArray(g && g.shots) ? g.shots.length : 0,
    }))
  }
  try {
    const vf = join(project, '_jobs', `ep${num.padStart(2, '0')}_video.json`)
    if (existsSync(vf)) {
      const doc = JSON.parse(readFileSync(vf, 'utf8'))
      const jobs = Array.isArray(doc.jobs) ? doc.jobs : []
      out.nodes = jobs.filter((job) => job && job.node).length
    }
  } catch {}
  try {
    const seal = JSON.parse(readFileSync(join(d, `${ep}.seal.json`), 'utf8'))
    out.userEditAt = String((seal.user_edit || {}).at || '')
    out.seal = {
      at: String(seal.sealed_at || ''),
      shots: Number(seal.shots) || 0,
      seconds: Number(seal.seconds) || 0,
      groups: Number(seal.groups) || 0,
      route: String(seal.route || ''),
      userEditAt: out.userEditAt,
    }
    if (mdSha && seal.sha256) {
      out.sealed = mdSha === String(seal.sha256)
      out.dirty = !out.sealed
    }
  } catch {}
  if (out.sourceSha && mdSha && out.sourceSha !== mdSha) out.dirty = true
  out.dialogue = dialogueInfo(project, ep)
  return out
}

/** 单集接口用的组细节：refs / 光感 / 场次，供精修页顶部组卡展示。 */
export function boardGroupDetail(project, ep, textOverride) {
  try {
    const gj = join(project, '_jobs', 'storyboard', `${ep}.groups.json`)
    let text = textOverride
    if (text == null) {
      try { text = readFileSync(join(project, '06_分镜', `${ep}.md`), 'utf8') } catch { text = '' }
    }
    const gScript = isGScript(text) ? parseGScript(text) : null
    if (gScript) {
      // 稿子权威：组/镜/秒取导演稿；groups.json 只补 refs/光感/场次
      const detailByG = new Map()
      const gk = (x) => String(x || '').toUpperCase().replace(/^G0+/, 'G')
      try {
        if (existsSync(gj)) {
          const doc = JSON.parse(readFileSync(gj, 'utf8'))
          for (const g of Array.isArray(doc.groups) ? doc.groups : []) {
            detailByG.set(gk(g && g.g), {
              scene: String(g && g.scene || ''),
              light: String(g && g.light || ''),
              refs: Array.isArray(g && g.refs) ? g.refs : [],
              refNames: Array.isArray(g && g.ref_names) ? g.ref_names : [],
            })
          }
        }
      } catch {}
      return gScript.groupList.map((g) => {
        const d = detailByG.get(gk(g.g)) || {}
        return {
          g: g.g,
          title: g.title,
          seconds: g.seconds,
          shots: g.shots,
          scene: d.scene || g.scene || '',
          light: d.light || '',
          refs: d.refs || [],
          refNames: (d.refNames && d.refNames.length ? d.refNames : g.refNames) || [],
        }
      })
    }
    if (!existsSync(gj)) return []
    const doc = JSON.parse(readFileSync(gj, 'utf8'))
    return (Array.isArray(doc.groups) ? doc.groups : []).map((g) => ({
      g: String(g && g.g || ''),
      title: String(g && g.title || ''),
      seconds: Number(g && g.seconds) || 0,
      shots: Array.isArray(g && g.shots) ? g.shots.length : 0,
      scene: String(g && g.scene || ''),
      light: String(g && g.light || ''),
      refs: Array.isArray(g && g.refs) ? g.refs : [],
      refNames: Array.isArray(g && g.ref_names) ? g.ref_names : [],
    }))
  } catch {
    return []
  }
}

/** 把用户改稿覆盖到已建好的视频节点（build_video_nodes 的覆盖分支：不新建、不花积分）。 */
function startNodeSync(project, ep, python) {
  const id = 'nodes-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 6)
  const num = Number(String(ep).replace(/\D/g, ''))
  const record = { id, project, ep, status: 'running', log: '', error: '', startedAt: Date.now(), finishedAt: 0 }
  NODE_JOBS.set(id, record)
  ;(async () => {
    try {
      const r = await runManjuScript(python, 'build_video_nodes.py',
        ['--project', project, '--ep', String(num)], 900000)
      record.log = ((r.out || '') + (r.err ? '\n[stderr]\n' + r.err : '')).trim().slice(-6000)
      if (r.code !== 0) throw new Error(((r.err || r.out || `exit ${r.code}`).trim().slice(-500)))
      record.status = 'done'
      record.finishedAt = Date.now()
    } catch (error) {
      record.status = 'failed'
      record.error = String(error?.message ?? error)
      record.finishedAt = Date.now()
    }
  })()
  if (NODE_JOBS.size > 40) {
    const first = NODE_JOBS.keys().next().value
    NODE_JOBS.delete(first)
  }
  return record
}

function startRedo(project, sid, imageFile, prompt, python, typeHint) {
  const hit = findJobForSid(project, sid, imageFile)
  if (!hit) throw new Error('找不到该状态对应的作业（无法定位画布节点）')
  const { job } = hit
  const base = String(imageFile || '').split(/[\\/]/).pop() || ''
  const type = typeHint || (base.includes('资产合图') ? 'merge' : base.includes('面部') ? 'face' : base.includes('三视图') ? 'body' : 'poster')
  if (type === 'merge') throw new Error('合图由「头部三视图 + 全身三视图」自动拼合，不能单独重出；改面部或全身三视图后会自动重拼')
  const node = String(job.name || sid)
  const canvas = projectMeta(project).libtv_project || project
  const promptFile = promptPathFor(project, sid)
  const promptText = prompt && prompt.trim() ? prompt : existsSync(promptFile) ? readFileSync(promptFile, 'utf8') : String(job.prompt || '')
  if (!promptText.trim()) throw new Error('提示词为空')
  const out = String(job.out || `04_精修/${sid}_三视图.png`)
  const id = `${sid}-${Date.now().toString(36)}`
  const record = { id, status: 'running', node, out, url: '', error: '', startedAt: Date.now(), finishedAt: 0 }
  REDO_JOBS.set(id, record)
  ;(async () => {
    try {
      const res = await spawnCapture(LIBTV_EXE, ['node', node, '-p', String(canvas), '--prompt', promptText, '-r'], 300000)
      if (res.code !== 0) throw new Error((res.err || res.out || 'libtv 失败').slice(-400))
      // 轮询节点到出图
      const deadline = Date.now() + 8 * 60 * 1000
      let url = ''
      while (Date.now() < deadline) {
        const probe = await spawnCapture(LIBTV_EXE, ['node', node, '-p', String(canvas)], 120000)
        try {
          const data = JSON.parse(probe.out)
          const urls = data?.data?.url || []
          const list = Array.isArray(urls) ? urls : urls ? [urls] : []
          if (list.length) { url = list[0]; break }
          const ti = data?.data?.taskInfo || {}
          if (ti.status === 3 || ti.errorMsg) throw new Error(String(ti.errorMsg || '生成失败'))
        } catch (error) {
          if (String(error?.message || '').includes('生成失败')) throw error
        }
        await new Promise((r) => setTimeout(r, 8000))
      }
      if (!url) throw new Error('等待出图超时（8 分钟）')
      // 下载到项目
      const outPath = join(project, out.replace(/\\/g, '/'))
      mkdirSync(dirname(outPath), { recursive: true })
      const fetchArgs = [join(dirname(process.execPath), '__none__')]
      const mcpScript = join(HOME, '.workbuddy', 'skills', 'manju-v3', 'scripts', 'mcp_jobs.py')
      const dl = await spawnCapture(python, ['-I', '-X', 'utf8', mcpScript, 'fetch', '--project', project, '--out', out, '--url', url], 300000)
      if (dl.code !== 0) throw new Error((dl.err || dl.out || '下载失败').slice(-300))
      record.status = 'done'
      record.url = url
      record.finishedAt = Date.now()
      // 面部/全身改过 → 自动重拼合图（免费本地拼，不花积分）
      let stitched = ''
      if (type === 'face' || type === 'body') {
        try {
          const st = await spawnCapture(python, ['-I', '-X', 'utf8', STITCH_SCRIPT, '--project', project, '--sid', sid], 300000)
          if (st.code === 0) stitched = 'stitched'
          else record.error = '合图重拼失败：' + (st.err || st.out || '').slice(-200)
        } catch (error) {
          record.error = '合图重拼异常：' + String(error?.message ?? error).slice(-200)
        }
      }
      record.stitched = stitched
      // 用户优先：把对应作业标成 done+user_override，流程不再覆盖这张图
      try {
        record.overridden = markUserOverride(project, sid, out, node)
      } catch {}

      // 记账
      try {
        const logFile = join(project, '_jobs', '_manual_edits.json')
        let doc = { edits: [] }
        if (existsSync(logFile)) { try { doc = JSON.parse(readFileSync(logFile, 'utf8')) } catch { doc = { edits: [] } } }
        if (!Array.isArray(doc.edits)) doc.edits = []
        doc.edits.push({ at: new Date().toISOString(), sid, node, out, url, kind: 'redo', prompt_sha: createHash('sha256').update(promptText).digest('hex').slice(0, 16) })
        writeFileSync(logFile, JSON.stringify(doc, null, 1), 'utf8')
      } catch {}
    } catch (error) {
      record.status = 'failed'
      record.error = String(error?.message ?? error).slice(-400)
      record.finishedAt = Date.now()
    }
  })()
  return record
}

export function apply(ctx, config = {}) {
  const logger = ctx?.logger
  const roots = rootsFrom(config)
  const extraRoots = extraRootsFrom(config)
  const script = config?.jianshiScript ? resolve(String(config.jianshiScript)) : DEFAULT_JIANSHI
  if (config?.dataDir) DATA_DIR = resolve(String(config.dataDir))
  try { mkdirSync(DATA_DIR, { recursive: true }) } catch {}
  const auditLog = config?.auditLog ? resolve(String(config.auditLog)) : join(DATA_DIR, '巡检记录.md')
  const python = usablePython(config?.python)
  // 手机端看图走缩略图：源图 3~8MB，手机一次展开几十张，不压缩就是几百 MB。
  const thumbs = createThumbService({
    python,
    script: join(PLUGIN_DIR, 'scripts', 'thumb_worker.py'),
    cacheDir: join(DATA_DIR, 'thumbs'),
    logger,
  })
  THUMBS = thumbs
  MEDIA_LOGGER = logger
  ctx.effect(() => () => {
    thumbs.close()
    if (THUMBS === thumbs) THUMBS = null
  }, 'manju-jianshi: thumb service')

  const wb = {
    node: config?.wbNode ? resolve(String(config.wbNode)) : WB_NODE,
    cli: config?.wbCli ? resolve(String(config.wbCli)) : WB_CLI,
  }
  JIANSHI_ENV = {
    MANJU_JIANSHI_DATA: DATA_DIR,
    MANJU_PROJECT_ROOT: roots[0] || '',
    MANJU_EXTRA_ROOTS: extraRoots.join(';'),
    ...(config?.wbSkill ? { MANJU_WB_SKILL: resolve(String(config.wbSkill)) } : {}),
    ...(config?.dshSkill ? { MANJU_DSH_SKILL: resolve(String(config.dshSkill)) } : {}),
    ...(config?.wbDb ? { MANJU_WB_DB: resolve(String(config.wbDb)) } : {}),
    ...(config?.wbLog ? { MANJU_WB_LOG: resolve(String(config.wbLog)) } : {}),
  }

  const nudgeProject = async (project, sessionId, promptOverride) => {
    if (!wb?.cli || !wb?.node) return { error: '未找到 WorkBuddy CLI / node' }
    const judge = await runJianshi(null, python, script, ['--project', project, '--json'], 120000)
    const rep = (judge.projects || [])[0] || null
    if (rep && rep.user_stop && rep.user_stop.stopped) return { error: '用户已手动停止该项目，先解除手动停止再下发' }
    const session = pickSession(judge, sessionId, project)
    if (!session) return { error: '没有可用的 wb 会话' }
    if (typeof session.minutes_ago === 'number' && session.minutes_ago <= 2) {
      return { error: '目标会话正在运行，等它空闲再下发' }
    }
    const id = 'nudge-' + (++nudgeSeq) + '-' + Date.now()
    const job = {
      id,
      project,
      sessionId: session.id,
      sessionTitle: session.title || '',
      cwd: session.cwd || '',
      prompt: promptOverride ? String(promptOverride) : buildNudgePrompt(rep, project),
    }
    nudgeJobs.set(id, job)
    try { recordSent(project, 'nudge', await projectMtimeOf(project), 'manual:' + id) } catch {}
    if (nudgeJobs.size > 20) {
      const first = nudgeJobs.keys().next().value
      nudgeJobs.delete(first)
    }
    const mode = String((config && config.nudgeMode) || process.env.DSH_NUDGE_MODE || 'automation').toLowerCase()
    if (mode === 'cli') {
      runNudge(job, wb)
      return { ok: true, id, mode: 'cli', session: session.id, sessionTitle: session.title || '' }
    }
    runAutomation(job)
    return { ok: true, id, mode: 'automation', session: session.id, sessionTitle: session.title || '' }
  }

  const runPatrol = async () => {    const schedule = ctx && typeof ctx.get === 'function' ? ctx.get('schedule') : null
    if (!schedule || typeof schedule.run !== 'function') return { error: 'schedule 服务不可用' }
    const catalog = await schedule.catalog()
    const task = (catalog || []).find((item) => String(item.title || '').includes('wb 漫剧监工巡检'))
    if (!task) return { error: '没找到巡检任务' }
    if (task.status === 'paused') {
      await schedule.edit({ id: task.id, action: 'update', patch: { active: true } })
    }
    const result = await schedule.run({ id: task.id })
    return { ok: true, id: task.id, status: result?.status || result?.code || 'delivered' }
  }

  // 监工自动下发改稿指令的队列：内容门禁失败自动入队；会话/项目在动就等，已修就丢弃
  const pendingNudgeFile = dataFile('pending-nudge.json')
  // 动作熔断账本（项目 × 动作类型）：动作无效果连续 2 次 → 降级 30 分钟，只报不动；自动恢复
  const ACTION_LEDGER = dataFile('action-ledger.json')
  const DEGRADE_MS = 30 * 60 * 1000
  const EFFECT_CHECK_MS = 15 * 60 * 1000
  const readLedger = () => {
    try { return JSON.parse(readFileSync(ACTION_LEDGER, 'utf8')) || {} } catch { return {} }
  }
  const writeLedger = (ledger) => {
    try { writeFileSync(ACTION_LEDGER, JSON.stringify(ledger, null, 1), 'utf8') } catch {}
  }
  const ledgerKey = (project, action) => project + '|' + action
  const isDegraded = (project, action) => {
    const item = readLedger()[ledgerKey(project, action)]
    return Boolean(item && item.degradedUntil && item.degradedUntil > Date.now())
  }
  const ACTION_LOG = dataFile('action-log.jsonl')
  const logAction = (project, action, result, note) => {
    try {
      appendFileSync(ACTION_LOG, JSON.stringify({ at: new Date().toISOString(), project, action, result, note: String(note || '').slice(0, 300) }) + '\n', 'utf8')
    } catch {}
  }
  const recordSent = (project, action, projectMtime, actionKey) => {
    const ledger = readLedger()
    const key = ledgerKey(project, action)
    ledger[key] = { sentAt: Date.now(), beforeMtime: projectMtime || 0, failures: 0, degradedUntil: 0, lastKey: actionKey || '', lastSentAt: Date.now(), action }
    writeLedger(ledger)
    logAction(project, action, 'sent', actionKey || '')
  }
  const isRecentlySent = (project, action, actionKey) => {
    if (!actionKey) return false
    const item = readLedger()[ledgerKey(project, action)]
    return Boolean(item && item.lastKey === actionKey && item.lastSentAt && Date.now() - item.lastSentAt < 30 * 60 * 1000)
  }
  const evaluateEffects = (projectMtimes) => {
    const ledger = readLedger()
    let changed = false
    for (const [key, item] of Object.entries(ledger)) {
      if (!item || !item.sentAt || !item.beforeMtime) continue
      if (Date.now() - item.sentAt < EFFECT_CHECK_MS) continue
      const project = key.split('|')[0]
      const nowMtime = projectMtimes[project] || 0
      if (nowMtime > (item.beforeMtime || 0)) {
        delete ledger[key]
        changed = true
        continue
      }
      item.failures = (item.failures || 0) + 1
      item.lastCheckedAt = Date.now()
      if (item.failures >= 2) item.degradedUntil = Date.now() + DEGRADE_MS
      item.sentAt = Date.now()
      changed = true
    }
    if (changed) writeLedger(ledger)
    return ledger
  }
  const projectMtimeOf = async (project) => {
    try {
      const stat = await stat(project)
      return stat.mtimeMs
    } catch { return 0 }
  }

  const REVIEW_SCRIPT = join(homedir(), '.workbuddy', 'skills', 'manju-v3', 'scripts', 'review.py')
  const pendingFingerprint = (text) => createHash('sha1').update(String(text)).digest('hex').slice(0, 16)
  const readPending = () => {
    try {
      const list = JSON.parse(readFileSync(pendingNudgeFile, 'utf8'))
      return Array.isArray(list) ? list : []
    } catch { return [] }
  }
  const writePending = (list) => {
    try { writeFileSync(pendingNudgeFile, JSON.stringify(list, null, 1), 'utf8') } catch {}
  }
  const writePendingMerged = (items) => {
    const list = readPending()
    for (const item of items) {
      const idx = list.findIndex((x) => x.project === item.project && x.kind === item.kind)
      if (idx >= 0) list[idx] = { ...list[idx], ...item }
      else list.push(item)
    }
    const seen = new Map()
    for (const item of list) seen.set(item.project + '|' + item.kind, item)
    writePending([...seen.values()])
  }
  const runReviewCheck = async (project) => {
    if (!existsSync(REVIEW_SCRIPT)) return { failed: [], raw: '' }
    const out = await new Promise((resolveOut) => {
      try {
        const child = spawn(python, ['-I', REVIEW_SCRIPT, 'check', '--project', project, '--states', 'first'], {
          stdio: ['ignore', 'pipe', 'pipe'],
          windowsHide: true,
        })
        let buf = ''
        child.stdout?.on('data', (chunk) => { buf += chunk })
        child.stderr?.on('data', (chunk) => { buf += chunk })
        child.on('exit', () => resolveOut(buf))
        child.on('error', () => resolveOut(''))
        setTimeout(() => resolveOut(buf), 90000)
      } catch { resolveOut('') }
    })
    const failed = []
    for (const line of out.split('\n')) {
      const m = line.match(/✗\s+([A-Za-z0-9_-]+)（(.+?)）\s*(.*)$/)
      if (m) failed.push({ sid: m[1], name: m[2], reason: (m[3] || '').trim() })
    }
    return { failed, raw: out }
  }
  const buildContentGatePrompt = (project, failed) => {
    const lines = ['【监工纠偏指令 · manju-v3 内容门禁】', '项目：' + project, 'review.py check 发现 ' + failed.length + ' 条不合格：']
    for (const item of failed.slice(0, 24)) {
      lines.push('- ' + item.sid + '（' + item.name + '）：' + (item.reason || '核对不通过'))
    }
    lines.push('要求：逐条修提示词或补核对结论（结论重绑 sha1），不生成任何图、不花积分；')
    lines.push('修完重跑 review.py check --states first 到通过；每条改动追加到 _jobs/决策记录.md；不要问用户、不要等确认。')
    return lines.join('\n')
  }
  const processPendingNudges = async () => {
    const list = readPending()
    if (!list.length) return
    const mtimes = {}
    for (const item of list) {
      if (!(item.project in mtimes)) mtimes[item.project] = await projectMtimeOf(item.project)
    }
    evaluateEffects(mtimes)
    // 验收：15 分钟无改动且失败计数=1 的 nudge → 自动重发一次（同一 prompt、优先换空闲会话）
    try {
      const ledger = readLedger()
      for (const [key, item] of Object.entries(ledger)) {
        if (!item || item.action !== 'nudge') continue
        if ((item.failures || 0) !== 1) continue
        if (item.degradedUntil && item.degradedUntil > Date.now()) continue
        const projectKey = key.split('|')[0]
        if (!projectKey) continue
        const job = [...nudgeJobs.values()].reverse().find((j) => j && j.project === projectKey && j.prompt)
        if (!job) continue
        const again = await nudgeProject(projectKey, undefined, job.prompt)
        if (again && !again.error) {
          recordSent(projectKey, 'nudge', await projectMtimeOf(projectKey), 'retry:' + job.id)
          logAction(projectKey, 'nudge', 'retry-sent', 'after-15min-no-change')
        }
      }
    } catch {}
    const keep = []
    for (const item of list) {
      try {
        const judge = await runJianshi(null, python, script, ['--project', item.project, '--json'], 120000)
        const rep = (judge.projects || [])[0] || {}
        const sessions = (judge.sessions && judge.sessions.sessions) || []
        const sessionBusy = sessions.some((s) => typeof s.minutes_ago === 'number' && s.minutes_ago <= 2)
        const projectBusy = typeof rep.minutes_since_change === 'number' && rep.minutes_since_change <= 10
        if (sessionBusy || projectBusy) { keep.push(item); continue }
        const actionKey = item.kind + ':' + (item.fingerprint || pendingFingerprint(String(item.prompt || '')))
        if (isDegraded(item.project, 'nudge')) { keep.push(item); logAction(item.project, 'nudge', 'degraded-skip', actionKey); continue }
        if (isRecentlySent(item.project, 'nudge', actionKey)) { logAction(item.project, 'nudge', 'duplicate-skip', actionKey); continue }
        if (item.kind === 'content-gate-fix') {
          const check = await runReviewCheck(item.project)
          if (!check.failed.length) continue
          const nextFingerprint = pendingFingerprint(check.failed.map((x) => x.sid + ':' + (x.reason || '')).join('|'))
          const prompt = buildContentGatePrompt(item.project, check.failed)
          const res = await nudgeProject(item.project, item.sessionId, prompt)
          if (res && res.ok) recordSent(item.project, 'nudge', mtimes[item.project] || 0, actionKey)
          else keep.push({ ...item, fingerprint: nextFingerprint, prompt })
        } else {
          const res = await nudgeProject(item.project, item.sessionId, item.prompt)
          if (res && res.ok) recordSent(item.project, 'nudge', mtimes[item.project] || 0, actionKey)
          else keep.push(item)
        }
      } catch { keep.push(item) }
    }
    writePending(keep)
  }
  const autoEnqueueContentGate = async () => {
    let data
    try {
      data = await runJianshi(null, python, script, ['--json'], 120000)
    } catch { return }
    for (const rep of data.projects || []) {
      const project = rep.path
      if (!project || rep.watch === false) continue
      if (rep.user_stop && rep.user_stop.stopped) continue
      const check = await runReviewCheck(project)
      if (!check.failed.length) continue
      const fingerprint = pendingFingerprint(check.failed.map((x) => x.sid + ':' + (x.reason || '')).join('|'))
      writePendingMerged([{
        project,
        kind: 'content-gate-fix',
        fingerprint,
        created_at: new Date().toISOString(),
        prompt: buildContentGatePrompt(project, check.failed),
      }])
    }
  }
  const pendingTimer = setInterval(() => { processPendingNudges().catch(() => {}) }, 60 * 1000)
  if (typeof pendingTimer.unref === 'function') pendingTimer.unref()
  const autoGateTimer = setInterval(() => { autoEnqueueContentGate().catch(() => {}) }, 10 * 60 * 1000)
  if (typeof autoGateTimer.unref === 'function') autoGateTimer.unref()
  ctx.effect(() => () => {
    clearInterval(pendingTimer)
    clearInterval(autoGateTimer)
  }, 'manju-jianshi: pending nudge')

  const statusOfProject = async (project) => {
    const scriptPath = MANJU_STATUS_CANDIDATES.find((item) => existsSync(item))
    if (!scriptPath) return { error: '找不到 manju_status.py（可设置环境变量 MANJU_STATUS_SCRIPT）' }
    await new Promise((finish) => {
      try {
        const child = spawn(python, ['-I', scriptPath, '--project', project, '--no-html'], { stdio: 'ignore', windowsHide: true })
        child.on('exit', () => finish())
        child.on('error', () => finish())
        setTimeout(finish, 90000)
      } catch { finish() }
    })
    try {
      return JSON.parse((await readFile(join(project, '_监控', 'status.json'), 'utf8')).replace(/^\uFEFF/, ''))
    } catch (error) {
      return { error: 'status.json 读取失败：' + String(error?.message ?? error) }
    }
  }

  const mobile = startMobileServer({
    logger,
    roots,
    extraRoots,
    port: config?.mobilePort,
    statePath: join(DATA_DIR, 'mobile-auth.json'),
    readText: (file) => {
      try { return readFileSync(file, 'utf8').replace(/^\uFEFF/, '') } catch { return '{}' }
    },
    watchOf: (project) => readWatchStates()[project]?.enabled !== false,
    stopOf: (project) => Boolean(readUserStops()[project]?.stopped),
    judgeProject: (project) => runJianshi(null, python, script, ['--project', project, '--json'], 120000),
    serveMedia: (response, request, target, params) => serveMedia(roots, response, request, target, params),
    setWatch: (project, enabled) => {
      const states = readWatchStates()
      states[project] = { enabled: Boolean(enabled), at: new Date().toISOString(), note: 'mobile' }
      writeUserStopsFile(dataFile('watch-state.json'), states)
    },
    setUserStop: (project, stopped) => {
      const marks = readUserStops()
      if (stopped === false) delete marks[project]
      else marks[project] = { stopped: true, at: new Date().toISOString(), note: '用户手动停止' }
      writeUserStops(marks)
    },
    syncSchedule: () => { syncMonitorSchedule(ctx, python, script).catch(() => {}) },
    nudgeProject: (project, sessionId) => nudgeProject(project, sessionId),
    runPatrol: () => runPatrol(),
    decisionsOf: async (project) => ({
      project,
      decisions: await readLastLines(join(project, '_jobs', '决策记录.md'), 24),
      audit_log: await readLastLines(auditLog, 12),
    }),
    decide: async (project, line, choice) => {
      const file = join(project, '_jobs', '决策记录.md')
      const stamp = new Date().toLocaleString('zh-CN', { hour12: false }).replace(/\//g, '-')
      const text = stamp + '｜用户已' + (choice === 'skip' ? '跳过' : '同意') + '：' + String(line || '').replace(/\n/g, ' ') + '\n'
      try { await appendFile(file, text, 'utf8') } catch {
        mkdirSync(dirname(file), { recursive: true })
        await appendFile(file, text, 'utf8')
      }
      return { ok: true }
    },
    forceIssue: async (project, issueId) => {
      let marks = {}
      try { marks = JSON.parse(readFileSync(dataFile('forced.json'), 'utf8')) } catch {}
      marks[project + '|' + issueId] = Date.now()
      writeFileSync(dataFile('forced.json'), JSON.stringify(marks, null, 1), 'utf8')
      return { ok: true }
    },
    markIssueHandled: async (project, issueId) => {
      let handled = {}
      try { handled = JSON.parse(readFileSync(dataFile('handled.json'), 'utf8')) } catch {}
      const key = project.toLowerCase().replace(/\//g, '\\') + '|' + issueId
      handled[key] = Date.now() / 1000
      writeFileSync(dataFile('handled.json'), JSON.stringify(handled, null, 1), 'utf8')
      return { key }
    },
    statusOf: statusOfProject,
    resync: () => runJianshi(null, python, script, ['--resync'], 120000),
  })
  ctx.effect(() => () => mobile.close(), 'manju-jianshi: mobile')

  // 每 5 分钟自愈一次：有监工项目 → 开巡检；全部暂停/停止 → 关巡检
  const syncTimer = setInterval(() => {
    syncMonitorSchedule(ctx, python, script).catch(() => {})
  }, 5 * 60 * 1000)
  if (typeof syncTimer.unref === 'function') syncTimer.unref()
  ctx.effect(() => () => clearInterval(syncTimer), 'manju-jianshi: schedule auto-sync')

  ctx.inject(['webServer'], (web) => {
    const handler = (request, response) => {
      Promise.resolve(handle({ roots, extraRoots, python, script, auditLog, wb, ctx, mobile, statusOf: statusOfProject }, request, response)).catch((error) => {
        logger?.warn?.(`[manju-jianshi] ${error?.stack ?? error}`)
        if (!response.headersSent) response.statusCode = 500
        response.end(JSON.stringify({ error: String(error?.message ?? error) }))
      })
    }
    return ctx.effect(() => web.webServer.register({ kind: 'prefix', path: PREFIX, handler }), 'manju-jianshi: routes')
  })
}

/* ------------------------------------------------------------------ 自检出口
 * scripts/thumb-selftest.mjs 用：不经过 Cordis 也能把 /media 这条路由单独挂起来，
 * 改完缩略图逻辑先本地跑通，再让宿主重启生效。
 */
export { serveMedia }

export function attachThumbService(service, logger) {
  THUMBS = service || null
  MEDIA_LOGGER = logger || null
}
