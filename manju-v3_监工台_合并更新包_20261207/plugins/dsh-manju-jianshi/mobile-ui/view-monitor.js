/* 光年移动台 · 监工页（电脑端监工台的手机版）
 *
 * 数据全部走 /api/monitor/*（server.py → jianshi.py / manju_status.py 现算）：
 *   projects  = 扫描根下的漫剧项目（带手机端 watch / stop 标记）
 *   judge     = 单项目判定，结果在 result.projects[0]；问题条目是数组
 *               [标题, 详情, issue_id, kind, meta?]，meta 只在 kind=action 时存在
 *   status    = 产出物索引，sections 固定 8 区，资产图片路径是相对项目根的正斜杠路径
 *   decisions = 解析项目 _jobs/决策记录.md，pending 才是等用户拍板的
 * 字段口径见 _recon/jianshi-contract.md §3.2/§3.3/§3.4 与 UI-CONTRACT.md §5。
 */
(function () {
  'use strict'

  var LS_PATH = 'gy.monitor.path'
  var POLL_MS = 60000
  var TEXT_EXT = /\.(md|txt|json|csv|log|ya?ml|html?|srt)$/i

  var TABS = [
    { id: 'overview', label: '总览' },
    { id: 'issues', label: '问题' },
    { id: 'outputs', label: '产出物' },
    { id: 'decisions', label: '拍板' }
  ]

  // 流程进度（2026-12-04 与电脑端 1.2.x 统一）：9 步 + 体量权重算整体百分比 + 当前步。
  // 口径同 client.js 的 ProgressFlow：提示词/资产图/分镜/封存/台词审核/分组/场景/视频节点/成片。
  var FLOW_RATE = { '资产图': 1.5, '提示词': 2, '分镜': 8, '封存': 0.5, '台词审核': 0.3, '分组': 0.5, '场景': 3, '视频节点': 3, '成片': 5 }

  var SEC_SHORT = {
    s1_prompts: '提示词/分镜',
    s2_char_assets: '角色',
    s3_prop_assets: '道具',
    s4_scene_assets: '场景',
    s5_asset_issues: '资产问题',
    s6_video_outputs: '视频',
    s7_video_issues: '视频问题',
    s8_final_outputs: '成片'
  }

  var IMG_BUCKETS = [
    ['03', '设定图'],
    ['04', '精修'],
    ['05', '多状态'],
    ['angles', '多角度'],
    ['plan', '平面图']
  ]

  var VIDEO_STATES = {
    node_ready: ['节点就绪', 'acc'],
    generated: ['已生成', 'ok'],
    done: ['完成', 'ok'],
    running: ['生成中', 'warn'],
    pending: ['待跑', ''],
    run_failed: ['生成失败', 'bad'],
    failed: ['失败', 'bad'],
    run_skipped: ['跑过跳过', ''],
    stale: ['过期', 'warn'],
    skipped: ['跳过', 'warn']
  }

  var KIND_META = {
    action: { label: '待处理', cls: 'warn', hint: '可一键标记，项目文件不会被改' },
    history: { label: '历史', cls: '', hint: '历史已经发生，只能记录' },
    later: { label: '后续', cls: 'acc', hint: '后续阶段才要处理' }
  }

  var S = {
    el: null,
    GY: null,
    mounted: false,
    // 项目
    roots: [],
    projects: [],
    project: null,
    projectsErr: '',
    projectsAt: 0,
    // 判定
    judge: null,
    judgeErr: '',
    judging: false,
    judgeMs: 0,
    // 产出物
    status: null,
    statusErr: '',
    statusLoading: false,
    statusMeta: '',
    statusAt: 0,
    // 决策
    decisions: null,
    decisionsErr: '',
    decisionsLoading: false,
    // 视图状态
    tab: 'overview',
    filter: 'all',
    fold: {},
    open: {},
    openEp: {},
    playing: '',
    timer: null,
    pollBusy: false
  }

  // ---------------------------------------------------------------- 小工具
  var ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

  function esc(v) {
    if (S.GY && typeof S.GY.esc === 'function') return S.GY.esc(v == null ? '' : String(v))
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) { return ESC_MAP[c] })
  }

  function txt(v) { return v == null ? '' : String(v) }

  function pad2(n) { return n < 10 ? '0' + n : '' + n }

  // 秒级时间戳 → MM-DD HH:mm
  function fmtTs(sec) {
    var n = Number(sec)
    if (!n) return ''
    var d = new Date(n * 1000)
    if (isNaN(d.getTime())) return ''
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes())
  }

  function fmtAge(sec) {
    var s = Number(sec) || 0
    if (s < 60) return '不到 1 分钟'
    if (s < 3600) return Math.round(s / 60) + ' 分钟'
    if (s < 86400) return Math.round(s / 3600) + ' 小时'
    return Math.round(s / 86400) + ' 天'
  }

  function fmtMin(m) {
    if (m == null || m === '') return ''
    var v = Number(m)
    if (isNaN(v)) return ''
    if (v < 1) return '刚刚'
    if (v < 60) return Math.round(v) + ' 分钟前'
    if (v < 1440) return Math.round(v / 60) + ' 小时前'
    return Math.round(v / 1440) + ' 天前'
  }

  // "2026-12-03 21:46:10" 这类生成时间 → 多久以前
  function fmtStampAge(s) {
    if (!s) return ''
    var t = Date.parse(String(s).replace(' ', 'T'))
    if (!isFinite(t)) return ''
    return fmtMin((Date.now() - t) / 60000)
  }

  function fmtSize(b) {
    if (S.GY && typeof S.GY.fmtSize === 'function') return S.GY.fmtSize(Number(b) || 0)
    var n = Number(b) || 0
    if (n < 1024) return n + ' B'
    if (n < 1048576) return (n / 1024).toFixed(0) + ' KB'
    if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB'
    return (n / 1073741824).toFixed(2) + ' GB'
  }

  function toast(msg) {
    try {
      if (S.GY && typeof S.GY.toast === 'function') S.GY.toast(msg)
      else if (window.console) console.log('[monitor] ' + msg)
    } catch (e) { /* 提示失败不影响主流程 */ }
  }

  function confirmBox(title, text) {
    if (S.GY && typeof S.GY.confirm === 'function') return S.GY.confirm(title, text)
    return Promise.resolve(true)
  }

  function api(path, opts) {
    if (!S.GY || typeof S.GY.api !== 'function') return Promise.reject(new Error('页面工具没加载（GY.api）'))
    return S.GY.api(path, opts)
  }

  function post(path, body) {
    if (S.GY && typeof S.GY.post === 'function') return S.GY.post(path, body)
    return api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    })
  }

  function errMsg(e) {
    if (!e) return '未知错误'
    if (e.data && e.data.error) return txt(e.data.error) + (e.data.detail ? '：' + txt(e.data.detail) : '')
    return txt(e.message || e)
  }

  function mkErr(data) {
    var e = new Error((data && data.error) || '接口返回失败')
    e.data = data || {}
    return e
  }

  function samePath(a, b) {
    return txt(a).replace(/\//g, '\\').toLowerCase() === txt(b).replace(/\//g, '\\').toLowerCase()
  }

  function projPath() {
    if (S.status && S.status.project && S.status.project.path) return txt(S.status.project.path)
    if (S.judge && S.judge.project && S.judge.project.path) return txt(S.judge.project.path)
    return S.project ? txt(S.project.path) : ''
  }

  // 相对项目根的路径 → 绝对路径（后端 media / text 只收绝对路径）
  function absOf(rel) {
    var p = txt(rel).replace(/\\/g, '/')
    if (!p) return ''
    if (/^[a-zA-Z]:\//.test(p) || p.indexOf('//') === 0) return p.replace(/\//g, '\\')
    var base = projPath().replace(/[\\/]+$/, '').replace(/\//g, '\\')
    return base + '\\' + p.replace(/\//g, '\\')
  }

  function isRemote(u) { return /^https?:\/\//i.test(txt(u)) }

  function mediaUrl(absPath) {
    if (!absPath) return ''
    if (isRemote(absPath)) return absPath
    if (S.GY && typeof S.GY.mediaUrl === 'function') return S.GY.mediaUrl(absPath)
    return '/api/monitor/media?path=' + encodeURIComponent(absPath)
  }

  // 列表里一律用小图（服务端按 w 缩，失败回落原图），不然一张就是 3~8MB
  function thumbUrl(absPath, width) {
    if (!absPath) return ''
    if (isRemote(absPath)) return absPath
    if (S.GY && typeof S.GY.thumbUrl === 'function') return S.GY.thumbUrl(absPath, width)
    return mediaUrl(absPath) + (width ? '&w=' + width : '')
  }

  function videoSrc(u) {
    if (!u) return ''
    if (isRemote(u)) return txt(u)
    return mediaUrl(absOf(u))
  }

  function openImage(absPath, name) {
    if (!absPath) return
    if (S.GY && typeof S.GY.openImage === 'function') { S.GY.openImage(absPath); return }
    if (S.GY && typeof S.GY.sheet === 'function') {
      S.GY.sheet('<div class="mon-sheet-img"><img src="' + thumbUrl(absPath, 1600) + '" alt="' + esc(name) + '"></div>')
      return
    }
    toast('看图组件没加载')
  }

  function openText(absPath, title) {
    if (!absPath) return
    if (S.GY && typeof S.GY.openText === 'function') { S.GY.openText(absPath, title || '预览'); return }
    toast('预览组件没加载')
  }

  function openVideo(absPath, title) {
    if (!absPath) return
    if (S.GY && typeof S.GY.sheet === 'function') {
      S.GY.sheet(
        '<div class="mon-sheet-video">' +
          '<div class="mon-sheet-hd"><span class="section-title">' + esc(title || '视频') + '</span>' +
          '<button class="icon-btn" data-act="close-sheet">✕</button></div>' +
          '<video src="' + mediaUrl(absPath) + '" controls autoplay playsinline preload="metadata"></video>' +
        '</div>'
      )
      var sheet = document.getElementById('sheet')
      if (sheet) {
        var btn = sheet.querySelector('[data-act="close-sheet"]')
        if (btn) btn.addEventListener('click', function () {
          if (S.GY && S.GY.closeSheet) S.GY.closeSheet()
        })
      }
      return
    }
    window.open(mediaUrl(absPath), '_blank')
  }

  function basename(p) {
    var s = txt(p).replace(/\\/g, '/')
    var i = s.lastIndexOf('/')
    return i >= 0 ? s.slice(i + 1) : s
  }

  // ---------------------------------------------------------------- 数据取值
  function currentRep() {
    if (!S.judge || !S.judge.result) return null
    var projs = S.judge.result.projects
    if (!Array.isArray(projs) || !projs.length) return null
    return projs[0] || null
  }

  function currentTop() {
    return (S.judge && S.judge.result) || null
  }

  function parseIssue(arr) {
    if (!Array.isArray(arr)) return null
    var meta = arr[4]
    return {
      title: txt(arr[0]),
      detail: txt(arr[1]),
      id: txt(arr[2] || 'other'),
      kind: txt(arr[3] || 'action'),
      meta: meta && typeof meta === 'object' ? meta : null
    }
  }

  function issueList(raw) {
    return (raw || []).map(parseIssue).filter(Boolean)
  }

  function anomalies() {
    var rep = currentRep()
    return rep ? issueList(rep.anomalies) : []
  }

  function auditWarnings() {
    var rep = currentRep()
    return rep ? issueList(rep.warnings) : []
  }

  function gapIssues() {
    // 只有资产缺口这类「要不要花钱重出」才进拍板页；decision-log 是审计问题，留在问题页
    return anomalies().filter(function (it) { return it.id === 'asset-gap' })
  }

  function pendingDecisions() {
    return (S.decisions && Array.isArray(S.decisions.pending)) ? S.decisions.pending : []
  }

  function doneDecisions() {
    var lines = (S.decisions && Array.isArray(S.decisions.lines)) ? S.decisions.lines : []
    return lines.filter(function (d) { return d && d.done })
  }

  function isPaused() {
    var rep = currentRep()
    if (rep) return rep.watch === false
    return !!(S.project && S.project.watch === false)
  }

  function isStopped() {
    var rep = currentRep()
    return !!(rep && rep.user_stop)
  }

  // 大状态卡的颜色判定：红=必须处理或停摆，黄=提醒或监工不在跑，绿=正常
  function heroState(rep) {
    if (!rep) return { level: 'idle', label: '还没判定', note: '' }
    var acts = issueList(rep.anomalies).filter(function (i) { return i.kind === 'action' })
    var others = issueList(rep.anomalies).filter(function (i) { return i.kind !== 'action' })
    var warns = issueList(rep.warnings)
    var p0 = acts.filter(function (i) { return i.meta && i.meta.priority === 'p0' }).length
    var mins = rep.minutes_since_change
    if (rep.user_stop) {
      var sn = txt(rep.user_stop.note)
      if (sn === '光年移动台') sn = ''
      return {
        level: 'warn',
        label: '已手动停止',
        note: '监工不接手、不重跑、不催办' + (sn ? '；' + sn : '')
      }
    }
    if (rep.watch === false) {
      return { level: 'warn', label: '监工已暂停', note: '监工已暂停（电脑端或手机端关的都算），问题清单为空不是没问题；恢复后重新判定' }
    }
    if (acts.length) {
      var label = '有 ' + acts.length + ' 项必须处理'
      if (p0) label += '（P0 ' + p0 + ' 项）'
      return { level: 'bad', label: label, note: '' }
    }
    if (warns.length || others.length) {
      return { level: 'warn', label: '有 ' + (warns.length + others.length) + ' 项提醒', note: '' }
    }
    if (mins != null && mins > 15 && rep.next_step) {
      return { level: 'warn', label: '停在「' + txt(rep.next_step).slice(0, 12) + '」', note: '' }
    }
    return { level: 'ok', label: '正常推进', note: '' }
  }

  function badgeHTML(n) {
    if (!n) return ''
    return '<span class="badge">' + (n > 99 ? '99+' : n) + '</span>'
  }

  function genesis() {
    var m = S.project || {}
    return [genreLabel(m.genre), styleLabel(m.style), txt(m.aspect), txt(m.stage)].filter(Boolean).join(' · ')
  }

  function genreLabel(g) {
    if (!g) return ''
    if (g === '女频' || g === '男频') return g
    return txt(g)
  }

  function styleLabel(s) {
    if (s === 'real') return '仿真人'
    if (s === '3d') return '3D'
    return txt(s)
  }

  // ---------------------------------------------------------------- 生命周期
  function mount(el, GY) {
    destroy()
    S.mounted = true
    S.el = el
    S.GY = GY || window.GY || {}
    el.innerHTML =
      '<div class="mon">' +
        '<div id="mon-proj"></div>' +
        '<div id="mon-hero"></div>' +
        '<div id="mon-tabs"></div>' +
        '<div id="mon-body"></div>' +
      '</div>'
    el.addEventListener('click', onClick)
    renderHero()
    renderBody()
    S.timer = setInterval(tick, POLL_MS)
    loadProjects(false).then(function () {
      if (!S.mounted) return
      var pick = pickDefaultProject()
      if (pick) selectProject(pick, { first: true })
      else render()
    })
  }

  function destroy() {
    if (S.timer) clearInterval(S.timer)
    S.timer = null
    if (S.el) {
      try { S.el.removeEventListener('click', onClick) } catch (e) { /* 已卸载 */ }
    }
    S.el = null
    S.GY = null
    S.mounted = false
    S.judge = null
    S.judgeErr = ''
    S.judging = false
    S.status = null
    S.statusErr = ''
    S.statusLoading = false
    S.decisions = null
    S.decisionsErr = ''
    S.decisionsLoading = false
    S.projects = []
    S.roots = []
    S.project = null
    S.projectsErr = ''
    S.tab = 'overview'
    S.filter = 'all'
    S.fold = {}
    S.open = {}
    S.openEp = {}
    S.playing = ''
    S.pollBusy = false
  }

  // ---------------------------------------------------------------- 请求
  function loadProjects(force) {
    return api('/api/monitor/projects' + (force ? '?refresh=1' : '')).then(function (data) {
      var roots = (data && data.roots) || []
      var all = []
      roots.forEach(function (r) {
        (r.projects || []).forEach(function (p) {
          if (!p || !p.path) return
          p.__root = r.root || ''
          all.push(p)
        })
      })
      S.roots = roots
      S.projects = all
      S.projectsErr = ''
      S.projectsAt = Date.now()
    }).catch(function (e) {
      S.projectsErr = errMsg(e)
    })
  }

  function pickDefaultProject() {
    if (!S.projects.length) return null
    var saved = ''
    try { saved = localStorage.getItem(LS_PATH) || '' } catch (e) { /* 隐私模式 */ }
    if (saved) {
      for (var i = 0; i < S.projects.length; i++) {
        if (samePath(S.projects[i].path, saved)) return S.projects[i]
      }
    }
    var live = S.projects.filter(function (p) { return p.watch !== false && !p.stop })
    return live[0] || S.projects[0]
  }

  function selectProject(proj, opts) {
    opts = opts || {}
    S.project = proj
    try { localStorage.setItem(LS_PATH, proj.path) } catch (e) { /* 隐私模式 */ }
    S.judge = null
    S.judgeErr = ''
    S.judgeMs = 0
    S.status = null
    S.statusErr = ''
    S.statusMeta = ''
    S.decisions = null
    S.decisionsErr = ''
    S.fold = {}
    S.open = {}
    S.openEp = {}
    S.playing = ''
    render()
    var jobs = [loadJudge(!!opts.refresh), loadDecisions()]
    if (S.tab === 'outputs') jobs.push(loadStatus(false))
    return Promise.all(jobs)
  }

  function loadJudge(refresh, quiet) {
    if (!S.project || S.judging) return Promise.resolve()
    S.judging = true
    var el = S.el
    if (!S.judge) renderHero()
    var url = '/api/monitor/judge?path=' + encodeURIComponent(S.project.path) + (refresh ? '&refresh=1' : '')
    return api(url).then(function (data) {
      if (!data || data.ok === false) throw mkErr(data)
      S.judge = data
      S.judgeErr = ''
      S.judgeMs = Number(data.ms) || 0
    }).catch(function (e) {
      S.judgeErr = errMsg(e)
      S.judge = null
    }).then(function () {
      S.judging = false
      if (S.el !== el) return
      var y = window.scrollY
      render()
      // 静默轮询时别把页面滚回顶部
      if (quiet) window.scrollTo(0, y)
    })
  }

  function loadStatus(refresh) {
    if (!S.project || S.statusLoading) return Promise.resolve()
    S.statusLoading = true
    S.statusErr = ''
    renderBody()
    var url = '/api/monitor/status?path=' + encodeURIComponent(S.project.path) + (refresh ? '&refresh=1' : '')
    return api(url).then(function (data) {
      if (!data || data.ok === false) throw mkErr(data)
      S.status = data.status || null
      var genAt = S.status && S.status.generated_at ? txt(S.status.generated_at) : ''
      var age = fmtStampAge(genAt)
      S.statusMeta = genAt ? ('生成于 ' + genAt + (age ? '（' + age + '）' : '')) : '已读取'
      S.statusAt = Date.now()
    }).catch(function (e) {
      S.statusErr = errMsg(e)
      S.status = null
    }).then(function () {
      S.statusLoading = false
      renderBody()
    })
  }

  function loadDecisions() {
    if (!S.project || S.decisionsLoading) return Promise.resolve()
    S.decisionsLoading = true
    var url = '/api/monitor/decisions?path=' + encodeURIComponent(S.project.path)
    return api(url).then(function (data) {
      if (data && data.ok === false) throw mkErr(data)
      S.decisions = data || null
      S.decisionsErr = ''
    }).catch(function (e) {
      S.decisionsErr = errMsg(e)
      S.decisions = null
    }).then(function () {
      S.decisionsLoading = false
      // 待拍板数量在大状态卡上，也要跟着更新
      renderHero()
      renderTabs()
      if (S.tab === 'decisions') renderBody()
    })
  }

  function tick() {
    if (document.hidden || !S.project || !S.el) return
    // 产出物页：不跟着 60 秒轮询狂跑 manju_status.py，但停留超过 5 分钟自动静默刷一次，
    // 免得整晚盯着一份几小时前的 status.json。
    if (S.tab === 'outputs') {
      if (!S.statusLoading && S.status && S.statusAt && Date.now() - S.statusAt > 5 * 60 * 1000) loadStatus(false)
      return
    }
    if (S.pollBusy) return
    S.pollBusy = true
    // 静默轮询：重渲染后把滚动位置放回去，免得读到一半被弹回顶部
    loadJudge(false, true).then(function () { S.pollBusy = false })
    loadDecisions()
  }

  // ---------------------------------------------------------------- 渲染：骨架
  function render(opts) {
    opts = opts || {}
    if (!S.el) return
    var y = window.scrollY
    renderProj()
    renderHero()
    renderTabs()
    renderBody()
    if (opts.keepScroll) window.scrollTo(0, y)
  }

  function renderProj() {
    var box = document.getElementById('mon-proj')
    if (!box) return
    var proj = S.project
    if (!proj) {
      var hint = S.projectsErr ? '项目列表读取失败' : '还没有选项目'
      box.innerHTML =
        '<div class="mon-projbar"><button class="mon-proj" data-act="proj">' +
          '<span class="mon-proj-txt"><span class="mon-proj-name">' + esc(hint) + '</span>' +
          '<span class="mon-proj-meta">' + esc(S.projectsErr || '点这里选择要看的项目') + '</span></span>' +
          '<span class="mon-caret">选择 ▾</span>' +
        '</button></div>'
      return
    }
    box.innerHTML =
      '<div class="mon-projbar"><button class="mon-proj" data-act="proj">' +
        '<span class="mon-proj-txt">' +
          '<span class="mon-proj-name">' + esc(proj.title || proj.name || '未命名项目') + '</span>' +
          '<span class="mon-proj-meta">' + esc(genesis() || proj.path) + '</span>' +
        '</span>' +
        '<span class="mon-caret">切换 ▾</span>' +
      '</button></div>'
  }

  function renderHero() {
    var box = document.getElementById('mon-hero')
    if (!box) return
    if (!S.project) { box.innerHTML = ''; return }
    var rep = currentRep()

    if (S.judgeErr) {
      box.innerHTML =
        '<div class="card mon-hero mon-hero-bad">' +
          '<div class="mon-hero-hd"><span class="mon-dot"></span><span class="mon-hero-state">判定失败</span></div>' +
          '<div class="mon-err">' + esc(S.judgeErr) + '</div>' +
          '<div class="mon-hero-actions">' +
            '<button class="btn mini primary" data-act="retry-judge">重试判定</button>' +
            '<button class="btn mini ghost" data-act="proj">换项目</button>' +
            '<button class="btn mini ghost" data-act="refresh">刷新</button>' +
          '</div>' +
        '</div>'
      return
    }

    if (!rep) {
      box.innerHTML =
        '<div class="card mon-hero mon-hero-loading">' +
          '<div class="skeleton mon-skel-line"></div>' +
          '<div class="skeleton mon-skel-line short"></div>' +
          '<div class="skeleton mon-skel-block"></div>' +
        '</div>'
      return
    }

    var st = heroState(rep)
    var pend = pendingDecisions().length + gapIssues().length
    var top = currentTop() || {}
    var ver = (top.align && top.align.snapshot_version) || ''
    var flow = rep.flow_version || 'v3'
    var boards = Number((rep.chain || {}).分镜稿 || 0)
    var pausedNow = rep.watch === false || !!rep.user_stop

    // ---- 第一眼①：有没有在跑 ----
    var sess = (top.sessions && top.sessions.sessions) || []
    var activeIds = top.active_sessions || []
    var running = sess.filter(function (s) {
      return (s.id && activeIds.indexOf(s.id) >= 0) || (typeof s.minutes_ago === 'number' && s.minutes_ago <= 2)
    })
    var lastMin = null
    sess.forEach(function (s) {
      if (typeof s.minutes_ago === 'number' && (lastMin === null || s.minutes_ago < lastMin)) lastMin = s.minutes_ago
    })
    var runText, runCls
    if (pausedNow) {
      runText = '监工不在跑'
      runCls = 'idle'
    } else if (running.length) {
      runText = 'wb 正在跑（' + running.length + ' 个会话）'
      runCls = 'run'
    } else {
      runText = 'wb 没在跑' + (lastMin != null ? '（最后一次活动 ' + Math.round(lastMin) + ' 分钟前）' : '')
      runCls = 'stop'
    }

    // ---- 第一眼②：跑到哪了（与电脑端同一套 9 步加权口径）----
    var c = rep.chain || {}
    var fs = flowSteps(rep)
    var doneN = fs.doneCount
    var pct = fs.overallPct
    var nextText = pausedNow ? '监工不在跑' : (rep.next_step || (boards ? boards + ' 集分镜' : (S.project.stage || '链路已完整')))

    var kv = [
      ['下一步', esc(nextText)],
      ['最后改动', esc(rep.last_change ? (rep.last_change + (fmtMin(rep.minutes_since_change) ? '（' + fmtMin(rep.minutes_since_change) + '）' : '')) : '—')],
      ['版本', esc(flow + (rep.skill_used ? ' · ' + rep.skill_used : '') + (ver ? ' · 对齐 ' + ver : ''))],
      ['待拍板', pend ? '<b class="mon-em">' + pend + ' 条</b>' : '0 条']
    ]

    box.innerHTML =
      '<div class="card mon-hero mon-hero-' + st.level + '">' +
        '<div class="mon-runbar ' + runCls + '"><span class="mon-dot"></span>' + esc(runText) +
          '<span class="mon-runbar-prog">进度 ' + doneN + '/' + fs.steps.length + ' 步 · ' + pct + '%</span></div>' +
        '<div class="mon-progress"><i style="width:' + pct + '%"></i></div>' +
        '<div class="mon-hero-hd">' +
          '<span class="mon-hero-state">' + esc(st.label) + '</span>' +
        '</div>' +
        '<div class="mon-kv-grid">' + kv.map(function (row) {
          return '<div class="mon-kv"><span class="mon-kv-k">' + row[0] + '</span><span class="mon-kv-v">' + row[1] + '</span></div>'
        }).join('') + '</div>' +
        (st.note ? '<div class="mon-hero-note">' + esc(st.note) + '</div>' : '') +
        flowChips(rep) +
        '<div class="mon-hero-actions">' + heroActions(rep) + '</div>' +
      '</div>'
  }

  function heroActions(rep) {
    var paused = rep ? rep.watch === false : !!(S.project && S.project.watch === false)
    var stopped = !!(rep && rep.user_stop)
    var manual = stopped && rep.user_stop.source === 'manual'
    var refresh = S.judging
      ? '<button class="btn mini primary" disabled>判定中…</button>'
      : '<button class="btn mini primary" data-act="refresh">刷新</button>'
    var watchBtn = paused
      ? '<button class="btn mini" data-act="watch">恢复监工</button>'
      : '<button class="btn mini ghost" data-act="watch">暂停监工</button>'
    var stopBtn = ''
    if (stopped) {
      if (manual) stopBtn = '<button class="btn mini danger" data-act="stop">解除停止</button>'
    } else {
      stopBtn = '<button class="btn mini ghost" data-act="stop">手动停止</button>'
    }
    return refresh + watchBtn + stopBtn
  }

  function renderTabs() {
    var box = document.getElementById('mon-tabs')
    if (!box) return
    var acts = anomalies().filter(function (i) { return i.kind === 'action' }).length
    var pend = pendingDecisions().length + gapIssues().length
    box.innerHTML =
      '<div class="segmented mon-tabs">' + TABS.map(function (t) {
        var b = t.id === 'issues' ? badgeHTML(acts) : (t.id === 'decisions' ? badgeHTML(pend) : '')
        return '<button data-act="tab" data-tab="' + t.id + '" class="' + (S.tab === t.id ? 'on' : '') + '">' +
          t.label + b + '</button>'
      }).join('') + '</div>'
  }

  function renderBody() {
    var box = document.getElementById('mon-body')
    if (!box) return
    if (!S.project) {
      box.innerHTML = emptyProjectsHTML()
      return
    }
    var html
    if (S.tab === 'overview') html = overviewHTML()
    else if (S.tab === 'issues') html = issuesHTML()
    else if (S.tab === 'outputs') html = outputsHTML()
    else html = decisionsHTML()
    box.innerHTML = '<div class="mon-stack">' + html + '</div>'
    if (S.tab === 'overview') focusFlowStep()
  }

  // 9 步轨道在手机上装不下：渲染后把当前步滚到中间，别让人以为高亮丢了
  function focusFlowStep() {
    var track = document.querySelector('.mon-flow-track')
    if (!track) return
    var cur = Number(track.getAttribute('data-cur'))
    var step = track.children[cur]
    if (!step) return
    var target = step.offsetLeft - Math.max(0, (track.clientWidth - step.offsetWidth) / 2)
    try { track.scrollLeft = Math.max(0, target) } catch (e) { /* 忽略 */ }
  }

  // ---------------------------------------------------------------- 渲染：通用块
  function skeletonCards() {
    return '<div class="card"><div class="skeleton mon-skel-line"></div><div class="skeleton mon-skel-line short"></div></div>' +
      '<div class="card"><div class="skeleton mon-skel-line"></div><div class="skeleton mon-skel-block"></div>' +
      '<div class="skeleton mon-skel-line short"></div></div>'
  }

  function errHTML(msg, act) {
    return '<div class="card mon-errbox">' +
      '<div class="mon-err-title">读取失败</div>' +
      '<div class="mon-err">' + esc(msg) + '</div>' +
      '<div class="row"><button class="btn mini" data-act="' + act + '">重试</button>' +
      '<button class="btn mini ghost" data-act="proj">换项目</button></div>' +
    '</div>'
  }

  function emptyProjectsHTML() {
    var roots = S.roots.map(function (r) { return r.root }).filter(Boolean)
    return '<div class="card mon-emptybox">' +
      '<div class="empty">没有扫到漫剧项目</div>' +
      '<div class="mon-hint">扫描根：' + esc(roots.join('、') || '（没配 projectRoots）') + '</div>' +
      '<div class="mon-hint">目录里只要有 _config.json 就会被扫到（不要求 00_剧本分段 / _jobs / 03_设定图 这些子目录）。</div>' +
      (S.projectsErr ? '<div class="mon-err">' + esc(S.projectsErr) + '</div>' : '') +
      '<div class="row"><button class="btn mini primary" data-act="refresh">重新扫描</button></div>' +
    '</div>'
  }

  function stateBanner(rep) {
    if (!rep) return ''
    if (rep.user_stop) {
      var at = rep.user_stop.at ? '（' + rep.user_stop.at + '）' : ''
      return '<div class="mon-banner warn">已手动停止' + esc(at) + '：监工不接手、不重跑、不催办。</div>'
    }
    if (rep.watch === false) {
      return '<div class="mon-banner warn">监工已暂停：问题清单为空不是「没问题」，是没在判。</div>'
    }
    return ''
  }

  // ---------------------------------------------------------------- 总览
  function overviewHTML() {
    if (S.judgeErr) return errHTML(S.judgeErr, 'retry-judge')
    var rep = currentRep()
    if (!rep) return skeletonCards()
    var paused = rep.watch === false || !!rep.user_stop
    // 暂停/停止的说明在大状态卡里，这里不再重复横幅
    var parts = [flowCard(rep)]
    if (!paused) {
      parts.push(auditCard(rep))
      parts.push(untouchedCard())
      parts.push(sessionsCard())
    } else {
      parts.push('<div class="card"><div class="card-title">判定结论</div>' +
        '<div class="mon-hint">' + esc(rep.watch === false ? '监工暂停期间不算问题清单，恢复后重新判定。' : '手动停止期间监工不接手，恢复后重新判定。') + '</div></div>')
    }
    parts.push(countsCard(rep))
    parts.push(alignCard())
    return parts.join('')
  }

  // 电脑端 ProgressFlow 的移动版：返回 9 步（含 done/total/pct/eta）+ 当前步 + 整体百分比
  function flowSteps(rep) {
    var c = (rep && rep.chain) || {}
    var num = function (k) { return Number(c[k] || 0) }
    var asset = c['资产作业'] || {}
    var assetDone = Object.keys(asset).reduce(function (n, k) { return n + Number((asset[k] && asset[k].done) || 0) }, 0)
    var assetTotal = Object.keys(asset).reduce(function (n, k) { return n + Number((asset[k] && asset[k].total) || 0) }, 0)
    var base = Math.max(num('分镜稿'), 1)
    var hasCov = !!c.scene_coverage
    var p3g = num('p3g清理终稿')
    // 提示词的应写数量是状态数（一张状态出 03/04/05 多张图），不是图片作业数
    var promptTotal = num('资产状态') || assetTotal
    var promptDone = Math.min(num('提示词'), promptTotal || num('提示词'))
    var raw = [
      { label: '提示词', done: promptDone, total: promptTotal, weight: 8 },
      { label: '资产图', done: assetDone, total: assetTotal, weight: 20 },
      { label: '分镜', done: num('分镜稿'), total: base, weight: 15 },
      { label: '封存', done: num('封存'), total: base, weight: 4 },
      { label: '台词审核', done: num('台词审核'), total: num('封存') || base, weight: 4 },
      { label: '分组', done: num('分组'), total: base, weight: 4 },
      { label: '场景', done: (hasCov ? 1 : 0) + (p3g > 0 ? 1 : 0), total: 2, weight: 10 },
      { label: '视频节点', done: num('视频节点'), total: num('分组') || base, weight: 10 },
      { label: '成片', done: num('成片'), total: base, weight: 10 }
    ]
    var complete = function (s) { return s.total > 0 ? s.done >= s.total : s.done > 0 }
    var next = (rep && rep.next_step) || ''
    var detect = function (label) {
      if (!next) return false
      if (label === '场景') return /场景/.test(next)
      if (label === '分镜') return /分镜/.test(next)
      if (label === '视频节点') return /视频|建节点/.test(next)
      return next.indexOf(label) >= 0
    }
    var steps = raw.map(function (s) {
      var remaining = Math.max(0, s.total - s.done)
      var pct = s.total > 0 ? Math.min(100, Math.round(s.done / s.total * 100)) : (s.done > 0 ? 100 : 0)
      return { label: s.label, done: s.done, total: s.total, weight: s.weight, remaining: remaining, pct: pct,
        eta: Math.round(remaining * (FLOW_RATE[s.label] || 1)), complete: complete(s) }
    })
    var currentIndex = -1
    for (var i = 0; i < steps.length; i++) { if (detect(steps[i].label)) { currentIndex = i; break } }
    // next_step 里可能提到已完成的步（例如「资产提示词已齐」里的「提示词」）——已完成的步不能当当前步
    if (currentIndex >= 0 && steps[currentIndex].complete) currentIndex = -1
    if (currentIndex < 0) for (var j = 0; j < steps.length; j++) { if (!steps[j].complete) { currentIndex = j; break } }
    if (currentIndex < 0) currentIndex = steps.length - 1
    var weightSum = steps.reduce(function (n, s) { return n + s.weight }, 0)
    var overallPct = Math.round(steps.reduce(function (n, s) { return n + s.weight * s.pct }, 0) / Math.max(1, weightSum))
    var doneCount = 0
    for (var k = 0; k < currentIndex; k++) { if (steps[k].complete) doneCount++ }
    return { steps: steps, current: steps[currentIndex], currentIndex: currentIndex, overallPct: overallPct, doneCount: doneCount }
  }

  function flowCard(rep) {
    var f = flowSteps(rep)
    var cur = f.current
    var next = rep.next_step
    var track = f.steps.map(function (s, i) {
      var state = s.complete ? 'done' : (i === f.currentIndex ? 'current' : 'todo')
      return '<div class="mon-step ' + state + '">' +
        '<span class="mon-step-dot"></span>' +
        '<span class="mon-step-name">' + esc(s.label) + '</span>' +
        '<span class="mon-step-num">' + (s.total > 0 ? s.done + '/' + s.total : String(s.done)) + '</span>' +
      '</div>'
    }).join('')
    var curBody = !cur ? '' :
      '<div class="mon-flow-cur">' +
        '<div class="mon-flow-cur-hd">' +
          '<span class="mon-flow-cur-name">' + esc(cur.label) + '</span>' +
          '<span class="mon-flow-cur-overall" title="项目整体进度 ' + f.overallPct + '%">' +
            '整体 <span class="mon-flow-ovbar"><i style="width:' + f.overallPct + '%"></i></span>' + f.overallPct + '%' +
          '</span>' +
        '</div>' +
        '<div class="mon-flow-cur-nums">' +
          (cur.total > 0 ? '已 ' + cur.done + ' · 未 ' + cur.remaining : '已 ' + cur.done) +
        '</div>' +
        '<div class="mon-flow-bar"><i style="width:' + cur.pct + '%"></i></div>' +
        '<div class="mon-flow-eta">' +
          (cur.total === 0 && cur.done === 0 ? '未开始'
            : cur.remaining > 0 ? '还剩 ' + cur.remaining + ' 项 · 预计约 ' + cur.eta + ' 分钟'
              : cur.total === 0 ? '已 ' + cur.done : '本步已完成') +
        '</div>' +
      '</div>'
    return '<div class="card">' +
      '<div class="mon-flow-head">' +
        '<div class="card-title">流程进度</div>' +
        '<span class="mon-dim">' + f.doneCount + '/' + f.steps.length + ' 步完成' +
          (next ? ' · 下一步：' + esc(next) : '') + ' · 左右滑动看全部 9 步</span>' +
      '</div>' +
      curBody +
      '<div class="mon-flow-track" data-cur="' + f.currentIndex + '">' + track + '</div>' +
      '<div class="mon-flow-note">续跑、派活、修图、精修分镜在电脑端监工台；手机只做查看和停 / 启监工。</div>' +
    '</div>'
  }

  // 电脑端同口径的统计 chips（提示词/资产图/音色/分镜稿·封存/台词审核/分组/场景 coverage/视频节点/待出作业）
  function flowChips(rep) {
    var c = (rep && rep.chain) || {}
    var asset = c['资产作业'] || {}
    var assetDone = Object.keys(asset).reduce(function (n, k) { return n + Number((asset[k] && asset[k].done) || 0) }, 0)
    var assetTotal = Object.keys(asset).reduce(function (n, k) { return n + Number((asset[k] && asset[k].total) || 0) }, 0)
    var rows = [
      { text: '提示词 <b>' + Number(c['提示词'] || 0) + '</b>' },
      { text: '资产图 <b>' + assetDone + '/' + assetTotal + '</b>' },
      { text: '音色 <b>' + Number(c['音色'] || 0) + '</b>' },
      { text: '分镜稿 <b>' + (c['分镜稿'] == null ? '-' : c['分镜稿']) + '</b> / 封存 <b>' + (c['封存'] == null ? '-' : c['封存']) + '</b>' },
      { text: '台词审核 <b>' + Number(c['台词审核'] || 0) + '</b>' },
      { text: '分组 <b>' + (c['分组'] == null ? '-' : c['分组']) + '</b>' },
      { text: '场景 coverage ' + (c.scene_coverage ? '<b>有</b>' : '<b>无</b>'), cls: c.scene_coverage ? 'ok' : 'warn' },
      { text: '视频节点 <b>' + Number(c['视频节点'] || 0) + '</b>' },
      { text: '待出作业 <b>' + Number((rep && rep.pending_jobs) || 0) + '</b>' }
    ]
    return '<div class="mon-chips">' + rows.map(function (r) {
      return '<span class="mon-chip' + (r.cls ? ' ' + r.cls : '') + '">' + r.text + '</span>'
    }).join('') + '</div>'
  }

  function auditCard(rep) {
    var audit = rep.audit || {}
    var errors = audit.errors || []
    var warns = audit.warnings || []
    var infos = audit.info || []
    if (!errors.length && !warns.length && !infos.length) {
      return '<div class="card"><div class="card-title">审计<span class="mon-title-note">audit_run 没有输出</span></div>' +
        '<div class="mon-hint">脚本没给东西，可能是项目还没进到审计能判的阶段。</div></div>'
    }
    var line = function (text, cls) {
      return '<div class="mon-line ' + cls + '">' + esc(text) + '</div>'
    }
    return '<div class="card">' +
      '<div class="card-title">审计' +
        '<span class="mon-title-note">' +
          (errors.length ? '<span class="chip bad">错误 ' + errors.length + '</span> ' : '') +
          (warns.length ? '<span class="chip warn">提醒 ' + warns.length + '</span> ' : '') +
          (infos.length ? '<span class="chip">信息 ' + infos.length + '</span>' : '') +
        '</span>' +
      '</div>' +
      errors.slice(0, 8).map(function (t) { return line(t, 'err') }).join('') +
      warns.slice(0, 10).map(function (t) { return line(t, 'warn') }).join('') +
      infos.slice(0, 10).map(function (t) { return line(t, 'info') }).join('') +
      (errors.length + warns.length + infos.length > 28
        ? '<div class="mon-hint">还有 ' + (errors.length + warns.length + infos.length - 28) + ' 条，去问题页看全部</div>' : '') +
    '</div>'
  }

  function untouchedCard() {
    var top = currentTop() || {}
    var items = top.untouched || []
    if (!Array.isArray(items) || !items.length) return ''
    return '<div class="card mon-card-warn">' +
      '<div class="card-title">该催没催' +
        '<span class="mon-title-note"><span class="chip warn">' + items.length + ' 项</span></span></div>' +
      items.slice(0, 6).map(function (it) {
        var name = Array.isArray(it) ? txt(it[0]) : ''
        var why = Array.isArray(it) ? txt(it[1]) : txt(it)
        return '<div class="mon-line warn"><b>' + esc(name) + '</b>：' + esc(why) + '</div>'
      }).join('') +
    '</div>'
  }

  function sessionsCard() {
    var top = currentTop() || {}
    var sess = top.sessions || {}
    var list = Array.isArray(sess.sessions) ? sess.sessions : []
    var activeIds = {}
    ;(top.active_sessions || []).forEach(function (id) { activeIds[id] = true })
    var active = list.filter(function (s) { return s && activeIds[s.id] })
    var recent = list.filter(function (s) { return s && !activeIds[s.id] }).slice(0, 5)

    var body = ''
    if (sess.error) {
      body += '<div class="mon-line warn">读会话库失败：' + esc(sess.error) + '</div>'
    }
    if (active.length) {
      body += active.map(function (s) {
        return '<div class="mon-line">' +
          '<span class="chip ok">在跑</span> ' + esc(s.title || s.id) +
          '<span class="mon-dim"> · ' + esc(s.last_active || '') +
          (s.cwd ? ' · ' + esc(basename(s.cwd)) : '') + '</span>' +
        '</div>'
      }).join('')
    } else if (!sess.error) {
      body += '<div class="mon-hint">近半小时没有活跃会话在推进（这也是「停摆」判定的来源）。</div>'
    }
    if (recent.length) {
      body += '<div class="mon-divider"></div>' + recent.map(function (s) {
        return '<div class="mon-line dim">' + esc(s.title || s.id) +
          '<span class="mon-dim"> · ' + esc(s.last_active || '') +
          (s.minutes_ago != null ? '（' + fmtMin(s.minutes_ago) + '）' : '') + '</span></div>'
      }).join('')
    }
    if (!body) body = '<div class="mon-hint">没有会话记录。</div>'
    return '<div class="card"><div class="card-title">电脑端会话' +
      (active.length ? '<span class="mon-title-note"><span class="chip ok">' + active.length + ' 个在跑</span></span>' : '') +
      '</div>' + body + '</div>'
  }

  function countsCard(rep) {
    var c = rep.chain || {}
    var board = rep.board || {}
    var spec = Array.isArray(rep.asset_spec) ? rep.asset_spec : []
    var jobs = rep.jobs || {}
    var items = [
      ['提示词', Number(c.提示词 || 0)],
      ['音色', Number(c.音色 || 0)],
      ['分镜稿', Number(c.分镜稿 || 0)],
      ['待处理作业', Number(rep.pending_jobs || 0)],
      ['画布探针', board.checked ? (Number(board.count || 0) + ' 个非台账') : '没查'],
      ['资产图规格', spec.length ? spec.length + ' 张不符' : 'OK']
    ]
    var jobsRows = Object.keys(jobs).slice(0, 6).map(function (k) {
      var v = jobs[k] || {}
      var bits = Object.keys(v).map(function (kk) { return kk + ' ' + v[kk] })
      return '<div class="mon-line dim"><span class="mono">' + esc(k) + '</span>：' + esc(bits.join(' · ')) + '</div>'
    }).join('')
    var assetJobs = c.资产作业 && typeof c.资产作业 === 'object'
      ? Object.keys(c.资产作业).map(function (k) {
        var v = c.资产作业[k] || {}
        return k.replace('.json', '') + ' ' + Number(v.done || 0) + '/' + Number(v.total || 0)
      }).join(' · ')
      : ''
    return '<div class="card"><div class="card-title">计数与作业</div>' +
      '<div class="mon-grid">' + items.map(function (row) {
        return '<div class="mon-grid-item"><span class="mon-grid-k">' + row[0] + '</span><span class="mon-grid-v">' + esc(row[1]) + '</span></div>'
      }).join('') + '</div>' +
      (assetJobs ? '<div class="mon-line dim">资产作业：' + esc(assetJobs) + '</div>' : '') +
      (spec.length ? '<div class="mon-line warn">尺寸不对：' + esc(spec.slice(0, 4).join('；')) + '</div>' : '') +
      (jobsRows ? '<div class="mon-divider"></div>' + jobsRows : '') +
    '</div>'
  }

  function alignCard() {
    var top = currentTop() || {}
    var a = top.align
    if (!a) return ''
    var drift = a.drift || []
    var missing = a.missing || []
    var fresh = a.new_files || []
    var body =
      '<div class="mon-line dim">基准 ' + esc(a.base || '') + '</div>' +
      '<div class="mon-line dim">对齐时间 ' + esc(a.snapshot_aligned_at || '—') +
        ' · 比对 ' + (a.checked != null ? a.checked : '—') + ' 个文件</div>'
    if (!drift.length && !missing.length && !fresh.length) {
      body += '<div class="mon-line ok">版本一致，没有漂移</div>'
    } else {
      if (drift.length) body += '<div class="mon-line warn">漂移 ' + drift.length + ' 个：' + esc(drift.slice(0, 5).join('、')) + '</div>'
      if (missing.length) body += '<div class="mon-line err">缺失 ' + missing.length + ' 个：' + esc(missing.slice(0, 5).join('、')) + '</div>'
      if (fresh.length) body += '<div class="mon-line dim">新增 ' + fresh.length + ' 个：' + esc(fresh.slice(0, 5).join('、')) + '</div>'
    }
    return '<div class="card"><div class="card-title">技能版本对齐' +
      '<span class="mon-title-note"><span class="chip ' + (drift.length || missing.length ? 'warn' : 'ok') + '">' +
      esc(a.snapshot_version || '—') + '</span></span></div>' + body + '</div>'
  }

  // ---------------------------------------------------------------- 问题
  function issuesHTML() {
    if (S.judgeErr) return errHTML(S.judgeErr, 'retry-judge')
    var rep = currentRep()
    if (!rep) return skeletonCards()
    var acts = anomalies()
    var warns = auditWarnings()
    var paused = rep.watch === false || !!rep.user_stop

    var KINDS = ['action', 'later', 'history']
    var kindOf = function (it) { return KINDS.indexOf(it.kind) >= 0 ? it.kind : 'history' }
    var counts = {
      all: acts.length,
      action: acts.filter(function (i) { return kindOf(i) === 'action' }).length,
      later: acts.filter(function (i) { return kindOf(i) === 'later' }).length,
      history: acts.filter(function (i) { return kindOf(i) === 'history' }).length
    }
    var filters = [
      ['all', '全部', counts.all],
      ['action', '待处理', counts.action],
      ['later', '后续', counts.later],
      ['history', '历史 / 其他', counts.history]
    ]
    var chips = '<div class="mon-filters">' + filters.map(function (f) {
      return '<button class="mon-filter' + (S.filter === f[0] ? ' on' : '') + '" data-act="filter" data-filter="' + f[0] + '">' +
        f[1] + (f[2] ? ' ' + f[2] : '') + '</button>'
    }).join('') + '</div>'

    var list = S.filter === 'all' ? acts : acts.filter(function (i) { return kindOf(i) === S.filter })
    // 待处理排前面，然后后续，最后历史
    var order = { action: 0, later: 1, history: 2 }
    list = list.slice().sort(function (a, b) {
      var ka = order[kindOf(a)] == null ? 9 : order[kindOf(a)]
      var kb = order[kindOf(b)] == null ? 9 : order[kindOf(b)]
      if (ka !== kb) return ka - kb
      var pa = a.meta && a.meta.priority === 'p0' ? 0 : 1
      var pb = b.meta && b.meta.priority === 'p0' ? 0 : 1
      return pa - pb
    })

    var body = stateBanner(rep) + chips
    if (!list.length) {
      body += '<div class="card mon-emptybox"><div class="empty">' +
        (paused ? '监工不在跑，所以问题清单是空的' : (acts.length ? '这个分类下没有问题' : '没有异常')) +
        '</div>' + (paused ? '<div class="mon-hint">恢复监工后重新判定。</div>' : '') + '</div>'
    } else {
      body += list.map(function (it) { return issueCard(it) }).join('')
    }

    // 审计提醒是另一类记录，只在「全部」下列出，别混进待处理/历史筛选
    if (warns.length && !paused && S.filter === 'all') {
      body += '<div class="section-title">审计提醒</div>' +
        '<div class="mon-hint">来自 audit_run 的次级问题，跟上面可能重复；标已解决同样是 15 分钟内不催。</div>' +
        warns.map(function (it) { return issueCard(it, { sub: true }) }).join('')
    }

    // 暂停/停止的原因上面已经有横幅，info 里那两条别重复列
    var infos = (Array.isArray(rep.info) ? rep.info : []).filter(function (t) {
      return !/^(监工已暂停|用户已手动停止)/.test(txt(t))
    })
    if (infos.length) {
      body += '<div class="section-title">监工提示</div>' +
        '<div class="card">' + infos.slice(0, 12).map(function (t) {
          return '<div class="mon-line info">' + esc(t) + '</div>'
        }).join('') + '</div>'
    }
    return body
  }

  function issueCard(it, opts) {
    opts = opts || {}
    var km = opts.sub
      ? { label: '审计提醒', cls: '', hint: '来自 audit_run 的次级提醒' }
      : (KIND_META[it.kind] || { label: '其他记录', cls: '', hint: '这类只记录，不催办' })
    var m = it.meta || {}
    var tags = ['<span class="chip ' + km.cls + '">' + km.label + '</span>']
    if (m.priority === 'p0') tags.unshift('<span class="chip bad">P0</span>')
    if (m.auto_due) tags.push('<span class="chip warn">已到自动处理</span>')
    if (m.blocked_by === 'wb-running') tags.push('<span class="chip">会话在跑，排队</span>')
    if (m.forced) tags.push('<span class="chip acc">监工已接手</span>')
    if (m.user_touched) tags.push('<span class="chip">刚标过</span>')
    if (opts.sub) tags.push('<span class="chip">审计</span>')

    var metaBits = []
    if (m.age_seconds != null) metaBits.push('已挂 ' + fmtAge(m.age_seconds))
    if (m.first_seen) metaBits.push('首次 ' + fmtTs(m.first_seen))
    if (!it.meta && it.kind !== 'action') metaBits.push('不计入自动处理')

    var act = ''
    if (it.kind === 'action') {
      act = '<div class="mon-issue-acts">' +
        '<button class="btn mini primary" data-act="handle" data-issue="' + esc(it.id) + '">标为已解决</button>' +
        '<span class="mon-hint">只记一笔，不改项目文件</span>' +
      '</div>'
    } else {
      act = '<div class="mon-issue-acts"><span class="mon-hint">' + esc(km.hint) + '；只记录，不能一键解决</span></div>'
    }

    return '<div class="card mon-issue' + (m.priority === 'p0' ? ' mon-issue-p0' : '') + (opts.sub ? ' mon-issue-sub' : '') + '">' +
      '<div class="mon-issue-title">' + esc(it.title || '未命名问题') + '</div>' +
      '<div class="mon-issue-tags">' + tags.join('') + '<span class="chip mono">' + esc(it.id) + '</span></div>' +
      (it.detail ? '<div class="mon-issue-detail">' + esc(it.detail) + '</div>' : '') +
      (metaBits.length ? '<div class="mon-issue-meta">' + esc(metaBits.join(' · ')) + '</div>' : '') +
      act +
    '</div>'
  }

  // ---------------------------------------------------------------- 产出物
  function outputsHTML() {
    if (S.statusErr) return errHTML(S.statusErr, 'retry-status')
    if (!S.status) {
      if (S.statusLoading) {
        return '<div class="card"><div class="card-title">正在生成产出物索引…</div>' +
          '<div class="mon-hint">后端要跑一次 manju_status.py（约 0.1–1 秒）</div>' +
          '<div class="skeleton mon-skel-block"></div></div>'
      }
      return '<div class="card mon-emptybox"><div class="empty">还没加载产出物</div>' +
        '<div class="row"><button class="btn mini primary" data-act="retry-status">加载产出物</button></div></div>'
    }

    var st = S.status
    var sum = st.summary || {}
    var assets = sum.assets || {}
    var vg = sum.video_groups || {}
    // video_groups 是「state → 组数」的映射，格子里只给就绪组数，别把 state 枚举塞进去
    var vReady = 0
    ;['node_ready', 'generated', 'done'].forEach(function (k) { vReady += Number(vg[k] || 0) })
    var grid = [
      ['角色', assets.char || 0],
      ['道具', assets.prop || 0],
      ['场景', assets.scene || 0],
      ['状态', sum.states || 0],
      ['提示词', sum.prompts || 0],
      ['已核对', sum.checked || 0],
      ['图片', sum.images || 0],
      ['分镜稿', sum.storyboards || 0],
      ['视频就绪', vReady + ' 组'],
      ['资产问题', sum.asset_issues || 0],
      ['成片', sum.final_files || 0]
    ]

    var head = '<div class="card">' +
      '<div class="card-title">产出物总览<span class="mon-title-note">' + esc(S.statusMeta || '') + '</span></div>' +
      '<div class="mon-grid">' + grid.map(function (row) {
        return '<div class="mon-grid-item"><span class="mon-grid-k">' + row[0] + '</span><span class="mon-grid-v">' + esc(row[1]) + '</span></div>'
      }).join('') + '</div>' +
      '<div class="row mon-out-acts">' +
        '<button class="btn mini" data-act="retry-status">重新生成</button>' +
        '<span class="mon-hint">点「重新生成」现跑一次 manju_status.py 并写项目 _监控/status.json；平时按 60 秒缓存读，停留超过 5 分钟自动刷一次。</span>' +
      '</div>' +
    '</div>'

    var idx = '<div class="mon-idx">' + (st.sections || []).map(function (s) {
      return '<button data-act="jump" data-sec="' + esc(s.key) + '">' + esc(SEC_SHORT[s.key] || s.title) + '</button>'
    }).join('') + '</div>'

    var secs = (st.sections || []).map(function (s) { return sectionCard(s) }).join('')
    return head + '<div class="mon-idx-wrap">' + idx + '</div>' + secs
  }

  function sectionCard(sec) {
    var key = sec.key
    var data = sec.data || {}
    var open = S.fold[key] !== false
    var stat = sectionStat(key, data)
    return '<div class="card mon-sec" id="mon-sec-' + esc(key) + '">' +
      '<button class="mon-sec-hd" data-act="fold" data-sec="' + esc(key) + '">' +
        '<span class="mon-sec-title">' + esc(sec.title || key) + '</span>' +
        '<span class="mon-sec-stat">' + esc(stat) + '</span>' +
        '<span class="mon-caret">' + (open ? '▴' : '▾') + '</span>' +
      '</button>' +
      (open ? '<div class="mon-sec-body">' + sectionBody(key, data) + '</div>' : '') +
    '</div>'
  }

  function sectionStat(key, data) {
    if (key === 's1_prompts') {
      return (data.chars || []).length + ' 个角色 · ' + (data.storyboards || []).length + ' 集分镜'
    }
    if (key === 's2_char_assets' || key === 's3_prop_assets' || key === 's4_scene_assets') {
      var items = data.items || []
      var states = 0
      items.forEach(function (a) { states += (a.states || []).length })
      return items.length + ' 个资产 · ' + states + ' 个状态'
    }
    if (key === 's5_asset_issues') {
      return (data.issues || []).length + ' 条出图问题 · ' + (data.failed_jobs || []).length + ' 个失败作业'
    }
    if (key === 's6_video_outputs') {
      var eps = data.episodes || []
      var groups = 0
      eps.forEach(function (e) { (e.scenes || []).forEach(function (sc) { groups += (sc.jobs || []).length }) })
      return eps.length + ' 集 · ' + groups + ' 组'
    }
    if (key === 's7_video_issues') return (data.issues || []).length + ' 条'
    if (key === 's8_final_outputs') return (data.files || []).length + ' 个文件'
    return ''
  }

  function sectionBody(key, data) {
    if (key === 's1_prompts') return promptsBody(data)
    if (key === 's2_char_assets' || key === 's3_prop_assets' || key === 's4_scene_assets') return assetsBody(data, key)
    if (key === 's5_asset_issues') return assetIssuesBody(data)
    if (key === 's6_video_outputs') return videoBody(data)
    if (key === 's7_video_issues') return videoIssuesBody(data)
    if (key === 's8_final_outputs') return finalsBody(data)
    return '<div class="mon-hint">这个区没有专用渲染。</div>'
  }

  function promptsBody(data) {
    var chars = data.chars || []
    var storyboards = data.storyboards || []
    var body = ''
    if (!chars.length && !storyboards.length) return '<div class="empty">还没有提示词和分镜稿</div>'
    if (chars.length) {
      body += '<div class="mon-sub-title">角色提示词</div>' + chars.map(function (c) {
        var sts = c.states || []
        var checked = sts.filter(function (s) { return s && s.checked }).length
        return '<div class="mon-row">' +
          '<span class="mon-mono">' + esc(c.id) + '</span>' +
          '<span class="mon-row-name">' + esc(c.name || '') + '</span>' +
          (c.grade ? '<span class="chip">' + esc(c.grade) + '</span>' : '') +
          '<span class="mon-dim">' + sts.length + ' 状态 · 核对 ' + checked + '/' + sts.length + '</span>' +
        '</div>'
      }).join('')
    }
    if (storyboards.length) {
      body += '<div class="mon-sub-title">分镜稿（' + storyboards.length + ' 集）</div>' + storyboards.map(function (s) {
        var file = s.file ? absOf(s.file) : ''
        return '<div class="mon-row">' +
          '<span class="mon-mono">' + esc(s.ep || '') + '</span>' +
          '<span class="mon-dim">' + (s.segments || 0) + ' 段 · ' + (s.shots || 0) + ' 镜' +
            (s.size ? ' · ' + fmtSize(s.size) : '') + '</span>' +
          '<span class="mon-row-acts">' +
            (file ? '<button class="btn mini ghost" data-act="text" data-path="' + esc(file) + '" data-title="' + esc((s.ep || '') + ' 分镜稿') + '">分镜稿</button>' : '') +
          '</span>' +
        '</div>'
      }).join('')
    }
    var folders = data.folders || []
    if (folders.length) {
      body += '<div class="mon-folders">' + folders.map(function (f) {
        return '<span class="chip ' + (f.exists ? '' : 'warn') + '">' + esc(f.path) + (f.exists ? '' : ' 缺失') + '</span>'
      }).join('') + '</div>'
    }
    return body
  }

  function assetsBody(data, key) {
    var items = data.items || []
    if (!items.length) return '<div class="empty">还没有资产</div>'
    var html = items.map(function (a) { return assetCard(a, key) }).join('')
    if (key === 's4_scene_assets') {
      var space = items.filter(function (a) { return a.space_archive }).length
      html = '<div class="mon-hint">' + items.length + ' 个场景，' + space + ' 个有空间档案（01_总表/空间档案）</div>' + html
    }
    var folders = data.folders || []
    if (folders.length) {
      html += '<div class="mon-folders">' + folders.map(function (f) {
        return '<span class="chip ' + (f.exists ? '' : 'warn') + '">' + esc(f.path) + (f.exists ? '' : ' 缺失') + '</span>'
      }).join('') + '</div>'
    }
    return html
  }

  function countImages(st) {
    var imgs = st.images || {}
    var n = 0
    IMG_BUCKETS.forEach(function (b) { n += (imgs[b[0]] || []).length })
    return n
  }

  function assetCard(a, key) {
    var states = a.states || []
    var open = !!S.open[a.id]
    var imgN = 0
    states.forEach(function (st) { imgN += countImages(st) })
    var head = '<button class="mon-asset-hd" data-act="asset" data-sid="' + esc(a.id) + '">' +
      '<span class="mon-mono">' + esc(a.id) + '</span>' +
      '<span class="mon-row-name">' + esc(a.name || '') + '</span>' +
      (a.grade ? '<span class="chip">' + esc(a.grade) + '</span>' : '') +
      '<span class="mon-dim">' + states.length + ' 状态 · ' + imgN + ' 图</span>' +
      '<span class="mon-caret">' + (open ? '▴' : '▾') + '</span>' +
    '</button>'
    if (!open) return '<div class="mon-asset">' + head + '</div>'
    return '<div class="mon-asset open">' + head + '<div class="mon-asset-body">' +
      (states.length ? states.map(function (st) { return stateBlock(st, a) }).join('') : '<div class="empty">这个资产还没有状态</div>') +
    '</div></div>'
  }

  function stateBlock(st, asset) {
    var imgs = st.images || {}
    var checked = st.checked
    var verdict = st.verdict
    var vTag = checked
      ? (verdict === 'pass' ? '<span class="chip ok">核对通过</span>' : '<span class="chip warn">核对：' + esc(verdict || '有意见') + '</span>')
      : '<span class="chip">未核对</span>'
    var beats = (st.beats || []).map(function (b) { return '<span class="chip">' + esc(b) + '</span>' }).join('')
    var promptAbs = st.prompt ? absOf(st.prompt) : ''
    var buckets = IMG_BUCKETS.map(function (b) {
      var list = imgs[b[0]] || []
      if (!list.length) return ''
      return '<div class="mon-bucket">' +
        '<span class="mon-bucket-name">' + b[1] + ' ' + list.length + '</span>' +
        '<div class="mon-imgs">' + list.map(function (rel) {
          var abs = absOf(rel)
          return '<button class="mon-thumb" data-act="img" data-path="' + esc(abs) + '" data-name="' +
            esc((asset.id || '') + ' ' + (st.label || '') + ' · ' + b[1]) + '">' +
            '<img src="' + esc(thumbUrl(abs, 480)) + '" loading="lazy" decoding="async" alt="' + esc(st.sid) + '">' +
          '</button>'
        }).join('') + '</div>' +
      '</div>'
    }).join('')
    if (!buckets) buckets = '<div class="mon-hint">这个状态还没有图</div>'
    return '<div class="mon-state">' +
      '<div class="mon-state-hd">' +
        '<span class="mon-mono mono-em">' + esc(st.sid) + '</span>' +
        '<span class="mon-state-label">' + esc(st.label || '') + '</span>' +
        vTag + beats +
      '</div>' +
      (st.change ? '<div class="mon-line dim">变化：' + esc(st.change) + '</div>' : '') +
      '<div class="mon-state-acts">' +
        (promptAbs ? '<button class="btn mini ghost" data-act="text" data-path="' + esc(promptAbs) + '" data-title="' +
          esc((st.sid || '') + ' 提示词') + '">提示词</button>' : '<span class="mon-hint">没有提示词文件</span>') +
        (st.folder ? '<span class="mon-dim">' + esc(st.folder) + '</span>' : '') +
      '</div>' +
      buckets +
    '</div>'
  }

  function assetIssuesBody(data) {
    var issues = data.issues || []
    var failed = data.failed_jobs || []
    var html = ''
    if (!issues.length && !failed.length) html += '<div class="empty">没有资产阶段问题</div>'
    if (issues.length) {
      html += issues.map(function (it) {
        var level = txt(it.level)
        var cls = level === '重' || level === 'P0' ? 'bad' : (level === '中' || level === 'P1' ? 'warn' : '')
        return '<div class="mon-issue mon-issue-sub">' +
          '<div class="mon-issue-tags">' +
            (level ? '<span class="chip ' + cls + '">' + esc(level) + '</span>' : '') +
            '<span class="mon-mono">' + esc(it.sid || '') + '</span>' +
            (it.phase ? '<span class="chip">' + esc(it.phase) + '</span>' : '') +
          '</div>' +
          '<div class="mon-issue-detail">' + esc(it.issue || '') + '</div>' +
          (it.source ? '<div class="mon-issue-meta mono">' + esc(it.source) + '</div>' : '') +
        '</div>'
      }).join('')
    }
    if (failed.length) {
      html += '<div class="mon-sub-title">失败 / 跳过 / 过期作业</div>' + failed.map(function (j) {
        return '<div class="mon-issue mon-issue-sub">' +
          '<div class="mon-issue-tags">' +
            '<span class="chip bad">' + esc(j.state || 'failed') + '</span>' +
            '<span class="mon-mono">' + esc(j.sid || '') + '</span>' +
            (j.phase ? '<span class="chip">' + esc(j.phase) + '</span>' : '') +
          '</div>' +
          (j.error ? '<div class="mon-issue-detail">' + esc(j.error) + '</div>' : '') +
          (j.file ? '<div class="mon-issue-meta mono">' + esc(j.file) + '</div>' : '') +
        '</div>'
      }).join('')
    }
    if (data.trial_verdict && typeof data.trial_verdict === 'object' && Object.keys(data.trial_verdict).length) {
      html += '<div class="mon-sub-title">试跑结论</div>' +
        '<pre class="mon-pre">' + esc(JSON.stringify(data.trial_verdict, null, 1).slice(0, 2000)) + '</pre>'
    }
    return html
  }

  function videoBody(data) {
    var eps = data.episodes || []
    if (!eps.length) return '<div class="empty">还没有视频作业</div>'
    return eps.map(function (ep) {
      var open = !!S.openEp[ep.ep]
      var scenes = ep.scenes || []
      var files = ep.files || []
      var jobN = 0
      var stateN = {}
      scenes.forEach(function (sc) {
        (sc.jobs || []).forEach(function (j) {
          jobN++
          var k = txt(j.state || '未知')
          stateN[k] = (stateN[k] || 0) + 1
        })
      })
      var stateChips = Object.keys(stateN).map(function (k) {
        var map = VIDEO_STATES[k]
        return '<span class="chip ' + (map ? map[1] : '') + '">' + esc(map ? map[0] : k) + ' ' + stateN[k] + '</span>'
      }).join('')
      var body = ''
      if (open) {
        body += scenes.map(function (sc) {
          var jobs = sc.jobs || []
          return '<div class="mon-scene">' +
            '<div class="mon-sub-title">场 ' + esc(sc.scene) + ' · ' + jobs.length + ' 组</div>' +
            jobs.map(function (j, idx) { return jobRow(ep.ep, sc.scene, j, idx) }).join('') +
          '</div>'
        }).join('')
        if (files && files.length) {
          body += '<div class="mon-sub-title">本集成片文件</div>' + files.map(function (f) {
            return fileRow(f, null, ep.ep)
          }).join('')
        }
        if (!scenes.length && !(files && files.length)) body += '<div class="empty">这集没有作业记录</div>'
      }
      return '<div class="mon-ep">' +
        '<button class="mon-ep-hd" data-act="ep" data-ep="' + esc(ep.ep) + '">' +
          '<span class="mon-mono mono-em">' + esc(ep.ep) + '</span>' +
          '<span class="mon-dim">' + scenes.length + ' 段 · ' + jobN + ' 组' + (files.length ? ' · ' + files.length + ' 个文件' : '') + '</span>' +
          stateChips +
          '<span class="mon-caret">' + (open ? '▴' : '▾') + '</span>' +
        '</button>' +
        (open ? '<div class="mon-ep-body">' + body + '</div>' : '') +
      '</div>'
    }).join('')
  }

  function jobRow(ep, scene, j, idx) {
    var key = ep + '|' + scene + '|' + idx
    var map = VIDEO_STATES[txt(j.state)] || [txt(j.state || '未知'), '']
    var url = j.url || ''
    var playable = !!url
    var playing = S.playing === key
    return '<div class="mon-job">' +
      '<div class="mon-job-hd">' +
        '<span class="mon-row-name">' + esc(j.name || ('组 ' + (j.group != null ? j.group : idx + 1))) + '</span>' +
        '<span class="chip ' + map[1] + '">' + esc(map[0]) + '</span>' +
        '<span class="mon-dim">' + (j.dur ? esc(j.dur) + 's' : '') + (j.node ? ' · node ' + esc(txt(j.node).slice(0, 8)) : '') + '</span>' +
        (playable ? '<button class="btn mini ghost" data-act="play" data-key="' + esc(key) + '">' + (playing ? '收起' : '播放') + '</button>' : '') +
      '</div>' +
      (playing ? '<div class="mon-player"><video src="' + esc(videoSrc(url)) + '" controls autoplay playsinline preload="metadata"></video></div>' : '') +
    '</div>'
  }

  function videoIssuesBody(data) {
    var issues = data.issues || []
    if (!issues.length) return '<div class="empty">没有成片阶段问题</div>'
    return issues.map(function (it) {
      return '<div class="mon-issue mon-issue-sub">' +
        '<div class="mon-issue-tags">' +
          '<span class="chip ' + (it.ep ? 'acc' : '') + '">' + esc(it.ep || '未分集') + '</span>' +
          (it.group != null ? '<span class="chip">组 ' + esc(it.group) + '</span>' : '') +
          (it.sec != null ? '<span class="chip">' + esc(it.sec) + 's</span>' : '') +
        '</div>' +
        '<div class="mon-issue-detail">' + esc(it.issue || '') + '</div>' +
        (it.source ? '<div class="mon-issue-meta mono">' + esc(it.source) + '</div>' : '') +
      '</div>'
    }).join('')
  }

  function finalsBody(data) {
    var files = data.files || []
    if (!files.length) return '<div class="empty">还没有成片文件</div>'
    return files.map(function (f) { return fileRow(f.file, f, null) }).join('')
  }

  function fileRow(rel, meta, ep) {
    var abs = absOf(rel)
    var name = basename(rel)
    var isVideo = /\.(mp4|mov)$/i.test(name)
    return '<div class="mon-file">' +
      '<div class="mon-file-main">' +
        '<span class="mon-file-name">' + esc(name) + '</span>' +
        '<span class="mon-dim">' +
          (ep && !new RegExp(ep, 'i').test(name) ? esc(ep) + ' · ' : '') +
          (meta && meta.size ? fmtSize(meta.size) + ' · ' : '') +
          (meta && meta.mtime ? fmtTs(meta.mtime) : '') +
        '</span>' +
      '</div>' +
      '<span class="mon-row-acts">' +
        (isVideo ? '<button class="btn mini ghost" data-act="sheetvideo" data-path="' + esc(abs) + '" data-title="' + esc(name) + '">播放</button>' : '') +
        '<a class="btn mini ghost" href="' + esc(mediaUrl(abs)) + '" download target="_blank" rel="noopener">下载</a>' +
      '</span>' +
    '</div>'
  }

  // ---------------------------------------------------------------- 拍板
  function decisionsHTML() {
    var rep = currentRep()
    var pend = pendingDecisions()
    var gaps = gapIssues()
    var done = doneDecisions()
    var html = stateBanner(rep)

    html += '<div class="card mon-dec-head">' +
      '<div class="card-title">等你拍板<span class="mon-title-note">' +
        (pend.length + gaps.length ? '<span class="chip warn">' + (pend.length + gaps.length) + ' 条</span>' : '<span class="chip ok">清空</span>') +
      '</span></div>' +
      '<div class="mon-hint">数据来自项目 _jobs/决策记录.md 的「待用户授权 / 待拍板」行；点同意会在原行尾追加留痕，不会自己改方案。</div>' +
    '</div>'

    if (S.decisionsErr) {
      html += '<div class="card mon-errbox"><div class="mon-err">决策记录读取失败：' + esc(S.decisionsErr) + '</div>' +
        '<div class="row"><button class="btn mini" data-act="retry-decisions">重试</button></div></div>'
    }
    if (S.decisionsLoading && !S.decisions) html += skeletonCards()

    if (pend.length) {
      html += '<div class="section-title">决策记录（' + pend.length + ' 条待拍）</div>' +
        pend.map(decisionCard).join('')
    } else if (!S.decisionsLoading) {
      html += '<div class="card mon-emptybox">' +
        '<div class="empty"><b>没有待拍板事项</b><br>有问题会出现在这里。</div>' +
        '<div class="mon-hint">重出图、花积分、删节点这类操作只能在电脑端确认；手机端只做留痕：点「同意 / 跳过」会写回项目 _jobs/决策记录.md。</div>' +
        (S.decisions && S.decisions.exists === false ? '<div class="mon-hint">这个项目还没有 _jobs/决策记录.md。</div>' : '') +
      '</div>'
    }

    if (gaps.length) {
      html += '<div class="section-title">监工提出的待拍板（' + gaps.length + ' 条）</div>' +
        '<div class="mon-hint">这类要钱或要改提示词，手机端只做标记，真动手回电脑端。</div>' +
        gaps.map(function (it) { return issueCard(it) }).join('')
    }

    if (done.length) {
      html += '<div class="section-title">已处理（最近 ' + done.length + ' 条）</div>' +
        '<div class="card">' + done.slice(0, 10).map(function (d) {
          return '<div class="mon-dec-line">' +
            '<div class="mon-dim">' + esc(d.at || '') + '</div>' +
            '<div class="mon-dec-line-issue">' + esc(d.issue || '') + '</div>' +
            '<div class="mon-dim">已' + esc((/用户已跳过/.test(d.raw || '') ? '跳过' : '同意')) + '</div>' +
          '</div>'
        }).join('') + '</div>'
    }

    // 决策留痕里已经定下、不用手机端动手的行，列出来给他回看电脑端怎么拍的
    var settled = ((S.decisions && S.decisions.lines) || []).filter(function (d) {
      return d && !d.pending && !d.done
    })
    if (settled.length) {
      html += '<div class="section-title">最近决策留痕（' + settled.length + ' 条）</div>' +
        '<div class="card">' + settled.slice(0, 8).map(function (d) {
          return '<div class="mon-dec-line">' +
            '<div class="mon-dim">' + esc(d.at || '') + '</div>' +
            '<div class="mon-dec-line-issue">' + esc(d.issue || '') + '</div>' +
            '<div class="mon-dim">选定 ' + esc(d.choice || '—') + (d.scope ? ' · ' + esc(d.scope) : '') + '</div>' +
          '</div>'
        }).join('') + '</div>'
    }
    return html
  }

  function decisionCard(d) {
    return '<div class="card mon-dec">' +
      '<div class="mon-dec-hd"><span class="mon-dim">' + esc(d.at || '') + '</span>' +
        (d.choice ? '<span class="chip acc">建议 ' + esc(d.choice) + '</span>' : '') + '</div>' +
      '<div class="mon-dec-issue">' + esc(d.issue || '') + '</div>' +
      (d.options ? '<div class="mon-dec-opts">' + esc(d.options) + '</div>' : '') +
      (d.reason ? '<div class="mon-dec-reason">理由：' + esc(d.reason) + '</div>' : '') +
      (d.scope ? '<div class="mon-dec-scope">影响：' + esc(d.scope) + '</div>' : '') +
      '<div class="mon-hint" style="margin-top:6px">手机端只做留痕；真正下发执行在电脑端监工台点「同意」。</div>' +
      '<div class="row mon-dec-acts">' +
        '<button class="btn mini primary" data-act="decide" data-id="' + esc(d.id) + '" data-choice="agree">同意（仅留痕）</button>' +
        '<button class="btn mini ghost" data-act="decide" data-id="' + esc(d.id) + '" data-choice="skip">跳过（仅留痕）</button>' +
      '</div>' +
    '</div>'
  }

  // ---------------------------------------------------------------- 交互
  function onClick(ev) {
    var node = ev.target && ev.target.closest ? ev.target.closest('[data-act]') : null
    if (!node || !S.el || !S.el.contains(node)) return
    var act = node.getAttribute('data-act')
    if (act === 'tab') {
      S.tab = node.getAttribute('data-tab') || 'overview'
      renderTabs()
      renderBody()
      window.scrollTo(0, 0)
      if (S.tab === 'outputs' && !S.status && !S.statusLoading) loadStatus(false)
      if (S.tab === 'decisions' && !S.decisions && !S.decisionsLoading) loadDecisions()
      return
    }
    if (act === 'proj') { openPicker(); return }
    if (act === 'refresh') { doRefresh(); return }
    if (act === 'watch') { toggleWatch(); return }
    if (act === 'stop') { toggleStop(); return }
    if (act === 'retry-judge') { loadJudge(true); return }
    if (act === 'retry-status') { loadStatus(true); return }
    if (act === 'retry-decisions') { loadDecisions(); return }
    if (act === 'filter') {
      S.filter = node.getAttribute('data-filter') || 'all'
      renderBody()
      return
    }
    if (act === 'handle') { onHandle(node.getAttribute('data-issue')); return }
    if (act === 'decide') { onDecide(node.getAttribute('data-id'), node.getAttribute('data-choice')); return }
    if (act === 'jump') { jumpSection(node.getAttribute('data-sec')); return }
    if (act === 'fold') {
      var sec = node.getAttribute('data-sec')
      S.fold[sec] = S.fold[sec] === false
      renderBody()
      return
    }
    if (act === 'asset') {
      var sid = node.getAttribute('data-sid')
      S.open[sid] = !S.open[sid]
      renderBody()
      return
    }
    if (act === 'ep') {
      var ep = node.getAttribute('data-ep')
      S.openEp[ep] = !S.openEp[ep]
      renderBody()
      return
    }
    if (act === 'play') {
      var key = node.getAttribute('data-key')
      S.playing = S.playing === key ? '' : key
      renderBody()
      return
    }
    if (act === 'img') {
      openImage(node.getAttribute('data-path'), node.getAttribute('data-name'))
      return
    }
    if (act === 'text') {
      openText(node.getAttribute('data-path'), node.getAttribute('data-title'))
      return
    }
    if (act === 'sheetvideo') {
      openVideo(node.getAttribute('data-path'), node.getAttribute('data-title'))
      return
    }
  }

  function jumpSection(key) {
    var node = document.getElementById('mon-sec-' + key)
    if (!node) return
    if (S.fold[key] === false) { S.fold[key] = true; renderBody() }
    node = document.getElementById('mon-sec-' + key)
    if (!node) return
    if (node.scrollIntoView) node.scrollIntoView({ block: 'start', behavior: 'smooth' })
  }

  function doRefresh() {
    if (!S.project) {
      loadProjects(true).then(function () {
        var pick = pickDefaultProject()
        if (pick) selectProject(pick, { refresh: true })
        else render()
      })
      return
    }
    loadProjects(true).then(function () {
      // 项目列表刷新后把当前项目对象换成新的（阶段/监工标记可能变了）
      for (var i = 0; i < S.projects.length; i++) {
        if (samePath(S.projects[i].path, S.project.path)) { S.project = S.projects[i]; break }
      }
      renderProj()
      return Promise.all([loadJudge(true), loadDecisions()])
    }).then(function () {
      if (S.status) loadStatus(true)
    })
  }

  function toggleWatch() {
    if (!S.project) return
    var rep = currentRep()
    var paused = rep ? rep.watch === false : !!(S.project && S.project.watch === false)
    var target = paused
    return post('/api/monitor/watch', { path: S.project.path, enabled: target }).then(function (r) {
      if (r && r.ok === false) throw mkErr(r)
      S.project.watch = target
      toast(target ? '监工已恢复，正在重新判定' : '监工已暂停')
      return loadProjects(false).then(function () { return loadJudge(true) })
    }).catch(function (e) {
      toast('操作失败：' + errMsg(e))
    })
  }

  function toggleStop() {
    if (!S.project) return
    var rep = currentRep()
    var stopped = !!(rep && rep.user_stop)
    var ask = stopped ? null : confirmBox('标记手动停止？', '标了以后监工不判定、不催办这个项目；随时可以回来解除。')
    return Promise.resolve(ask).then(function (ok) {
      if (!ok) return
      return post('/api/monitor/stop', { path: S.project.path, stopped: !stopped }).then(function (r) {
        if (r && r.ok === false) throw mkErr(r)
        S.project.stop = !stopped
        toast(stopped ? '已解除停止' : '已标记手动停止')
        return loadProjects(false).then(function () { return loadJudge(true) })
      })
    }).catch(function (e) {
      toast('操作失败：' + errMsg(e))
    })
  }

  function onHandle(issueId) {
    if (!S.project || !issueId) return
    return confirmBox('标记为已解决？', '只记一笔：这条问题 15 分钟内不再自动催办，项目文件不动。').then(function (ok) {
      if (!ok) return
      return post('/api/monitor/issue', { path: S.project.path, issueId: issueId, action: 'handled' }).then(function (r) {
        if (r && r.ok === false) throw mkErr(r)
        toast('已标记，15 分钟内不再催办')
        return loadJudge(false)
      })
    }).catch(function (e) {
      toast('标记失败：' + errMsg(e))
    })
  }

  function onDecide(id, choice) {
    if (!S.project || !id) return
    var title = choice === 'agree' ? '同意这条？' : '跳过这条？'
    return confirmBox(title, '会在项目 _jobs/决策记录.md 原行尾追加结论留痕。').then(function (ok) {
      if (!ok) return
      return post('/api/monitor/decide', { path: S.project.path, id: id, choice: choice }).then(function (r) {
        if (r && r.ok === false) throw mkErr(r)
        toast(r && r.already ? '这条已经拍过了' : (choice === 'agree' ? '已同意' : '已跳过'))
        return Promise.all([loadDecisions(), loadJudge(false)])
      })
    }).catch(function (e) {
      toast('提交失败：' + errMsg(e))
    })
  }

  // ---------------------------------------------------------------- 项目选择弹层
  function openPicker() {
    var GY = S.GY
    if (!GY || typeof GY.sheet !== 'function') { toast('弹层组件没加载'); return }
    GY.sheet(
      '<div class="mon-pick">' +
        '<div class="mon-pick-hd"><span class="section-title">选择项目</span>' +
          '<button class="btn mini ghost" data-act="pick-refresh">重新扫描</button></div>' +
        '<input id="mon-pick-q" class="mon-search" type="search" placeholder="搜项目名 / 阶段" autocomplete="off">' +
        '<div id="mon-pick-list" class="mon-pick-list"></div>' +
      '</div>'
    )
    var sheet = document.getElementById('sheet')
    if (!sheet) return
    var list = sheet.querySelector('#mon-pick-list')
    var input = sheet.querySelector('#mon-pick-q')
    if (!list) return

    var draw = function () {
      var kw = (input && input.value ? input.value : '').trim().toLowerCase()
      var rows = S.projects.filter(function (p) {
        if (!kw) return true
        return (txt(p.title) + ' ' + txt(p.name) + ' ' + txt(p.stage)).toLowerCase().indexOf(kw) >= 0
      })
      if (!rows.length) {
        list.innerHTML = '<div class="empty">' + (S.projects.length ? '没有匹配的项目' : '没有扫到项目') + '</div>'
        return
      }
      list.innerHTML = rows.map(function (p) {
        var active = S.project && samePath(p.path, S.project.path)
        var flags = ''
        if (p.watch === false) flags += '<span class="chip warn">监工暂停</span>'
        if (p.stop) flags += '<span class="chip warn">已停手</span>'
        if (p.deskWatch === false) flags += '<span class="chip">电脑端暂停</span>'
        return '<button class="mon-pick-item' + (active ? ' on' : '') + '" data-pick="' + esc(p.path) + '">' +
          '<span class="mon-pick-name">' + esc(p.title || p.name) + (active ? ' <span class="mon-dim">当前</span>' : '') + '</span>' +
          '<span class="mon-pick-meta">' + esc([genreLabel(p.genre), styleLabel(p.style), txt(p.aspect), txt(p.stage)].filter(Boolean).join(' · ') || p.name) + '</span>' +
          (flags ? '<span class="mon-pick-flags">' + flags + '</span>' : '') +
        '</button>'
      }).join('')
    }

    list.addEventListener('click', function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest('[data-pick]') : null
      if (!btn) return
      var path = btn.getAttribute('data-pick')
      var hit = null
      for (var i = 0; i < S.projects.length; i++) {
        if (S.projects[i].path === path) { hit = S.projects[i]; break }
      }
      if (GY.closeSheet) GY.closeSheet()
      if (hit) selectProject(hit)
    })
    if (input) input.addEventListener('input', draw)

    var rbtn = sheet.querySelector('[data-act="pick-refresh"]')
    if (rbtn) {
      rbtn.addEventListener('click', function () {
        rbtn.disabled = true
        rbtn.textContent = '扫描中…'
        loadProjects(true).then(function () { draw() }).then(function () {
          rbtn.disabled = false
          rbtn.textContent = '重新扫描'
        })
      })
    }
    draw()
  }

  // 供 shell 顶层刷新按钮调用（可选）
  function refresh() { doRefresh() }

  window.Views = window.Views || {}
  window.Views.monitor = { mount: mount, destroy: destroy, refresh: refresh }
})()
