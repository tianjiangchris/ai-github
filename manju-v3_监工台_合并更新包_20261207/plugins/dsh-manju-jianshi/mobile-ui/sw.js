/* 监工台手机版 · Service Worker
   策略：
   - /api/* 一律走网络，不缓存（监工数据必须新鲜）
   - 页面与静态资源：网络优先，失败回落缓存（手机信号差时还能打开壳）
   - 版本号改了才会重装缓存 */
var VERSION = 'mjt-mobile-v4'
var SHELL = [
  '/',
  '/static/style.css',
  '/static/view-monitor.css',
  '/static/view-monitor.js',
  '/static/app.js',
  '/manifest.webmanifest',
  '/icon-192.png',
  '/icon-512.png',
  '/icon-maskable-512.png'
]

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(VERSION).then(function (cache) {
      return Promise.all(SHELL.map(function (url) {
        return cache.add(new Request(url, { cache: 'reload' })).catch(function () {})
      }))
    }).then(function () { return self.skipWaiting() })
  )
})

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k !== VERSION }).map(function (k) {
        return caches.delete(k)
      }))
    }).then(function () { return self.clients.claim() })
  )
})

self.addEventListener('fetch', function (event) {
  var req = event.request
  if (req.method !== 'GET') return
  var url = new URL(req.url)
  if (url.origin !== self.location.origin) return
  if (url.pathname.indexOf('/api/') === 0) return

  event.respondWith(
    fetch(req).then(function (res) {
      if (res && res.ok) {
        var copy = res.clone()
        caches.open(VERSION).then(function (cache) { cache.put(req, copy) }).catch(function () {})
      }
      return res
    }).catch(function () {
      return caches.match(req).then(function (hit) {
        if (hit) return hit
        if (req.mode === 'navigate') return caches.match('/')
        return new Response('离线了', { status: 503, headers: { 'content-type': 'text/plain; charset=utf-8' } })
      })
    })
  )
})
