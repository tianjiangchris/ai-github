// 精修分镜脚本 保存链路自检（不重启 DSH 也能跑）。
//
// 用桩 ctx 直接起 index.js 的 apply()，把真实 HTTP 处理函数取出来，对**项目副本**跑：
//   GET /storyboards → GET /storyboard → POST /storyboard（保存并重定基准）→ GET /storyboard
//   → POST /storyboard/nodes（无节点时应 400）→ 越权项目应 403
//
// 用法：
//   node scripts/storyboard-edit-selftest.mjs <项目副本路径> [python.exe]
// 安全：只允许跑在路径含 _work / test / tmp 的副本目录上，防止误写真实项目。
import { EventEmitter } from 'node:events'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { apply } from '../index.js'

const raw = process.argv[2] || ''
const PY = process.argv[3] || process.env.DSH_MANJU_PYTHON || ''
if (!raw) {
  console.error('用法：node scripts/storyboard-edit-selftest.mjs <项目副本路径> [python.exe]')
  process.exit(2)
}
const lower = raw.toLowerCase()
if (!/[_\\/](_work|test|tmp)[_\\/]/.test(lower + '\\') && !lower.includes('_work') && !lower.includes('test')) {
  console.error('拒绝执行：只允许对项目副本（路径含 _work / test / tmp）跑，避免写真实项目。')
  process.exit(2)
}

let handler = null
const disposers = []
const ctx = {
  logger: { warn: (m) => console.log('[warn]', m), info: () => {} },
  effect: (fn) => { const d = fn(); if (typeof d === 'function') disposers.push(d); return d },
  get: () => null,
  inject: (deps, cb) => cb({ webServer: { register: (route) => { handler = route.handler; return () => {} } } }),
}

apply(ctx, {
  projectRoots: [raw],
  mobilePort: 18950,
  ...(PY ? { python: PY } : {}),
  dataDir: mkdtempSync(join(tmpdir(), 'jianshi-selftest-')),
})

function call(method, path, body) {
  return new Promise((resolve) => {
    const req = new EventEmitter()
    req.method = method
    req.url = '/api/manju-jianshi' + path
    req.headers = {}
    const res = {
      statusCode: 200,
      headers: {},
      setHeader(k, v) { this.headers[k] = v },
      writeHead() {},
      end(chunk) {
        let data = chunk || ''
        try { data = JSON.parse(String(chunk)) } catch {}
        resolve({ status: this.statusCode, body: data })
      },
    }
    if (body !== undefined) {
      const text = JSON.stringify(body)
      setTimeout(() => { req.emit('data', Buffer.from(text)); req.emit('end') }, 5)
    } else {
      setTimeout(() => req.emit('end'), 5)
    }
    handler(req, res)
  })
}

const q = (s) => encodeURIComponent(s)
let failed = 0
const check = (name, ok, extra) => {
  console.log(`${ok ? '✓' : '✗'} ${name}${extra ? '  ' + JSON.stringify(extra) : ''}`)
  if (!ok) failed += 1
}

const list = await call('GET', `/storyboards?project=${q(raw)}`)
const item = (list.body.items || []).find((x) => x.ep === 'EP01')
check('GET /storyboards 200 且有 EP01', list.status === 200 && Boolean(item), { status: list.status, ep: item?.ep })
check('列表带 分组数 / 节点数 / dirty / 镜数', Boolean(item) && item.groups > 0 && item.shots > 0 && typeof item.dirty === 'boolean', item)
check('列表带组目录 groupList（左树用）', Boolean(item) && Array.isArray(item.groupList) && item.groupList.length === item.groups && item.groupList[0].g, item && item.groupList && item.groupList.slice(0, 2))

const one = await call('GET', `/storyboard?project=${q(raw)}&ep=EP01`)
check('GET /storyboard 200 且带 groups/nodes', one.status === 200 && one.body.groups > 0, { sha: one.body.sha256, groups: one.body.groups, nodes: one.body.nodes })
check('单集带组细节 groupsDetail（refs/场次）', Array.isArray(one.body.groupsDetail) && one.body.groupsDetail.length > 0 && Array.isArray(one.body.groupsDetail[0].refs), one.body.groupsDetail && one.body.groupsDetail[0])

const text = String(one.body.text || '').replace(/\n?$/, '\n') + '\n'
const saved = await call('POST', '/storyboard', { project: raw, ep: 'EP01', text })
const rb = saved.body.rebaseline || {}
check('POST /storyboard 保存成功且重定基准 ok', saved.status === 200 && saved.body.ok === true && rb.ok === true, { sha: saved.body.sha256, code: rb.code, groups: rb.groups, flags: rb.flags })

const after = await call('GET', `/storyboard?project=${q(raw)}&ep=EP01`)
check('保存后 sha 变化、dirty=false、有 user_edit 时间', after.body.sha256 !== one.body.sha256 && after.body.dirty === false && Boolean(after.body.userEditAt), { before: one.body.sha256, after: after.body.sha256, userEditAt: after.body.userEditAt })

const nodes = await call('POST', '/storyboard/nodes', { project: raw, ep: 'EP01' })
check('无节点时 /storyboard/nodes 拒绝（400）', nodes.status === 400, nodes.body)

const bad = await call('POST', '/storyboard', { project: 'C:\\Windows', ep: 'EP01', text: 'x' })
check('越权项目 403', bad.status === 403, bad.body)

for (const d of disposers.reverse()) { try { d() } catch {} }
console.log(failed ? `\n${failed} 项未通过` : '\n全部通过')
process.exit(failed ? 1 : 0)
