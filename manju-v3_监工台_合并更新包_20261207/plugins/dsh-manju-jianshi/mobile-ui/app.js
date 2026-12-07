/* 监工台 · 手机版壳：一次配对、工具函数、看图/文本弹层、挂载监工页 */
(function () {
  'use strict'

  var $ = function (id) { return document.getElementById(id) }
  var toastTimer = null
  var mounted = false

  var GY = window.GY = { state: { user: null } }

  /* 主题：默认跟随系统；手动切过就记在 localStorage（gy.theme = light | dark）。
     与电脑端监工台 1.2.x 的浅色/深色是同一套语义色（style.css 里的 token）。 */
  var THEME_KEY = 'gy.theme'
  var systemDark = function () {
    try { return !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) } catch (e) { return true }
  }
  function effectiveTheme() {
    var saved = ''
    try { saved = localStorage.getItem(THEME_KEY) || '' } catch (e) { /* 隐私模式 */ }
    if (saved === 'light' || saved === 'dark') return saved
    return systemDark() ? 'dark' : 'light'
  }
  function applyTheme(mode) {
    var root = document.documentElement
    if (mode === 'light' || mode === 'dark') root.setAttribute('data-theme', mode)
    else root.removeAttribute('data-theme')
    var bg = mode === 'light' ? '#f4f6fb' : mode === 'dark' ? '#0b0d12' : ''
    try {
      var metas = document.querySelectorAll('meta[name="theme-color"]')
      for (var i = 0; i < metas.length; i++) {
        if (bg) metas[i].setAttribute('content', bg)
      }
    } catch (e) { /* 老浏览器 */ }
    var btn = document.getElementById('btn-theme')
    if (btn) {
      var dark = mode ? mode === 'dark' : systemDark()
      btn.textContent = dark ? '☀' : '☾'
      btn.title = dark ? '切到浅色' : '切到深色'
    }
  }
  function toggleTheme() {
    var next = effectiveTheme() === 'dark' ? 'light' : 'dark'
    try { localStorage.setItem(THEME_KEY, next) } catch (e) { /* 隐私模式 */ }
    applyTheme(next)
  }
  applyTheme(effectiveTheme())
  try {
    if (window.matchMedia) {
      var mq = window.matchMedia('(prefers-color-scheme: dark)')
      var onScheme = function () {
        var saved = ''
        try { saved = localStorage.getItem(THEME_KEY) || '' } catch (e) { /* 隐私模式 */ }
        if (!saved) applyTheme(systemDark() ? 'dark' : 'light')
      }
      if (mq.addEventListener) mq.addEventListener('change', onScheme)
      else if (mq.addListener) mq.addListener(onScheme)
    }
  } catch (e) { /* 不支持就算了 */ }
  ;(function () {
    var btn = document.getElementById('btn-theme')
    if (btn) btn.addEventListener('click', toggleTheme)
  })()

  GY.esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
    })
  }

  function errorData(res, data) {
    var err = new Error((data && data.error) || ('请求失败 HTTP ' + res.status))
    err.status = res.status
    err.data = data
    return err
  }

  GY.api = function (path, opts) {
    opts = opts || {}
    var init = {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers: Object.assign({}, opts.headers || {})
    }
    if (opts.body !== undefined) {
      init.body = JSON.stringify(opts.body)
      init.headers['content-type'] = 'application/json'
    }
    return fetch(path, init).then(function (res) {
      var ct = res.headers.get('content-type') || ''
      var isJson = ct.indexOf('json') >= 0
      return (isJson ? res.json().catch(function () { return null }) : res.text()).then(function (data) {
        if (res.status === 401) {
          showLogin()
          throw errorData(res, data)
        }
        if (!res.ok) throw errorData(res, data)
        return data
      })
    })
  }

  GY.post = function (path, body) {
    return GY.api(path, { method: 'POST', body: body || {} })
  }

  GY.mediaUrl = function (absPath) {
    return '/api/monitor/media?path=' + encodeURIComponent(absPath)
  }

  // 缩略图：服务端按 w 缩，失败会回落原图；手机上别直接拉 2K 原图
  GY.thumbUrl = function (absPath, width) {
    if (!absPath) return ''
    return '/api/monitor/media?path=' + encodeURIComponent(absPath) + (width ? '&w=' + width : '')
  }

  GY.toast = function (msg, bad) {
    var el = $('toast')
    if (!el) return
    el.textContent = msg
    el.className = 'toast' + (bad ? ' bad' : '')
    clearTimeout(toastTimer)
    toastTimer = setTimeout(function () { el.className = 'toast hidden' }, bad ? 3200 : 2000)
  }

  GY.fmtTime = function (ts) {
    if (ts == null || ts === '') return ''
    var n = typeof ts === 'number' ? (ts > 1e12 ? ts : ts * 1000) : Date.parse(String(ts).replace(' ', 'T'))
    if (!isFinite(n)) return String(ts)
    var d = new Date(n)
    var diff = (Date.now() - n) / 1000
    if (diff >= 0 && diff < 60) return '刚刚'
    if (diff >= 0 && diff < 3600) return Math.floor(diff / 60) + ' 分钟前'
    if (diff >= 0 && diff < 86400) return Math.floor(diff / 3600) + ' 小时前'
    var pad = function (x) { return (x < 10 ? '0' : '') + x }
    return (d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes())
  }

  GY.fmtSize = function (bytes) {
    var n = Number(bytes || 0)
    if (!n) return '0 B'
    if (n < 1024) return n + ' B'
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB'
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB'
    return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB'
  }

  function closeOverlay() {
    $('overlay').classList.add('hidden')
    $('sheet').classList.add('hidden')
    $('sheet').innerHTML = ''
  }

  GY.sheet = function (html) {
    $('sheet').innerHTML = '<div class="sheet-handle"></div>' + html
    $('sheet').classList.remove('hidden')
    $('overlay').classList.remove('hidden')
  }
  GY.closeSheet = closeOverlay
  $('overlay').addEventListener('click', closeOverlay)

  GY.confirm = function (title, text) {
    return new Promise(function (resolve) {
      GY.sheet(
        '<h3>' + GY.esc(title) + '</h3>' +
        '<p class="sub small">' + GY.esc(text || '') + '</p>' +
        '<div class="sheet-actions">' +
        '<button class="btn ghost" data-act="no">取消</button>' +
        '<button class="btn primary" data-act="yes">确定</button></div>'
      )
      $('sheet').onclick = function (ev) {
        var btn = ev.target && ev.target.closest ? ev.target.closest('[data-act]') : null
        if (!btn) return
        closeOverlay()
        resolve(btn.getAttribute('data-act') === 'yes')
      }
    })
  }

  // 看图：先给 1600 宽的预览（~100KB），要看细节再点「原图」拉全尺寸
  var VIEWER_PREVIEW_W = 1600
  var viewerState = { path: '', full: false }

  function closeViewer() {
    var viewer = $('viewer')
    viewer.classList.add('hidden')
    viewer.classList.remove('loading', 'failed')
    $('viewer-img').removeAttribute('src')
    viewerState.path = ''
    viewerState.full = false
  }

  function loadViewerSrc(src, full) {
    var viewer = $('viewer')
    var img = $('viewer-img')
    viewerState.full = Boolean(full)
    viewer.classList.remove('failed')
    viewer.classList.add('loading')
    img.onload = function () { viewer.classList.remove('loading') }
    img.onerror = function () { viewer.classList.remove('loading'); viewer.classList.add('failed') }
    img.src = src
  }

  GY.openImage = function (absPath, name) {
    if (!absPath) return
    viewerState.path = absPath
    $('viewer-name').textContent = name || absPath
    $('viewer').classList.remove('hidden')
    loadViewerSrc(GY.thumbUrl(absPath, VIEWER_PREVIEW_W), false)
  }

  $('viewer-close').addEventListener('click', closeViewer)
  $('viewer').addEventListener('click', function (ev) {
    var stage = $('viewer-stage')
    if (ev.target === $('viewer') || (stage && ev.target === stage)) closeViewer()
  })
  ;(function () {
    var fullBtn = $('viewer-full')
    if (fullBtn) {
      fullBtn.addEventListener('click', function (ev) {
        ev.stopPropagation()
        if (!viewerState.path || viewerState.full) return
        loadViewerSrc(GY.mediaUrl(viewerState.path), true)
      })
    }
    var retry = $('viewer-retry')
    if (retry) {
      retry.addEventListener('click', function (ev) {
        ev.stopPropagation()
        if (!viewerState.path) return
        loadViewerSrc(
          viewerState.full ? GY.mediaUrl(viewerState.path) : GY.thumbUrl(viewerState.path, VIEWER_PREVIEW_W),
          viewerState.full
        )
      })
    }
  })()

  GY.openText = function (absPath, title) {
    GY.sheet('<h3>' + GY.esc(title || '文本') + '</h3><div class="skeleton"></div>')
    GY.api('/api/monitor/text?path=' + encodeURIComponent(absPath)).then(function (d) {
      if (!d || !d.ok) throw new Error((d && d.error) || '读取失败')
      $('sheet').innerHTML = '<div class="sheet-handle"></div>' +
        '<div class="mon-sheet-hd"><span class="section-title">' + GY.esc(title || d.path || '文本') + '</span>' +
        '<span class="row"><button class="btn mini" id="sheet-copy" type="button">复制全文</button>' +
        '<button class="btn mini ghost" id="sheet-close" type="button">关闭</button></span></div>' +
        '<div class="text-view mono">' + GY.esc(d.text) + '</div>'
      var copyBtn = $('sheet-copy')
      if (copyBtn) {
        copyBtn.addEventListener('click', function () {
          var text = d.text || ''
          var done = function () { copyBtn.textContent = '已复制'; setTimeout(function () { copyBtn.textContent = '复制全文' }, 1500) }
          var fail = function () { GY.toast('复制失败：浏览器没给剪贴板权限，长按选文字复制', true) }
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done).catch(function () {
              if (!legacyCopy(text)) fail(); else done()
            })
          } else if (legacyCopy(text)) done()
          else fail()
        })
      }
      var closeBtn = $('sheet-close')
      if (closeBtn) closeBtn.addEventListener('click', closeOverlay)
    }).catch(function (e) {
      GY.toast(e.message || '读取失败', true)
      closeOverlay()
    })
  }

  function legacyCopy(text) {
    try {
      var area = document.createElement('textarea')
      area.value = text
      area.setAttribute('readonly', 'readonly')
      area.style.position = 'fixed'
      area.style.left = '-9999px'
      document.body.appendChild(area)
      area.select()
      var ok = document.execCommand('copy')
      document.body.removeChild(area)
      return ok
    } catch (e) { return false }
  }

  function showLogin() {
    var app = $('app')
    app.classList.add('hidden')
    $('login').classList.remove('hidden')
    try { if (mounted && window.Views && window.Views.monitor) window.Views.monitor.destroy() } catch (e) {}
    mounted = false
  }

  function showApp() {
    $('login').classList.add('hidden')
    $('app').classList.remove('hidden')
  }

  function mountMonitor() {
    if (mounted || !window.Views || !window.Views.monitor) return
    showApp()
    window.Views.monitor.mount($('view'), GY)
    mounted = true
  }

  function boot() {
    GY.api('/api/auth').then(function () {
      mountMonitor()
    }).catch(function (e) {
      if (e && e.status === 401) return
      showLogin()
      var err = $('login-err')
      if (err) err.textContent = (e && e.message) || '连接失败'
    })
  }

  $('login-form').addEventListener('submit', function (ev) {
    ev.preventDefault()
    var input = $('pair-code')
    var code = (input.value || '').trim()
    var errEl = $('login-err')
    var btn = ev.target.querySelector('button')
    errEl.textContent = ''
    if (!/^\d{6}$/.test(code)) { errEl.textContent = '请输入 6 位数字连接码'; return }
    btn.disabled = true
    btn.textContent = '连接中…'
    GY.post('/api/pair', { code: code }).then(function () {
      input.value = ''
      mountMonitor()
    }).catch(function (e) {
      errEl.textContent = (e && e.message) || '配对失败'
    }).then(function () {
      btn.disabled = false
      btn.textContent = '连接'
    })
  })

  $('btn-refresh').addEventListener('click', function () {
    if (window.Views && window.Views.monitor && typeof window.Views.monitor.refresh === 'function') {
      window.Views.monitor.refresh()
    } else {
      location.reload()
    }
  })

  boot()

  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(function () {})
  }
})()
