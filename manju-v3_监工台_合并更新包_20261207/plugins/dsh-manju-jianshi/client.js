/**
 * dsh-manju-jianshi — Client 半（侧边栏「监工台」）。
 *
 * 只回答三个问题：
 *   1. 现在有没有在正常运转
 *   2. 刚才有没有出问题
 *   3. 出了问题是怎么解决的
 *
 * 产出物阅览（照搬超级工作台「一键成片」排版）收在「产出物」页里，不占主界面。
 * 状态页的「等你拍板」：_jobs/决策记录.md 里 选定=B 且带授权提示的行单独列出，
 *   同意＝下发执行并留痕，跳过＝只留痕；写回走 @local/dsh-manju-monitor 的 /text（写前自动备份）。
 * 数据：监工 = /api/manju-jianshi；产出物 = /api/manju-monitor（已有插件提供）。
 */
window.__ModuleLoader__.load({
  id: '@local/dsh-manju-jianshi',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useState, useEffect, useRef, useCallback } = React

    const PANEL_ID = 'manju-jianshi'
    const JAPI = '/api/manju-jianshi'
    const MJ_API = '/api/manju-monitor'

    /** 注册时把 apply 的 ctx 交给面板（组件本身不接收 ctx）。 */
    const PLUGIN_CTX = { ctx: null }

    function getService(ctx, name) {
      try {
        return ctx?.get?.(name) ?? undefined
      } catch {
        return undefined
      }
    }

    /** 把主槽切回本插件面板：开新会话（connectWorkspace / startSession）会把界面带到对话，派完活要切回来。 */
    function focusPanel() {
      try {
        const layout = getService(PLUGIN_CTX.ctx, 'layout')
        if (layout && typeof layout.selectPanel === 'function') layout.selectPanel(PANEL_ID)
      } catch {}
    }

    function currentSessionId(ctx) {
      try {
        const value = getService(ctx, 'uiSession')?.current?.getSnapshot?.()
        const key = value?.key
        return key ? String(key) : ''
      } catch {
        return ''
      }
    }

    /** 把指令写进指定会话的 prompt 通道（等价于用户在那个会话发了一条）。 */
    async function promptSession(ctx, text, targetId) {
      const sessions = getService(ctx, 'sessions')
      if (!sessions) throw new Error('sessions 服务还没注册')
      if (typeof sessions.using !== 'function') throw new Error('sessions 没有 using()')
      if (!targetId) throw new Error('没有目标会话')
      await sessions.using(String(targetId), { source: 'manju-jianshi' }, async (reference) => {
        const session = reference?.binding?.session
        if (!session || typeof session.prompt !== 'function') throw new Error('会话里没有 prompt 通道')
        const result = await session.prompt([{ type: 'text', text }], 'queue')
        if (result && result.ok === false) throw new Error(result?.error?.message ?? 'prompt 被拒')
      })
      return { ok: true, id: String(targetId) }
    }

    function currentWorkspaceId(ctx) {
      try {
        const current = currentSessionId(ctx)
        if (!current) return ''
        const snapshot = getService(ctx, 'workspaces')?.list?.getSnapshot?.()
        const items = Array.isArray(snapshot?.items) ? snapshot.items : []
        const hit = items.find((item) => Array.isArray(item?.sessionIds) && item.sessionIds.includes(current))
        return hit?.workspaceId ? String(hit.workspaceId) : ''
      } catch {
        return ''
      }
    }

    function waitForSessionChange(ctx, previousId, timeoutMs) {
      return new Promise((resolve) => {
        const deadline = Date.now() + (timeoutMs ?? 4000)
        const tick = () => {
          const now = currentSessionId(ctx)
          if (now && now !== previousId) { resolve(now); return }
          if (Date.now() >= deadline) { resolve(''); return }
          setTimeout(tick, 80)
        }
        tick()
      })
    }

    /** 开一个新会话（只开不跳），返回 { id, reasons }。 */
    async function openNewSession(ctx) {
      const reasons = []
      const uiWorkspace = getService(ctx, 'uiWorkspace')
      if (uiWorkspace && typeof uiWorkspace.connectWorkspace === 'function') {
        const workspaceId = currentWorkspaceId(ctx)
        if (workspaceId) {
          try {
            const id = await uiWorkspace.connectWorkspace(workspaceId)
            if (id) { focusPanel(); return { id: String(id), reasons } }
            reasons.push('connectWorkspace 没给会话 id')
          } catch (error) {
            reasons.push('connectWorkspace 失败：' + String(error?.message ?? error))
          }
        } else {
          reasons.push('没定位到当前工作区')
        }
      } else {
        reasons.push('uiWorkspace 不可用')
      }
      if (uiWorkspace && typeof uiWorkspace.startSession === 'function') {
        const previous = currentSessionId(ctx)
        try {
          uiWorkspace.startSession()
          const id = await waitForSessionChange(ctx, previous, 5000)
          if (id) { focusPanel(); return { id, reasons } }
          reasons.push('startSession 之后没等到新会话')
        } catch (error) {
          reasons.push('startSession 失败：' + String(error?.message ?? error))
        }
      } else {
        reasons.push('uiWorkspace.startSession 不可用')
      }
      return { id: '', reasons }
    }

    /** 开新会话并投指令；返回 { ok, sessionId, reasons }。 */
    /** 连开多个新会话：connectWorkspace 可能复用同一个空白会话，这里逐个开并去重，重复就重试/兜底 startSession。 */
    async function launchManyInNewSessions(ctx, texts) {
      const results = []
      const used = new Set()
      for (const text of texts) {
        if (!ctx) { results.push({ ok: false, sessionId: '', reasons: ['插件 ctx 未就绪（重启 DSH 后再试）'] }); continue }
        let opened = null
        for (let attempt = 0; attempt < 3; attempt += 1) {
          const candidate = await openNewSession(ctx)
          if (!candidate.id) { opened = candidate; break }
          if (!used.has(candidate.id)) { opened = candidate; break }
          // 又拿到同一个会话：等一下再试，仍重复就用 startSession 强制新建
          if (attempt === 2) {
            try {
              const uiWorkspace = getService(ctx, 'uiWorkspace')
              if (uiWorkspace && typeof uiWorkspace.startSession === 'function') {
                const previous = currentSessionId(ctx)
                uiWorkspace.startSession()
                const id = await waitForSessionChange(ctx, previous, 6000)
                if (id && !used.has(id)) opened = { id, reasons: ['startSession 兜底'] }
              }
            } catch {}
          } else {
            await new Promise((resolve) => setTimeout(resolve, 600))
          }
        }
        if (!opened || !opened.id) { results.push({ ok: false, sessionId: '', reasons: (opened && opened.reasons) || ['开不出新会话'] }); continue }
        used.add(opened.id)
        try {
          await promptSession(ctx, text, opened.id)
          results.push({ ok: true, sessionId: opened.id, reasons: opened.reasons })
        } catch (error) {
          results.push({ ok: false, sessionId: opened.id, reasons: ['指令发送失败：' + String(error?.message ?? error)] })
        }
      }
      focusPanel()
      return results
    }

    async function launchInNewSession(ctx, text) {
      if (!ctx) return { ok: false, sessionId: '', reasons: ['插件 ctx 未就绪（重启 DSH 后再试）'] }
      const opened = await openNewSession(ctx)
      if (!opened.id) return { ok: false, sessionId: '', reasons: opened.reasons }
      try {
        await promptSession(ctx, text, opened.id)
        focusPanel()
        return { ok: true, sessionId: opened.id, reasons: opened.reasons }
      } catch (error) {
        return { ok: false, sessionId: opened.id, reasons: ['指令发送失败：' + String(error?.message ?? error)] }
      }
    }


    const CSS = `
.sd-root{display:flex;flex-direction:column;height:100%;min-height:0;overflow:hidden;color:var(--dsw-alias-label-primary,inherit);
  font-size:13px;background:var(--dsw-alias-bg-layer-1,var(--dsw-alias-bg-base,transparent))}
.sd-head{display:flex;align-items:center;gap:8px;padding:8px 12px;border-bottom:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.18));flex-wrap:wrap}
.sd-head h1{font-size:14px;font-weight:650;margin:0;letter-spacing:.2px}
.sd-grow{flex:1;min-width:0}
.sd-sub{font-size:11.5px;opacity:.55;white-space:normal;overflow:hidden;text-overflow:ellipsis}
.sd-body{flex:1;min-height:0;overflow:auto;padding:14px 14px 30px}
.sd-btn{border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.28));background:transparent;color:inherit;border-radius:7px;
  padding:4px 9px;font-size:12px;cursor:pointer;line-height:1.35;white-space:nowrap}
.sd-btn:hover{background:color-mix(in srgb,currentColor 7%,transparent)}
.sd-btn:disabled{opacity:.4;cursor:default}
.sd-btn.primary{background:color-mix(in srgb,currentColor 12%,transparent);font-weight:600}
.sd-btn.on{background:color-mix(in srgb,currentColor 10%,transparent)}
.sd-btn-xs{padding:2px 7px;font-size:11.5px}
.sd-select{width:100%;box-sizing:border-box;border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.28));
  background:color-mix(in srgb,currentColor 3%,transparent);color:inherit;border-radius:8px;padding:6px 8px;font-size:12px;
  font-family:inherit;line-height:1.5;outline:none;min-width:0}
.sd-select option{color:#111;background:#fff}
.sd-split{display:flex;gap:14px;align-items:flex-start;min-width:0}
.sd-side{flex:0 0 190px;position:sticky;top:0;max-height:calc(100vh - 120px);overflow:auto;padding-right:8px;
  border-right:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.14))}
.sd-detail{flex:1 1 auto;min-width:0;max-width:980px}
.sd-group{margin:8px 0 3px;font-size:10.5px;font-weight:650;opacity:.5;letter-spacing:.4px}
.sd-group:first-child{margin-top:0}
.sd-item{display:block;width:100%;text-align:left;border:0;background:transparent;color:inherit;padding:5px 7px;
  border-radius:7px;cursor:pointer;font-size:12.5px;line-height:1.45;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sd-item:hover{background:color-mix(in srgb,currentColor 7%,transparent)}
.sd-item.on{background:color-mix(in srgb,currentColor 11%,transparent);font-weight:600}
.sd-card{border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.2));border-radius:12px;padding:14px 15px;margin-bottom:16px;min-width:0}
.sd-card-sep{border-top:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.18));margin:16px 0}
.sd-mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.sd-chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.24));
  border-radius:999px;padding:1px 8px;font-size:10.5px;opacity:.85;margin:0 4px 4px 0}
.sd-chip.warn{border-color:color-mix(in srgb,#e5484d 45%,transparent);color:#e5484d;opacity:1}
.sd-chiprow{display:flex;gap:4px;flex-wrap:wrap;margin:6px 0}
.sd-empty{opacity:.5;font-size:12px;padding:10px 0}
.sd-err{color:#e5484d;font-size:12px;padding:4px 0;white-space:pre-wrap;word-break:break-word}
.sd-toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:99;max-width:72vw;
  background:color-mix(in srgb,#1b1d23 92%,transparent);color:#fff;border-radius:9px;padding:7px 12px;font-size:12.5px;
  line-height:1.5;box-shadow:0 6px 24px rgba(0,0,0,.28)}
.sd-toast.warn{background:#8a5a12}
.sd-toast.err{background:#9d2b2f}
/* ---- 大状态卡 ---- */
.st-hero{border-radius:14px;padding:16px 18px;margin:0 0 14px;border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.22))}
.st-hero.ok{border-color:color-mix(in srgb,#2f9e44 45%,transparent);background:color-mix(in srgb,#2f9e44 6%,transparent)}
.st-hero.warn{border-color:color-mix(in srgb,#c98a1b 45%,transparent);background:color-mix(in srgb,#c98a1b 7%,transparent)}
.st-hero.bad{border-color:color-mix(in srgb,#e5484d 45%,transparent);background:color-mix(in srgb,#e5484d 7%,transparent)}
.st-hero-title{font-size:18px;font-weight:700;display:flex;align-items:center;gap:9px;margin:0 0 6px}
.st-hero-sub{font-size:12.5px;opacity:.72;line-height:1.6}
.st-dot{width:10px;height:10px;border-radius:50%;flex:0 0 auto}
.st-dot.ok{background:#2f9e44}.st-dot.warn{background:#c98a1b}.st-dot.bad{background:#e5484d}
/* ---- 一键成片（漫剧监控） ---- */
.mj-side{flex:0 0 200px}
.mj-side .sd-select{font-size:12px;padding:5px 7px}
.mj-sidefoot{display:flex;flex-direction:column;gap:6px;margin-top:12px;padding-top:10px;
  border-top:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.14))}
.mj-detail{max-width:1000px}
.mj-h{display:flex;align-items:center;gap:8px;font-size:13.5px;margin:18px 0 9px;opacity:.9;font-weight:650}
.mj-h:first-child{margin-top:0}
.mj-h::before{content:'';flex:0 0 auto;width:3px;height:14px;border-radius:2px;
  background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 80%,transparent)}
.mj-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:10px;align-items:start}
.mj-card{border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.22));border-radius:10px;margin-bottom:10px;
  background:color-mix(in srgb,currentColor 2%,transparent);min-width:0}
.mj-head{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:8px 10px;cursor:pointer;user-select:none}
.mj-caret{font-size:10px;opacity:.55;width:10px;flex:0 0 auto}
.mj-head b{font-size:12.5px;font-weight:650}
.mj-body{padding:0 10px 10px;border-top:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.14))}
.mj-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;padding:6px 0;
  border-bottom:1px dashed var(--dsw-alias-border-l1,rgba(127,127,127,.14))}
.mj-row:last-child{border-bottom:0}
.mj-mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;opacity:.75;word-break:break-all}
.mj-badge{font-size:10.5px;border-radius:999px;padding:1px 7px;border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.28));
  white-space:nowrap;opacity:.9}
.mj-badge.ok{color:#2f9e44;border-color:color-mix(in srgb,#2f9e44 45%,transparent)}
.mj-badge.warn{color:#c98a1b;border-color:color-mix(in srgb,#c98a1b 45%,transparent)}
.mj-badge.bad{color:#e5484d;border-color:color-mix(in srgb,#e5484d 45%,transparent)}
.mj-badge.info{opacity:.65}
.mj-fig{display:inline-block;margin:7px 7px 0 0;width:136px;vertical-align:top;cursor:zoom-in;
  border-radius:5px;outline:none}
.mj-fig img{width:136px;height:76px;object-fit:cover;border-radius:5px;border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.2));
  background:#000;display:block;transition:border-color .15s ease,box-shadow .15s ease}
.mj-fig:hover img,.mj-fig:focus-visible img{border-color:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 60%,transparent);
  box-shadow:0 0 0 2px color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 24%,transparent)}
.mj-fig figcaption{font-size:10px;opacity:.5;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
/* ---- 大图查看（点缩略图弹出） ---- */
.mj-lb{position:fixed;inset:0;z-index:120;display:flex;align-items:center;justify-content:center;padding:26px;
  background:rgba(8,9,12,.8);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
.mj-lb-inner{position:relative;display:flex;flex-direction:column;align-items:center;gap:8px;
  max-width:94vw;max-height:92vh}
.mj-lb-img{max-width:90vw;max-height:82vh;object-fit:contain;border-radius:10px;background:#0a0b0e;
  border:1px solid rgba(255,255,255,.18);box-shadow:0 24px 70px rgba(0,0,0,.6)}
.mj-lb-cap{color:#fff;opacity:.72;font-size:12px;line-height:1.5;max-width:90vw;text-align:center;word-break:break-all}
.mj-lb-close{position:absolute;top:-14px;right:-14px;width:30px;height:30px;border-radius:50%;
  border:1px solid rgba(255,255,255,.28);background:rgba(20,22,28,.92);color:#fff;font-size:16px;line-height:1;
  cursor:pointer;display:grid;place-items:center;padding:0}
.mj-lb-close:hover{background:rgba(44,48,58,.96)}
.mj-actions{display:flex;gap:5px;flex-wrap:wrap;align-items:center}
.mj-video{width:100%;max-height:250px;background:#000;border-radius:6px;margin-top:7px;display:block}
.mj-vfile{font-size:10.5px;opacity:.5;word-break:break-all;margin-top:4px}
.mj-issue{padding:7px 0;border-bottom:1px dashed var(--dsw-alias-border-l1,rgba(127,127,127,.14));font-size:12px;line-height:1.6}
.mj-issue:last-child{border-bottom:0}
.mj-ep{font-size:14px;font-weight:650;margin:18px 0 4px}
.mj-scene{font-size:12px;opacity:.6;margin:9px 0 6px}
/* ---- 产出物索引条（监工台顶部导航） ---- */
.mj-nav{position:sticky;top:0;z-index:6;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px;
  padding:8px;margin:0 0 16px;border-radius:14px;
  border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.24));
  background:
    linear-gradient(180deg,color-mix(in srgb,currentColor 6%,transparent),transparent 62%),
    color-mix(in srgb,var(--dsw-alias-bg-layer-1,rgba(22,24,30,.74)) 88%,transparent);
  backdrop-filter:blur(12px) saturate(1.15);-webkit-backdrop-filter:blur(12px) saturate(1.15);
  box-shadow:0 10px 28px rgba(0,0,0,.22),inset 0 1px 0 color-mix(in srgb,currentColor 9%,transparent)}
.sd-wide .mj-nav{grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;padding:10px}
.mj-tab{display:flex;align-items:center;gap:8px;min-width:0;min-height:38px;padding:7px 10px;border-radius:10px;cursor:pointer;
  border:1px solid transparent;background:color-mix(in srgb,currentColor 4%,transparent);
  color:var(--dsw-alias-label-secondary,inherit);font:inherit;font-size:12.5px;line-height:1.3;text-align:left;
  transition:background .16s ease,border-color .16s ease,transform .16s ease,box-shadow .16s ease}
.mj-tab:hover{background:color-mix(in srgb,currentColor 9%,transparent);transform:translateY(-1px);
  border-color:color-mix(in srgb,currentColor 16%,transparent)}
.mj-tab:focus-visible{outline:2px solid color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 65%,transparent);outline-offset:1px}
.mj-tab.on{font-weight:650;color:var(--dsw-alias-label-primary,inherit);
  border-color:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 55%,transparent);
  background:linear-gradient(135deg,
    color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 30%,transparent),
    color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 12%,transparent));
  box-shadow:0 5px 18px color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 28%,transparent)}
.mj-tab-num{flex:0 0 auto;width:20px;height:20px;border-radius:7px;display:grid;place-items:center;
  font-size:11px;font-weight:700;font-variant-numeric:tabular-nums;
  background:color-mix(in srgb,currentColor 10%,transparent);
  border:1px solid color-mix(in srgb,currentColor 16%,transparent)}
.mj-tab.on .mj-tab-num{background:var(--dsw-alias-brand-primary,#3b82f6);border-color:transparent;color:#fff;
  box-shadow:0 2px 8px color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 45%,transparent)}
.mj-tab-label{flex:1 1 auto;min-width:0;white-space:normal;overflow-wrap:anywhere;display:-webkit-box;
  -webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.mj-tab-count{flex:0 0 auto;font-size:10.5px;font-weight:650;line-height:16px;padding:0 6px;border-radius:999px;
  border:1px solid color-mix(in srgb,currentColor 22%,transparent);opacity:.9}
.mj-tab-count.warn{color:var(--dsw-alias-state-warn-primary,#c98a1b);
  border-color:color-mix(in srgb,var(--dsw-alias-state-warn-primary,#c98a1b) 50%,transparent);
  background:color-mix(in srgb,var(--dsw-alias-state-warn-primary,#c98a1b) 12%,transparent)}
.mj-tab-count.bad{color:var(--dsw-alias-state-error-primary,#e5484d);
  border-color:color-mix(in srgb,var(--dsw-alias-state-error-primary,#e5484d) 50%,transparent);
  background:color-mix(in srgb,var(--dsw-alias-state-error-primary,#e5484d) 12%,transparent)}
.mj-tab-count.ok{color:var(--dsw-alias-state-success-primary,#2f9e44);
  border-color:color-mix(in srgb,var(--dsw-alias-state-success-primary,#2f9e44) 45%,transparent);opacity:.7}
.sd-wide .mj-tab{padding:9px 12px;font-size:13px}
.sd-wide .mj-tab-num{width:22px;height:22px;font-size:11.5px}
.st-list{display:flex;flex-direction:column;gap:6px}
.st-line{display:flex;gap:7px;align-items:flex-start;font-size:12px;line-height:1.55}
.st-line .tag{flex:0 0 auto;font-size:10px;border-radius:999px;padding:0 6px;margin-top:2px;
  border:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.3));opacity:.85}
.st-line .tag.bad{color:#e5484d;border-color:color-mix(in srgb,#e5484d 45%,transparent)}
.st-line .tag.warn{color:#c98a1b;border-color:color-mix(in srgb,#c98a1b 45%,transparent)}
.st-line .tag.ok{color:#2f9e44;border-color:color-mix(in srgb,#2f9e44 45%,transparent)}
/* ---- 等你拍板（需用户授权的待办） ---- */
.auth{border:1px solid color-mix(in srgb,var(--dsw-alias-state-warn-primary,#c98a1b) 42%,transparent);
  border-radius:12px;padding:12px 14px;margin:0 0 14px;
  background:
    linear-gradient(180deg,color-mix(in srgb,var(--dsw-alias-state-warn-primary,#c98a1b) 10%,transparent),transparent 72%),
    color-mix(in srgb,var(--dsw-alias-bg-layer-1,rgba(22,24,30,.62)) 76%,transparent)}
.auth-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 3px}
.auth-head b{font-size:13.5px;font-weight:650}
.auth-sub{font-size:11.5px;opacity:.6;margin:0 0 8px;line-height:1.55}
.auth-item{padding:10px 0;border-top:1px dashed var(--dsw-alias-border-l1,rgba(127,127,127,.24))}
.auth-item:first-of-type{border-top:0;padding-top:2px}
.auth-issue{font-size:12.5px;line-height:1.62;word-break:break-word}
.auth-issue b{font-weight:650}
.auth-meta{font-size:11px;opacity:.62;line-height:1.55;margin-top:3px;word-break:break-word}
.auth-actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px}
.auth-yes{border:1px solid color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 62%,transparent);
  background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 20%,transparent);color:inherit;
  border-radius:8px;padding:4px 13px;font-size:12px;font-weight:650;cursor:pointer;font-family:inherit}
.auth-yes:hover{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 30%,transparent)}
.auth-no{border:1px solid var(--dsw-alias-border-l2,rgba(127,127,127,.32));background:transparent;color:inherit;
  border-radius:8px;padding:4px 13px;font-size:12px;cursor:pointer;font-family:inherit}
.auth-no:hover{background:color-mix(in srgb,currentColor 7%,transparent)}
.auth-yes:disabled,.auth-no:disabled{opacity:.45;cursor:default}
.auth-state{font-size:11.5px;opacity:.72}
.auth-state.ok{color:var(--dsw-alias-state-success-primary,#2f9e44);opacity:1}
.auth-state.bad{color:var(--dsw-alias-state-error-primary,#e5484d);opacity:1}
.auth-log{margin-top:10px;padding-top:8px;border-top:1px solid var(--dsw-alias-border-l1,rgba(127,127,127,.18))}
.auth-log-row{display:flex;gap:7px;align-items:flex-start;font-size:11.5px;line-height:1.5;padding:2px 0;opacity:.82}
.auth-log-row .tag{flex:0 0 auto;font-size:10px;border-radius:999px;padding:0 6px;margin-top:1px;
  border:1px solid currentColor;opacity:.9}
.auth-log-row .tag.ok{color:var(--dsw-alias-state-success-primary,#2f9e44)}
.auth-log-row .tag.bad{color:var(--dsw-alias-state-error-primary,#e5484d)}
.auth-log-row .tag.skip{color:var(--dsw-alias-label-secondary,inherit)}
.sd-wide .sd-body{padding:22px 32px 36px;font-size:13.5px}
.sd-wide .sd-detail,.sd-wide .mj-detail{max-width:1120px;width:100%;margin:0 auto}
.sd-wide .sd-split{justify-content:center;align-items:flex-start}
.sd-wide .sd-side{flex-basis:220px}
.sd-wide .mj-grid{grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:14px}
.sd-wide .mj-fig{width:164px}
.sd-wide .mj-fig img{width:164px;height:92px}
.sd-wide .mj-h{font-size:14px}
/* ================= UED v1.1：语义色 · 对比度 · 信息层级 ================= */
.sd-root{
  --mj-ok:#3fae5a;--mj-warn:#d8962b;--mj-bad:#e5484d;
  /* 2026-12-04：面板基色取 DSH 主题 token（--dsw-alias-*）。旧版用 --dsh-* 名称，
     这一版 DSH 里不存在，浅色主题下会落到写死的深灰，黑底压黑字。 */
  --mj-bg:var(--dsw-alias-bg-overlay,var(--dsh-panel-bg,#fff));
  --mj-bg-soft:var(--dsw-alias-bg-layer-1,var(--dsh-panel-bg,#fff));
  --mj-text:var(--dsw-alias-label-primary,var(--dsh-text,inherit));
  --mj-text-2:var(--dsw-alias-label-secondary,var(--dsh-text,inherit));
  --mj-line:var(--dsw-alias-border-l1,var(--dsh-border,rgba(127,127,127,.2)));
  --mj-surface:color-mix(in srgb,currentColor 2.6%,transparent);
  --mj-surface-strong:color-mix(in srgb,currentColor 5%,transparent);
}
.sd-root{color:var(--mj-text)}
.sd-sub{opacity:.62;line-height:1.55}
.sd-btn{min-height:28px;display:inline-flex;align-items:center;justify-content:center;gap:5px;padding:0 10px;border-radius:8px;transition:background .14s ease,border-color .14s ease,opacity .14s ease}
.sd-btn:hover{background:color-mix(in srgb,currentColor 8%,transparent)}
.sd-btn.primary{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 18%,transparent);border-color:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 45%,transparent);font-weight:650}
.sd-btn.primary:hover{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 26%,transparent)}
.sd-btn.ghost{border-color:transparent;background:transparent;opacity:.8}
.sd-btn.ghost:hover{opacity:1;background:color-mix(in srgb,currentColor 8%,transparent)}
.sd-btn.ghost.on{opacity:1;border-color:color-mix(in srgb,var(--mj-warn) 45%,transparent);color:var(--mj-warn)}
.sd-btn:focus-visible{outline:2px solid color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 70%,transparent);outline-offset:2px}
.sd-head{position:sticky;top:0;z-index:8;background:color-mix(in srgb,var(--mj-bg) 90%,transparent);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px)}
.sd-head h1{font-size:14.5px;letter-spacing:.3px}
/* 分段控件（视图切换）：加粗底板 + 品牌色激活，一眼能认出是切换器 */
.seg{display:inline-flex;padding:3px;border-radius:10px;background:color-mix(in srgb,currentColor 8%,transparent);
  border:1px solid color-mix(in srgb,currentColor 24%,transparent);
  box-shadow:inset 0 1px 0 color-mix(in srgb,currentColor 8%,transparent)}
.seg button{border:0;background:transparent;color:inherit;font:inherit;font-size:12.5px;font-weight:600;
  padding:5px 18px;border-radius:8px;cursor:pointer;opacity:.7;transition:background .15s ease,color .15s ease}
.seg button:hover{opacity:1;background:color-mix(in srgb,currentColor 6%,transparent)}
.seg button.on{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 16%,transparent);
  color:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 76%,currentColor);opacity:1;
  font-weight:700;box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 40%,transparent)}
.seg button:focus-visible{outline:2px solid color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 70%,transparent);outline-offset:1px}
/* 首页 ⇄ 监工台：首页顶栏只留这一颗按钮；进监工台后它改叫「首页」，视图切换条才展开 */
.sd-homebtn{font-size:16px;font-weight:700;letter-spacing:.6px;min-height:34px;padding:0 16px;border-radius:10px}
.sd-head .sd-homebtn{background:color-mix(in srgb,currentColor 7%,transparent);
  border-color:color-mix(in srgb,currentColor 20%,transparent)}
.sd-head .sd-homebtn:hover{background:color-mix(in srgb,currentColor 12%,transparent);border-color:color-mix(in srgb,currentColor 28%,transparent)}
@keyframes segExpand{from{opacity:0;transform:translateX(-10px)}to{opacity:1;transform:none}}
.seg.seg-enter{animation:segExpand .18s ease-out both}
/* 命令条：主操作左、状态开关右 */
.cmdbar{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:0 0 10px}
.cmdbar .grow{flex:1 1 auto}
.cmdbar .sep{width:1px;height:16px;background:var(--mj-line);margin:0 3px}
/* 大状态卡：左色条 + 结论 + 元信息 */
.st-hero{position:relative;overflow:hidden;padding:16px 18px 15px 20px;border-radius:14px}
.st-hero::before{content:'';position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--mj-info,var(--mj-line))}
.st-hero.ok::before{background:var(--mj-ok)}
.st-hero.warn::before{background:var(--mj-warn)}
.st-hero.bad::before{background:var(--mj-bad)}
.st-hero-title{font-size:17px;line-height:1.35;margin-bottom:4px}
.st-hero-meta{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:8px;font-size:11.5px;opacity:.62}
.st-hero-meta .dot{opacity:.5}
/* 三栏状态区：主次 2:1，卡片限高内部滚动 */
.st-grid{display:grid;grid-template-columns:1.15fr 1.25fr 1fr;gap:12px;align-items:start;margin-top:2px}
.st-grid .mj-card{display:flex;flex-direction:column;margin-bottom:0;max-height:360px;border-radius:12px;background:var(--mj-surface)}
.st-grid .mj-head{position:sticky;top:0;z-index:1;background:color-mix(in srgb,var(--mj-bg-soft) 86%,transparent);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);border-bottom:1px solid var(--mj-line);padding:8px 11px}
.st-grid .mj-body{overflow:auto;padding:4px 11px 10px;flex:1 1 auto}
@media (max-width:1080px){.st-grid{grid-template-columns:1fr 1fr}.st-grid .lane-solved{grid-column:1 / -1}}
@media (max-width:760px){.st-grid{grid-template-columns:1fr}}
/* 行与条目 */
.st-line{font-size:12px;line-height:1.6;gap:6px}
.st-line .tag{line-height:16px;font-size:10px}
.st-line .sd-sub{opacity:.6}
.issue-title{font-weight:650}
.issue-detail{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;opacity:.62;font-size:11.5px;margin-top:1px}
.st-line.clamp .sd-sub{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
details.solved-more{margin-top:2px}
details.solved-more summary{cursor:pointer;font-size:11.5px;opacity:.6}
/* chips：降噪 */
.sd-chiprow{margin-top:9px;gap:5px}
.sd-chip{font-size:10.5px;padding:1px 9px;opacity:.9;margin:0}
.sd-chip.warn{color:var(--mj-warn);border-color:color-mix(in srgb,var(--mj-warn) 45%,transparent)}
/* 空态 */
.sd-empty{border:1px dashed var(--mj-line);border-radius:10px;padding:14px;text-align:center;font-size:12px;opacity:.6}
/* 刷新/判定中的旋转图标 */
.sd-split.mj-edit-active{justify-content:flex-start}
.mj-edit-active .sd-detail{max-width:none;width:100%;margin:0;flex:1 1 auto}
.mj-edit-active .sd-body{padding:6px 10px 12px}
@keyframes mjspin{to{transform:rotate(360deg)}}
.spin{display:inline-block;animation:mjspin .9s linear infinite}
/* 项目选择器（自定义下拉，带监工状态点） */
.pp{position:relative;width:100%}
.pp-btn{display:flex;align-items:center;gap:8px;width:100%;min-height:32px;padding:6px 10px;
  border:1px solid color-mix(in srgb,currentColor 24%,transparent);border-radius:9px;
  background:var(--mj-surface-strong);color:inherit;font:inherit;font-size:12.5px;cursor:pointer;text-align:left}
.pp-btn:hover{background:color-mix(in srgb,currentColor 9%,transparent)}
.pp-label{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pp-caret{opacity:.6;font-size:10px;flex:0 0 auto}
.pp-menu{position:absolute;z-index:30;top:calc(100% + 4px);left:0;right:0;max-height:320px;overflow:auto;padding:4px;
  border-radius:10px;background:#fff;color:#0f1115;
  border:1px solid color-mix(in srgb,currentColor 24%,transparent);box-shadow:0 14px 40px rgba(0,0,0,.35)}
body[data-ds-dark-theme] .pp-menu{background:#1b1f27;color:#eceef4}
.pp-item{display:flex;align-items:center;gap:8px;width:100%;padding:6px 8px;border:0;background:transparent;
  color:inherit;font:inherit;font-size:12.5px;text-align:left;border-radius:7px;cursor:pointer}
.pp-item:hover{background:color-mix(in srgb,currentColor 9%,transparent)}
.pp-item.on{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 22%,transparent)}
.pp-name{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pp-state{font-size:10.5px;white-space:nowrap;flex:0 0 auto}
.pp-state.ok{color:var(--mj-ok)}
.pp-state.warn{color:var(--mj-warn)}
.pp-state.bad{color:var(--mj-bad)}
.pp-dot{width:7px;height:7px;border-radius:50%;flex:0 0 auto;background:color-mix(in srgb,currentColor 35%,transparent)}
.pp-dot.ok{background:var(--mj-ok)}
.pp-dot.warn{background:var(--mj-warn)}
.pp-dot.bad{background:var(--mj-bad)}
/* 出图问题卡：图 + 问题文字并排 */
.issue-body{display:flex;gap:10px;align-items:flex-start;padding:6px 0 2px}
.issue-thumb{width:150px;height:84px;object-fit:cover;border-radius:6px;border:1px solid var(--mj-line);background:#000;flex:0 0 auto}
.issue-text{flex:1 1 auto;min-width:0;font-size:12px;line-height:1.6}
/* 流程进度：时间轴 + 当前步放大卡 */
.axis{margin:0 0 14px;border:1px solid var(--mj-line);border-radius:14px;padding:14px 16px 16px;background:var(--mj-surface)}
.axis-head{display:flex;align-items:baseline;gap:12px;margin-bottom:14px;flex-wrap:wrap}
.axis-head b{font-size:13px}
.axis-track{position:relative;display:flex;gap:10px;overflow-x:auto;padding:4px 2px 6px}
.axis-node{position:relative;z-index:1;flex:0 0 auto;display:flex;flex-direction:column;align-items:flex-start;
  min-width:92px;padding-right:14px}
.axis-node:not(:last-child)::after{content:'';position:absolute;left:12px;right:-14px;top:12px;height:2px;
  background:color-mix(in srgb,currentColor 26%,transparent);border-radius:1px;z-index:0}
.axis-node.done:not(:last-child)::after{background:var(--mj-ok);opacity:.65}
.axis-node.current:not(:last-child)::after{background:color-mix(in srgb,var(--mj-warn) 55%,transparent)}
.axis-node.current{min-width:92px}
.axis-node.current .axis-mini-name{color:var(--mj-warn);font-weight:650;opacity:1}
.axis-node.current .axis-mini-num{color:var(--mj-warn);opacity:.8}
.axis-dot{width:12px;height:12px;border-radius:50%;margin:7px 0 8px;background:color-mix(in srgb,currentColor 20%,transparent);
  border:1px solid color-mix(in srgb,currentColor 42%,transparent);box-sizing:border-box}
.axis-node.done .axis-dot{background:var(--mj-ok);border-color:var(--mj-ok)}
.axis-node.current .axis-dot{background:var(--mj-warn);border-color:var(--mj-warn);
  box-shadow:0 0 0 4px color-mix(in srgb,var(--mj-warn) 20%,transparent)}
.axis-mini{display:flex;flex-direction:column;gap:2px}
.axis-mini-name{font-size:11px;opacity:.5;white-space:nowrap}
.axis-mini-num{font-size:10.5px;opacity:.4;white-space:nowrap}
.axis-node.done .axis-mini-name{opacity:.75}
.axis-node.done .axis-mini-num{opacity:.55}
.axis-node.off{opacity:.30}
.axis-node.off:not(:last-child)::after{opacity:.18}
.axis-node.off .axis-dot{border-style:dashed}
.axis-current{display:flex;flex-direction:column;gap:6px;margin:0 0 14px;padding:10px 12px;border-radius:12px;
  border:1px solid color-mix(in srgb,var(--mj-warn) 45%,transparent);
  background:color-mix(in srgb,var(--mj-warn) 9%,transparent);box-shadow:0 8px 24px rgba(0,0,0,.22)}
.axis-current-head{display:flex;align-items:center;justify-content:space-between;gap:10px}
.axis-current-overall{display:flex;align-items:center;gap:6px;flex:0 0 auto}
.axis-current-overall-bar{display:block;width:64px;height:4px;border-radius:2px;
  background:color-mix(in srgb,currentColor 16%,transparent);overflow:hidden}
.axis-current-overall-bar i{display:block;height:100%;border-radius:2px;background:var(--mj-ok)}
.axis-current-overall-text{font-size:10.5px;opacity:.65;white-space:nowrap}
.axis-current-title{font-size:13.5px;font-weight:700}
.axis-current-nums{font-size:11.5px;opacity:.82}
.axis-bar{height:6px;border-radius:3px;background:color-mix(in srgb,currentColor 14%,transparent);overflow:hidden}
.axis-bar i{display:block;height:100%;border-radius:3px;background:var(--mj-warn)}
.axis-current-eta{font-size:11px;opacity:.72}
.axis-track{cursor:grab;scrollbar-width:thin;scrollbar-color:color-mix(in srgb,currentColor 32%,transparent) transparent}
.axis-track:active{cursor:grabbing}
.axis-track::-webkit-scrollbar{height:10px}
.axis-track::-webkit-scrollbar-track{background:color-mix(in srgb,currentColor 6%,transparent);border-radius:6px}
.axis-track::-webkit-scrollbar-thumb{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 45%,transparent);
  border-radius:6px;border:2px solid transparent;background-clip:content-box}
.axis-track::-webkit-scrollbar-thumb:hover{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 72%,transparent);
  background-clip:content-box}
/* 提示词小窗 */
/* 提示词小窗 + 手机版配对弹窗：实心白框（浅色）/ 实心深底（深色），不再取半透明面板色。
   2026-12-04 用户反馈：弹窗透出后面的流程进度，要「一个干干净净的白框」。
   用 light-dark() 跟随 DSH 的 color-scheme；不支持的旧内核落到前面的 #fff 兜底。 */
.prompt-mask{position:fixed;inset:0;z-index:60;background:rgba(0,0,0,.42);display:flex;align-items:center;justify-content:center;padding:24px}
.prompt-modal{width:min(780px,92vw);max-height:82vh;display:flex;flex-direction:column;border-radius:14px;
  background:#fff;
  background:light-dark(#fff,#1b1f27);
  color:#0f1115;
  color:light-dark(#0f1115,#eceef4);
  border:1px solid rgba(16,18,24,.12);
  border-color:light-dark(rgba(16,18,24,.12),rgba(255,255,255,.16));
  box-shadow:0 24px 70px rgba(0,0,0,.35)}
/* DSH 主题权威开关：body[data-ds-dark-theme]（theme-presenter.js）。优先于上面的 light-dark。 */
body[data-ds-dark-theme] .prompt-modal{background:#1b1f27;color:#eceef4;border-color:rgba(255,255,255,.16)}
.prompt-modal-head{display:flex;align-items:center;gap:10px;padding:12px 16px;
  border-bottom:1px solid rgba(16,18,24,.08);border-bottom-color:light-dark(rgba(16,18,24,.08),rgba(255,255,255,.12));flex-wrap:wrap}
body[data-ds-dark-theme] .prompt-modal-head{border-bottom-color:rgba(255,255,255,.12)}
.prompt-modal-head b{font-size:13.5px}
.prompt-modal-head .sd-sub{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.prompt-modal-body{margin:0;padding:14px 16px;overflow:auto;font-size:12px;line-height:1.7;white-space:pre-wrap;
  word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
/* 手机版弹窗 */
.mobile-body{padding:14px 16px 18px;display:flex;flex-direction:column;gap:10px;overflow:auto;min-height:0}
.mobile-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.mobile-label{font-size:11px;color:#667085;color:light-dark(#667085,#9aa4b2);width:62px;flex:0 0 auto;white-space:nowrap}
body[data-ds-dark-theme] .mobile-label{color:#9aa4b2}
.mobile-value{flex:1 1 auto;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;word-break:break-all}
.mobile-code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:22px;letter-spacing:6px;color:var(--mj-warn)}
/* ================= 2026-11-27：去黑条 · 玻璃化 · 项目列表 ================= */
.sd-root{background:transparent}
.sd-head{position:relative;top:auto;background:transparent;backdrop-filter:none;-webkit-backdrop-filter:none;
  border-bottom:0;padding:10px 16px 4px;text-shadow:0 1px 10px color-mix(in srgb,currentColor 30%,transparent)}
.sd-head h1{font-size:16px;font-weight:700;letter-spacing:.4px}
.sd-head .sd-btn{background:color-mix(in srgb,currentColor 6%,transparent);border-color:color-mix(in srgb,currentColor 18%,transparent);
  backdrop-filter:blur(10px) saturate(1.15);-webkit-backdrop-filter:blur(10px) saturate(1.15)}
.sd-head .sd-btn:hover{background:color-mix(in srgb,currentColor 11%,transparent)}
/* 2026-12-04 用户反馈：固定黑底压在浅色背景上是一条灰黑条。
   分段控件改成自适应淡彩玻璃：底色取当前文字色（跟随深浅主题），再叠背景模糊，
   放在白底上几乎透明、放在深色/图片背景上自动跟着变暗变亮，不再出现固定色块。 */
.seg{background:color-mix(in srgb,currentColor 6%,transparent);border-color:color-mix(in srgb,currentColor 16%,transparent);
  backdrop-filter:blur(14px) saturate(1.2);-webkit-backdrop-filter:blur(14px) saturate(1.2);text-shadow:none;
  box-shadow:inset 0 1px 0 color-mix(in srgb,currentColor 6%,transparent)}
.sd-body{padding:8px 16px 26px}
.sd-side{flex:0 0 272px;max-height:calc(100vh - 108px);top:6px;padding:10px 9px;
  border:1px solid color-mix(in srgb,currentColor 12%,transparent);border-right:1px solid color-mix(in srgb,currentColor 12%,transparent);
  border-radius:14px;background:color-mix(in srgb,currentColor 5%,transparent);
  backdrop-filter:blur(14px) saturate(1.15);-webkit-backdrop-filter:blur(14px) saturate(1.15);
  box-shadow:0 8px 24px color-mix(in srgb,#000 8%,transparent)}
.sd-wide .sd-side{flex-basis:288px}
.proj-head{display:flex;align-items:center;gap:8px;justify-content:space-between;margin-bottom:4px}
.proj-toggle{display:flex;align-items:center;gap:6px;width:100%;padding:2px 2px 4px;border:0;background:transparent;
  color:inherit;font:inherit;cursor:pointer;opacity:.85}
.proj-toggle:hover{opacity:1}
.proj-toggle-label{font-size:10.5px;font-weight:650;letter-spacing:.4px}
.proj-caret{margin-left:auto;font-size:10px;opacity:.6}
.proj-current{display:flex;align-items:center;gap:7px;padding:7px 8px;border-radius:8px;
  background:color-mix(in srgb,currentColor 5%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,currentColor 10%,transparent)}
.projlist{display:flex;flex-direction:column;gap:2px;max-height:calc(100vh - 262px);overflow:auto;padding-right:2px}
.proj-item{display:flex;align-items:center;gap:7px;width:100%;padding:7px 8px;border:0;border-radius:8px;
  background:transparent;color:inherit;font:inherit;font-size:12.5px;line-height:1.35;text-align:left;cursor:pointer}
.proj-item:hover{background:color-mix(in srgb,currentColor 7%,transparent)}
.proj-item.on{background:color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 14%,transparent);
  box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--dsw-alias-brand-primary,#3b82f6) 34%,transparent)}
.proj-name{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.proj-state{flex:0 0 auto;font-size:10.5px;white-space:nowrap}
.proj-state.ok{color:color-mix(in srgb,#2f9e44 78%,currentColor)}
.proj-state.warn{color:color-mix(in srgb,#c07c14 78%,currentColor)}
.proj-state.bad{color:color-mix(in srgb,#e5484d 80%,currentColor)}
.st-hero{background:color-mix(in srgb,currentColor 4%,transparent);
  backdrop-filter:blur(14px) saturate(1.15);-webkit-backdrop-filter:blur(14px) saturate(1.15);
  border-color:color-mix(in srgb,currentColor 14%,transparent)}
.st-grid .mj-card{background:color-mix(in srgb,currentColor 4%,transparent);
  backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
  border-color:color-mix(in srgb,currentColor 12%,transparent)}
.st-grid .mj-head{background:color-mix(in srgb,currentColor 5%,transparent);
  backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
  border-bottom-color:color-mix(in srgb,currentColor 10%,transparent)}
.auth,.mj-nav{backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px)}
`

    /* ---------------------------------------------------------------- 接口 */
    async function jGet(path) {
      const response = await fetch(JAPI + path, { headers: { accept: 'application/json' } })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
      return data
    }
    async function jPost(path, body) {
      const response = await fetch(JAPI + path, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body ?? {}),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
      return data
    }
    async function mjGet(path) {
      const response = await fetch(MJ_API + path, { headers: { accept: 'application/json' } })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
      return data
    }
    /* 决策记录读写走 dsh-manju-monitor 的 /text（只允许 D:/漫剧项目 等根内 .md/.txt，写前自动备份） */
    const MJ_TEXT = MJ_API + '/text'
    async function mjTextGet(path) {
      const response = await fetch(MJ_TEXT + '?path=' + encodeURIComponent(path), { headers: { accept: 'application/json' } })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
      return data
    }
    async function mjTextPut(path, content) {
      const response = await fetch(MJ_TEXT, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ path, content }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
      return data
    }
    /* 读项目内文件（jianshi 自己的 /text，允许项目根内任意文件；monitor 的 /text 只给 .md/.txt） */
    async function jTextGet(path) {
      const response = await fetch(JAPI + '/text?path=' + encodeURIComponent(path), { headers: { accept: 'text/plain' } })
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return await response.text()
    }
    const mjMedia = (project, rel) => JAPI + '/media?path=' + encodeURIComponent(joinProject(project, rel))
    function joinProject(project, rel) {
      const p = String(rel ?? '').replace(/[\\/]+/g, '/').replace(/^\/+/, '')
      return String(project ?? '').replace(/[\\/]+$/, '') + '/' + p
    }
    function dirnameOf(project, rel) {
      const full = joinProject(project, rel || '')
      const index = Math.max(full.lastIndexOf('/'), full.lastIndexOf('\\'))
      return index > 0 ? full.slice(0, index) : full
    }
    const baseName = (path) => {
      const parts = String(path ?? '').split(/[\\/]/)
      return parts[parts.length - 1] || path
    }
    /* 路径同比较（忽略分隔符与大小写），用于「派出去的项目有没有扫到」 */
    const samePathText = (a, b) => {
      const norm = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
      return Boolean(a) && Boolean(b) && norm(a) === norm(b)
    }
    function defaultProjectRoot() {
      const ua = typeof navigator !== 'undefined' ? String(navigator.platform || '') + String(navigator.userAgent || '') : ''
      if (!/Mac|iPhone|iPad/.test(ua)) return 'D:/漫剧项目'
      try {
        const home = typeof process !== 'undefined' && typeof process.homedir === 'function' ? process.homedir() : ''
        if (home) return String(home).replace(/\\/g, '/') + '/漫剧项目'
      } catch (err) {}
      return '漫剧项目'
    }
    const PROJECT_ROOT_FALLBACK = defaultProjectRoot()
    function parentPathOf(path) {
      const value = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '')
      const index = value.lastIndexOf('/')
      return index > 0 ? value.slice(0, index) : ''
    }
    /* 从剧本文件名推新项目名：去扩展名、书名号、括号说明、集数、人物小传、番茄IP 这类尾巴 */
    function deriveProjectTitle(scriptPath) {
      let name = baseName(scriptPath || '')
      name = name.replace(/\.(docx?|txt|md|pdf)$/i, '')
      name = name.replace(/[《》]/g, ' ')
      name = name.replace(/[（(][^）)]*[）)]/g, ' ')
      name = name.replace(/(?:3D|2D|AI|番茄IP|番茄|IP)[:：]?/gi, ' ')
      name = name.replace(/\d+\s*[-–~至]\s*\d+\s*集/g, ' ')
      name = name.replace(/\d+\s*集/g, ' ')
      name = name.replace(/[+＋]\s*人物小传/g, ' ')
      name = name.replace(/[+＋]/g, ' ')
      name = name.replace(/\s+/g, ' ').trim()
      return name || '新项目'
    }

    /* ---------------------------------------------------------------- 决策记录：谁在等用户点头 */
    function splitDecision(line) {
      const parts = String(line ?? '').split('｜')
      return {
        at: (parts[0] || '').trim(),
        issue: (parts[1] || '').trim(),
        options: (parts[2] || '').trim(),
        choice: (parts[3] || '').trim(),
        reason: (parts[4] || '').trim(),
        scope: (parts[5] || '').trim(),
      }
    }
    const USER_CHOICE = /用户已(同意|跳过)/
    const AUTH_HINT = /待用户授权|留待用户|等用户|待授权|等确认|需用户|待拍板/
    function isPendingDecision(line) {
      if (!line || USER_CHOICE.test(line)) return false
      const f = splitDecision(line)
      return /^B/i.test(f.choice) && AUTH_HINT.test(line)
    }
    function decisionId(line) {
      let hash = 0
      const text = String(line ?? '')
      for (let index = 0; index < text.length; index += 1) hash = (hash * 31 + text.charCodeAt(index)) | 0
      return 'd' + (hash >>> 0).toString(36)
    }
    function stampNow() {
      const date = new Date()
      const pad = (value) => String(value).padStart(2, '0')
      return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
    }
    /* 在决策记录原文里给这一条追加「用户已同意/跳过」，不动其他行 */
    function applyUserChoice(text, line, choice) {
      const tag = `；用户已${choice === 'approve' ? '同意' : '跳过'}（监工台 ${stampNow()}）`
      const target = String(line ?? '').trim()
      const rows = String(text ?? '').split(/\r?\n/)
      let index = rows.findIndex((row) => row.trim() === target)
      if (index < 0) index = rows.findIndex((row) => row.trim() && target && row.trim().startsWith(target.slice(0, 24)))
      if (index >= 0) rows[index] = rows[index].trimEnd() + tag
      else rows.push(target + tag)
      return rows.join('\n')
    }
    function buildApprovePrompt(project, line) {
      const f = splitDecision(line)
      return [
        '【监工台 · 用户同意执行】',
        '项目：' + project,
        '决策原文：' + line,
        f.options ? '记录里的方案：' + f.options : '',
        f.scope ? '影响范围：' + f.scope : '',
        '',
        '用户已在监工台点击「同意」。只执行这一条，不要顺带做别的；',
        '执行前先核对盘上现状：已有结果、已出图的不要重做，避免重复花积分；',
        '额度/算力错误立即停批并报告；做完把动作追加到项目 _jobs/决策记录.md。',
      ].filter(Boolean).join('\n')
    }

    function usePanelWidth(ref) {
      const [width, setWidth] = useState(0)
      useEffect(() => {
        if (!ref.current || typeof ResizeObserver === 'undefined') return undefined
        const observer = new ResizeObserver((entries) => {
          const entry = entries && entries[0]
          if (entry) setWidth(entry.contentRect.width)
        })
        observer.observe(ref.current)
        return () => observer.disconnect()
      }, [])
      return width
    }

    /* ---------------------------------------------------------------- 产出物组件（照搬一键成片） */
    // 索引条用短名（一行放得下），完整分区名挂在 title 上。
    const MJ_SECTIONS = [
      '提示词与分镜',
      '角色资产',
      '道具资产',
      '场景资产',
      '资产问题',
      '视频产出物',
      '成片问题',
      '成片提取区',
    ]
    const MJ_SECTION_TITLES = [
      '提示词卡与分镜脚本',
      '角色资产',
      '道具资产',
      '场景资产',
      '资产阶段问题清单',
      '视频产出物',
      '成片阶段问题清单',
      '成片提取区',
    ]

    function projectState(item) {
      if (item && item.stop) return { cls: 'bad', label: '手动停止' }
      if (item && item.watch === false) return { cls: 'warn', label: '监工暂停' }
      return { cls: 'ok', label: '监工中' }
    }

    function ProjectPicker({ list, value, onPick, disabled }) {
      const [open, setOpen] = useState(false)
      const wrapRef = useRef(null)
      useEffect(() => {
        if (!open) return undefined
        const onDoc = (event) => {
          if (wrapRef.current && !wrapRef.current.contains(event.target)) setOpen(false)
        }
        const onKey = (event) => {
          if (event.key === 'Escape') setOpen(false)
        }
        document.addEventListener('mousedown', onDoc)
        document.addEventListener('keydown', onKey)
        return () => {
          document.removeEventListener('mousedown', onDoc)
          document.removeEventListener('keydown', onKey)
        }
      }, [open])
      const statusOf = (item) => {
        if (item.stop) return { cls: 'bad', label: '手动停止' }
        if (item.watch === false) return { cls: 'warn', label: '监工暂停' }
        return { cls: 'ok', label: '监工中' }
      }
      const current = (list || []).find((item) => item.path === value)
      const currentStatus = current ? statusOf(current) : { cls: '', label: '' }
      return h('div', { className: 'pp', ref: wrapRef },
        h('button', {
          type: 'button',
          className: 'pp-btn',
          disabled,
          'aria-haspopup': 'listbox',
          'aria-expanded': open,
          onClick: () => setOpen((v) => !v),
        },
          h('span', { className: `pp-dot ${currentStatus.cls}` }),
          h('span', { className: 'pp-label' }, current ? (current.title || current.name) : '选择项目'),
          h('span', { className: 'pp-caret' }, open ? '▴' : '▾')),
        open
          ? h('div', { className: 'pp-menu', role: 'listbox' },
              (list || []).map((item) => {
                const st = statusOf(item)
                return h('button', {
                  key: item.path,
                  type: 'button',
                  role: 'option',
                  'aria-selected': item.path === value,
                  className: 'pp-item' + (item.path === value ? ' on' : ''),
                  onClick: () => {
                    onPick(item.path)
                    setOpen(false)
                  },
                },
                  h('span', { className: `pp-dot ${st.cls}` }),
                  h('span', { className: 'pp-name' }, item.title || item.name),
                  h('span', { className: `pp-state ${st.cls}` }, st.label))
              }))
          : null,
      )
    }

    function MjBadge({ kind, children }) {
      return h('span', { className: `mj-badge ${kind || ''}` }, children)
    }

    function MjCard({ title, meta, badges, actions, children, defaultOpen }) {
      const [open, setOpen] = useState(defaultOpen !== false)
      return h('div', { className: 'mj-card' },
        h('div', { className: 'mj-head', onClick: () => setOpen((value) => !value) },
          h('span', { className: 'mj-caret' }, open ? '▾' : '▸'),
          h('b', null, title),
          meta ? h('span', { className: 'sd-sub' }, meta) : null,
          ...(badges || []),
          h('span', { className: 'sd-grow' }),
          actions ? h('div', { className: 'mj-actions', onClick: (event) => event.stopPropagation() }, actions) : null,
        ),
        open ? h('div', { className: 'mj-body' }, children) : null,
      )
    }

    function MjThumb({ project, rel, label, onView }) {
      if (!rel) return null
      const name = label || baseName(rel)
      const openLarge = () => { if (onView) onView({ rel, label: name }) }
      return h('figure', {
        className: 'mj-fig',
        role: 'button',
        tabIndex: 0,
        title: '点击看大图',
        onClick: openLarge,
        onKeyDown: (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            openLarge()
          }
        },
      },
        h('img', { src: mjMedia(project, rel), loading: 'lazy', alt: name }),
        h('figcaption', null, name),
      )
    }

    function MjLightbox({ project, rel, label, onClose }) {
      useEffect(() => {
        const onKey = (event) => { if (event.key === 'Escape') onClose() }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
      }, [onClose])
      if (!rel) return null
      return h('div', { className: 'mj-lb', role: 'dialog', 'aria-modal': 'true', onClick: onClose },
        h('div', { className: 'mj-lb-inner', onClick: (event) => event.stopPropagation() },
          h('button', { type: 'button', className: 'mj-lb-close', 'aria-label': '关闭大图', onClick: onClose }, '×'),
          h('img', { className: 'mj-lb-img', src: mjMedia(project, rel), alt: label || baseName(rel) }),
          h('div', { className: 'mj-lb-cap' }, label || baseName(rel)),
        ))
    }

    function PromptModal({ project, rel, label, onClose }) {
      const [state, setState] = useState({ loading: true, text: '', error: '' })
      const [copied, setCopied] = useState(false)
      const copyAll = async () => {
        const text = state.text || ''
        if (!text) return
        try {
          await navigator.clipboard.writeText(text)
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        } catch {
          try {
            const area = document.createElement('textarea')
            area.value = text
            document.body.appendChild(area)
            area.select()
            document.execCommand('copy')
            document.body.removeChild(area)
            setCopied(true)
            setTimeout(() => setCopied(false), 1500)
          } catch {}
        }
      }
      useEffect(() => {
        let alive = true
        const onKey = (event) => { if (event.key === 'Escape') onClose() }
        window.addEventListener('keydown', onKey)
        fetch(`/api/manju-jianshi/text?path=${encodeURIComponent(joinProject(project, rel))}`)
          .then((response) => {
            if (!response.ok) throw new Error('HTTP ' + response.status)
            return response.text()
          })
          .then((text) => { if (alive) setState({ loading: false, text, error: '' }) })
          .catch((error) => { if (alive) setState({ loading: false, text: '', error: String(error?.message ?? error) }) })
        return () => {
          alive = false
          window.removeEventListener('keydown', onKey)
        }
      }, [project, rel, onClose])
      return h('div', { className: 'prompt-mask', onClick: onClose },
        h('div', { className: 'prompt-modal', role: 'dialog', 'aria-modal': 'true', onClick: (event) => event.stopPropagation() },
          h('div', { className: 'prompt-modal-head' },
            h('b', null, label || '提示词'),
            h('span', { className: 'sd-sub' }, rel || ''),
            h('button', {
              type: 'button',
              className: 'sd-btn ghost',
              disabled: state.loading || Boolean(state.error),
              onClick: copyAll,
            }, copied ? '已复制' : '复制全文'),
            h('button', { type: 'button', className: 'sd-btn ghost', onClick: onClose }, '关闭')),
          state.loading
            ? h('div', { className: 'sd-empty' }, '读取中…')
            : state.error
              ? h('div', { className: 'sd-err' }, '读取失败：' + state.error)
              : h('pre', { className: 'prompt-modal-body' }, state.text)))
    }

    function MobilePanel({ info, onClose, onRotate }) {
      const [copied, setCopied] = useState('')
      const copy = async (text, key) => {
        try {
          await navigator.clipboard.writeText(text)
          setCopied(key)
          setTimeout(() => setCopied(''), 1500)
        } catch {}
      }
      return h('div', { className: 'prompt-mask', onClick: onClose },
        h('div', { className: 'prompt-modal mobile-modal', onClick: (event) => event.stopPropagation() },
          h('div', { className: 'prompt-modal-head' },
            h('b', null, '手机版监工台'),
            h('span', { className: 'sd-sub' }, '同一 WiFi，手机浏览器打开'),
            h('button', { type: 'button', className: 'sd-btn ghost', onClick: onClose }, '关闭')),
          h('div', { className: 'mobile-body' },
            h('div', { className: 'mobile-row' },
              h('span', { className: 'mobile-label' }, '手机打开'),
              h('code', { className: 'mobile-value' }, info?.url || '未启用'),
              h('button', { type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => copy(info?.url || '', 'url') }, copied === 'url' ? '已复制' : '复制')),
            info && Array.isArray(info.ips) && info.ips.filter((item) => item !== info.url).length
              ? h('div', { className: 'mobile-row' },
                  h('span', { className: 'mobile-label' }, '备用地址'),
                  h('code', { className: 'mobile-value', style: { fontSize: '11.5px', opacity: 0.7 } },
                    info.ips.filter((item) => item !== info.url).join('   ')))
              : null,
            h('div', { className: 'mobile-row' },
              h('span', { className: 'mobile-label' }, '连接码'),
              h('code', { className: 'mobile-code' }, info?.code || '------'),
              h('button', { type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => copy(info?.code || '', 'code') }, copied === 'code' ? '已复制' : '复制')),
            h('div', { className: 'mobile-row' },
              h('span', { className: 'mobile-label' }, '有效期'),
              h('span', { className: 'sd-sub' }, info?.pairPersist ? '长期有效（配对一次）' : info?.expiresAt ? new Date(info.expiresAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '—'),
              h('button', { type: 'button', className: 'sd-btn sd-btn-xs', onClick: onRotate }, '换新连接码')),
            info && typeof info.paired === 'number'
              ? h('div', { className: 'mobile-row' },
                  h('span', { className: 'mobile-label' }, '已配对设备'),
                  h('span', { className: 'sd-sub' }, info.paired + ' 台（换新码不影响已配对设备）'))
              : null,
            h('div', { className: 'sd-sub', style: { marginTop: '10px' } },
              '手机连同一 WiFi → 打开上面的地址 → 输入 6 位连接码。配对一次长期有效，换手机或清浏览器数据才需重配。手机端进度与电脑端同口径；续跑、派活、修图、精修分镜在电脑端操作。'),
          )))
    }

    function MjState({ project, st, onOpen, onView, onViewPrompt }) {
      const imgs = st.images || {}
      const thumbs = []
      for (const rel of [...(imgs['03'] || []), ...(imgs['04'] || []), ...(imgs['05'] || [])]) {
        thumbs.push(h(MjThumb, { key: rel, project, rel, onView }))
      }
      for (const rel of imgs.plan || []) {
        thumbs.push(h(MjThumb, { key: rel, project, rel, label: /_图例\.png$/i.test(rel) ? '图例' : '平面图', onView }))
      }
      for (const rel of imgs.angles || []) {
        thumbs.push(h(MjThumb, { key: rel, project, rel, onView }))
      }
      const verdict = st.verdict === 'pass' ? 'ok' : st.checked ? 'bad' : 'warn'
      const firstRel = (imgs['03'] || [])[0] || (imgs['04'] || [])[0] || (imgs['05'] || [])[0] || (imgs.plan || [])[0] || (imgs.angles || [])[0]
      return h('div', null,
        h('div', { className: 'mj-row' },
          h(MjBadge, { key: 'v', kind: verdict }, st.checked ? '已核对' : '未核对'),
          st.prompt
            ? h('button', { key: 'p', type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => onViewPrompt && onViewPrompt({ rel: st.prompt, label: st.sid }) }, '查看提示词')
            : h('span', { key: 'np', className: 'sd-sub' }, '无提示词'),
          firstRel
            ? h('button', { key: 'f', type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => onOpen(dirnameOf(project, firstRel)) }, '打开所在文件夹')
            : null,
        ),
        thumbs,
      )
    }

    function MjAsset({ project, a, onOpen, onView, onViewPrompt }) {
      const states = a.states || []
      const body = states.length
        ? states.map((st) => h(MjCard, {
            key: st.sid,
            title: st.sid,
            meta: st.label || '',
            defaultOpen: false,
          }, h(MjState, { project, st, onOpen, onView, onViewPrompt })))
        : [h('div', { key: 'e', className: 'sd-sub' }, '暂无状态/资产图')]
      return h(MjCard, {
        title: `${a.id} ${a.name}`,
        meta: a.grade ? `${a.grade} 级` : '',
        badges: [h(MjBadge, { key: 'n', kind: 'info' }, `${states.length} 状态`)],
        actions: [h('button', {
          key: 'o',
          type: 'button',
          className: 'sd-btn sd-btn-xs',
          onClick: () => onOpen(joinProject(project, '03_设定图')),
        }, '打开素材文件夹')],
        defaultOpen: false,
      }, body)
    }

    function MjPromptCard({ project, c, onOpen, onViewPrompt }) {
      const states = c.states || []
      const ok = states.filter((item) => item.checked && item.verdict === 'pass').length
      return h(MjCard, {
        title: `${c.id} ${c.name}`,
        meta: c.grade ? `${c.grade} 级` : '',
        badges: [h(MjBadge, { key: 'b', kind: states.length && ok === states.length ? 'ok' : 'warn' }, `核对 ${ok}/${states.length}`)],
        defaultOpen: false,
      }, states.map((item) => h('div', { className: 'mj-row', key: item.sid },
        h('span', { className: 'mj-mono' }, item.sid),
        h('span', { className: 'sd-sub', style: { flex: '1 1 100px' } }, item.label || ''),
        h(MjBadge, { kind: item.verdict === 'pass' ? 'ok' : item.checked ? 'bad' : 'warn' }, item.checked ? '已核对' : '未核对'),
        item.prompt
          ? h('button', { type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => onViewPrompt && onViewPrompt({ rel: item.prompt, label: item.sid }) }, '查看提示词')
          : h('span', { className: 'sd-sub' }, '缺提示词'),
      )))
    }

    function MjStoryCard({ project, e, onOpen }) {
      const actions = []
      if (e.file) actions.push(h('button', { key: 'f', type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => onOpen(joinProject(project, e.file)) }, '查看分镜脚本'))
      actions.push(h('button', { key: 'd', type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => onOpen(joinProject(project, '06_分镜')) }, '打开分镜文件夹'))
      return h(MjCard, {
        title: e.ep,
        meta: `${e.groups || e.segments || 0} 段 / ${e.shots || 0} 镜${e.seconds ? ` · ${e.seconds}s` : ''}`,
        badges: e.sealed ? [h(MjBadge, { key: 's', kind: 'ok' }, '已封存')] : [],
        actions,
        defaultOpen: false,
      }, [h('div', { key: 'p', className: 'mj-mono' }, e.file || '')])
    }

    function MjIssueCard({ it, project, onView }) {
      const level = it.level || ''
      const kind = level === 'P0' ? 'bad' : level === 'P1' ? 'warn' : level === 'P2' ? 'info' : (level === '重' ? 'bad' : 'warn')
      const rel = it.phase && it.sid ? `${it.phase}/${it.sid}.png` : ''
      return h(MjCard, {
        title: it.sid || it.ep || '-',
        meta: [it.phase, it.state].filter(Boolean).join(' · '),
        badges: [h(MjBadge, { key: 'l', kind }, level || it.state || '')],
        defaultOpen: true,
      }, [
        h('div', { key: 'b', className: 'issue-body' },
          rel && project
            ? h('img', {
                key: 'img',
                className: 'issue-thumb',
                src: mjMedia(project, rel),
                loading: 'lazy',
                alt: it.sid,
                title: '点击查看大图',
                style: { cursor: 'zoom-in' },
                onClick: () => onView && onView({ rel, label: `${it.sid}${it.phase ? ' · ' + it.phase : ''}` }),
              })
            : null,
          h('div', { key: 't', className: 'issue-text' },
            h('div', { key: 'i', className: 'mj-issue', style: { borderBottom: 0, padding: 0 } }, it.issue || ''),
            it.evidence ? h('div', { key: 'e', className: 'sd-sub', style: { marginTop: '4px' } }, `依据：${it.evidence}`) : null,
            it.fix_hint ? h('div', { key: 'f', className: 'sd-sub', style: { marginTop: '4px' } }, `重出建议：${it.fix_hint}`) : null)),
      ])
    }

    // 视频组状态中文化（口径同手机 view-monitor.js VIDEO_STATES）
    const VIDEO_STATE_ZH = {
      node_ready: '节点就绪', generated: '已生成', done: '完成', running: '生成中', pending: '待跑',
      run_failed: '生成失败', failed: '失败', run_skipped: '跑过跳过', stale: '过期', skipped: '跳过', blocked: '被拦',
    }
    function MjVideoCard({ project, job, ep, local, onOpen }) {
      const state = job.state || ''
      const kind = state === 'generated' ? 'ok' : state === 'node_ready' ? 'warn' : state === 'running' ? 'info' : 'bad'
      let player = null
      if (local) {
        player = [
          h('video', { key: 'v', className: 'mj-video', controls: true, preload: 'metadata', src: mjMedia(project, local) }),
          h('div', { key: 'f', className: 'mj-vfile' }, local),
        ]
      } else if (job.url) {
        player = [
          h('video', { key: 'v', className: 'mj-video', controls: true, preload: 'metadata', src: job.url }),
          h('div', { key: 'f', className: 'mj-vfile' }, '远程地址（本地未落盘）'),
        ]
      } else {
        player = [h('div', { key: 'e', className: 'sd-sub' }, '本地暂无 mp4')]
      }
      return h(MjCard, {
        title: `${job.group || '—'} · ${job.dur || '?'}s`,
        meta: job.name || '',
        badges: [h(MjBadge, { key: 's', kind }, VIDEO_STATE_ZH[state] || state || '未知')],
        actions: [h('button', {
          key: 'o',
          type: 'button',
          className: 'sd-btn sd-btn-xs',
          onClick: () => onOpen(joinProject(project, `08_成片/${ep}`)),
        }, '打开视频文件夹')],
      }, player)
    }

    /* ---------------------------------------------------------------- 状态页：运转 / 问题 / 处置 */
    function ProgressFlow({ chain, nextStep, scope }) {
      const scopeKey = scope || 'full'
      const num = (key) => Number(chain[key] || 0)
      const asset = chain['资产作业'] || {}
      const assetDone = Object.values(asset).reduce((n, v) => n + Number((v && v.done) || 0), 0)
      const assetTotal = Object.values(asset).reduce((n, v) => n + Number((v && v.total) || 0), 0)
      // 提示词的应写数量是状态数（一张状态出 03/04/05 多张图），不是图片作业数
      const promptTotal = num('资产状态') || assetTotal
      const promptDone = Math.min(num('提示词'), promptTotal || num('提示词'))
      const base = Math.max(num('分镜稿'), 1)
      const hasCoverage = Boolean(chain.scene_coverage)
      const p3g = num('p3g清理终稿')
      const RATE = { 资产图: 1.5, 提示词: 2, 分镜: 8, 封存: 0.5, 台词审核: 0.3, 分组: 0.5, 场景: 3, 视频节点: 3, 成片: 5 }
      // 整体进度按「体量权重 × 本步完成度」算，不按走到了第几步
      const raw = [
        { label: '提示词', done: promptDone, total: promptTotal, weight: 8 },
        { label: '资产图', done: assetDone, total: assetTotal, weight: 20 },
        { label: '分镜', done: num('分镜稿'), total: base, weight: 15 },
        { label: '封存', done: num('封存'), total: base, weight: 4 },
        { label: '台词审核', done: num('台词审核'), total: num('封存') || base, weight: 4 },
        { label: '分组', done: num('分组'), total: base, weight: 4 },
        { label: '场景', done: (hasCoverage ? 1 : 0) + (p3g > 0 ? 1 : 0), total: 2, weight: 10 },
        { label: '视频节点', done: num('视频节点'), total: num('分组') || base, weight: 10 },
        { label: '成片', done: num('成片'), total: base, weight: 10 },
      ]
      const steps = raw.map((s) => {
        const remaining = Math.max(0, s.total - s.done)
        const pct = s.total > 0 ? Math.min(100, Math.round((s.done / s.total) * 100)) : (s.done > 0 ? 100 : 0)
        return { ...s, remaining, pct, eta: Math.round(remaining * (RATE[s.label] || 1)) }
      })
      const isScope = (index) => scopeIn(scopeKey, STEP_SCOPE[steps[index].label] || 'full')
      const complete = (s) => (s.total > 0 ? s.done >= s.total : s.done > 0)
      const scopeIdx = steps.map((_, index) => index).filter(isScope)
      const scopeDone = scopeIdx.filter((index) => complete(steps[index])).length
      const detect = (label) => {
        const t = String(nextStep || '')
        if (!t) return false
        if (label === '场景') return /场景/.test(t)
        if (label === '分镜') return /分镜/.test(t)
        if (label === '视频节点') return /视频|建节点/.test(t)
        return t.includes(label)
      }
      let currentIndex = steps.findIndex((s, index) => isScope(index) && detect(s.label))
      // nextStep 里可能提到已经完成的步（例如「资产提示词已齐」里的「提示词」），已完成的步不当当前步
      if (currentIndex >= 0 && complete(steps[currentIndex])) currentIndex = -1
      if (currentIndex < 0) currentIndex = steps.findIndex((s, index) => isScope(index) && !complete(s))
      if (currentIndex < 0) currentIndex = scopeIdx.length ? scopeIdx[scopeIdx.length - 1] : steps.length - 1
      const doneCount = steps.filter((s, i) => i < currentIndex).length
      const current = steps[currentIndex] || null
      const axisRef = useRef(null)
      const dragRef = useRef(null)
      const startDrag = (event) => {
        const el = axisRef.current
        if (!el) return
        dragRef.current = { x: event.clientX, left: el.scrollLeft }
        const onMove = (moveEvent) => {
          if (!dragRef.current) return
          el.scrollLeft = dragRef.current.left - (moveEvent.clientX - dragRef.current.x)
        }
        const onUp = () => {
          dragRef.current = null
          window.removeEventListener('mousemove', onMove)
          window.removeEventListener('mouseup', onUp)
        }
        window.addEventListener('mousemove', onMove)
        window.addEventListener('mouseup', onUp)
      }
      const overallPct = Math.round(
        steps.reduce((sum, s) => sum + s.weight * s.pct, 0) / Math.max(1, steps.reduce((sum, s) => sum + s.weight, 0)),
      )
      return h('div', { className: 'axis' },
        h('div', { className: 'axis-head' },
          h('b', null, '流程进度'),
          h('span', { className: 'sd-sub' }, scopeKey === 'full'
            ? `${doneCount}/${steps.length} 步完成`
            : `本段 ${scopeDone}/${scopeIdx.length} 步完成 · 只盯${SCOPE_LABEL[scopeKey]}`),
          nextStep && scopeKey === 'full' ? h('span', { className: 'sd-sub' }, `下一步：${nextStep}`)
            : scopeKey !== 'full' && current && current.total === 0 && current.done === 0
              ? h('span', { className: 'sd-sub' }, `本段未开工（${SCOPE_LABEL[scopeKey]}）`)
              : nextStep ? h('span', { className: 'sd-sub' }, `下一步：${nextStep}`) : null),
        current
          ? h('div', { className: 'axis-current' },
              h('div', { className: 'axis-current-head' },
                h('div', { className: 'axis-current-title' }, current.label),
                h('div', { className: 'axis-current-overall', title: `项目整体进度 ${overallPct}%` },
                  h('span', { className: 'axis-current-overall-bar' },
                    h('i', { style: { width: overallPct + '%' } })),
                  h('span', { className: 'axis-current-overall-text' }, `整体 ${overallPct}%`))),
              h('div', { className: 'axis-current-nums' },
                current.total > 0 ? `已 ${current.done} · 未 ${current.remaining}` : `已 ${current.done}`),
              h('div', { className: 'axis-bar' }, h('i', { style: { width: current.pct + '%' } })),
              h('div', { className: 'axis-current-eta' },
                current.total === 0 && current.done === 0
                  ? '未开始'
                  : current.remaining > 0
                    ? `还剩 ${current.remaining} 项 · 预计约 ${current.eta} 分钟`
                    : current.total === 0 ? `已 ${current.done}` : '本步已完成'))
          : null,
        h('div', { className: 'axis-track', ref: axisRef, onMouseDown: startDrag },
          steps.map((s, i) => {
            const inScope = isScope(i)
            if (scopeKey !== 'full' && !inScope) return null
            const state = inScope ? (i < currentIndex ? 'done' : i === currentIndex ? 'current' : 'todo') : 'off'
            return h('div', { key: s.label, className: `axis-node ${state}`, title: inScope ? '' : '这一段不在本台监工范围（本段外）' },
              h('div', { className: 'axis-dot' }),
              h('div', { className: 'axis-mini' },
                h('span', { className: 'axis-mini-name' }, s.label + (inScope ? '' : ' · 本段外')),
                h('span', { className: 'axis-mini-num' }, s.total > 0 ? `${s.done}/${s.total}` : `${s.done}`)))
          })))
    }

    function Lane({ title, badge, children, className }) {
      return h('div', { className: 'mj-card' + (className ? ' ' + className : ''), style: { minWidth: 0, marginBottom: 0 } },
        h('div', { className: 'mj-head', style: { cursor: 'default' } },
          h('b', null, title),
          h('span', { className: 'sd-grow' }),
          badge || null,
        ),
        h('div', { className: 'mj-body', style: { borderTop: 0, paddingTop: 0 } }, children),
      )
    }

    function AuthPanel({ pending, phase, log, onDecide }) {
      const title = pending.length ? `等你拍板（${pending.length}）` : '授权处置结果'
      return h('div', { className: 'auth' },
        h('div', { className: 'auth-head' },
          h('b', null, title),
          h('span', { className: 'sd-grow' }),
          h('span', { className: 'sd-sub' }, '同意＝下发执行 · 跳过＝留痕不做')),
        pending.length
          ? h('div', { className: 'auth-sub' }, '这些动作会花积分或推进阶段，监工不替你点头。处置结果追加到 _jobs/决策记录.md。')
          : null,
        pending.map((line) => {
          const f = splitDecision(line)
          const id = decisionId(line)
          const state = (phase || {})[id] || null
          const busy = Boolean(state && (state.phase === 'saving' || state.phase === 'dispatching'))
          return h('div', { key: id, className: 'auth-item' },
            h('div', { className: 'auth-issue' },
              h('b', null, f.issue || line.slice(0, 60)),
              f.at ? h('span', { className: 'sd-sub' }, `　${f.at}`) : null),
            f.options ? h('div', { className: 'auth-meta' }, `选项：${f.options}`) : null,
            f.reason ? h('div', { className: 'auth-meta' }, `理由：${f.reason}`) : null,
            f.scope ? h('div', { className: 'auth-meta' }, `影响：${f.scope}`) : null,
            h('div', { className: 'auth-actions' },
              h('button', {
                type: 'button',
                className: 'auth-yes',
                disabled: busy,
                onClick: () => onDecide(line, 'approve'),
              }, busy ? '处理中…' : '同意'),
              h('button', {
                type: 'button',
                className: 'auth-no',
                disabled: busy,
                onClick: () => onDecide(line, 'skip'),
              }, '跳过'),
              state && state.message
                ? h('span', {
                    className: `auth-state ${state.phase === 'error' ? 'bad' : state.phase === 'sent' ? 'ok' : ''}`,
                  }, state.message)
                : null),
          )
        }),
        log && log.length
          ? h('div', { className: 'auth-log' },
              log.slice(0, 5).map((item) => h('div', { key: `${item.id}-${item.at}`, className: 'auth-log-row' },
                h('span', { className: `tag ${item.phase === 'sent' ? 'ok' : 'skip'}` },
                  item.phase === 'sent' ? '已下发' : '已跳过'),
                h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } },
                  `${splitDecision(item.line).issue || item.line.slice(0, 40)}${item.message ? ' · ' + item.message : ''}`))))
          : null,
      )
    }

    /* 派活之后、目标项目还没扫进项目列表时的占位页：空白 + 扫描中，扫到再补全 */
    function ScanningView({ pending, candidates, onRescan, onCancel, onPick }) {
      const [now, setNow] = useState(Date.now())
      useEffect(() => {
        const timer = window.setInterval(() => setNow(Date.now()), 1000)
        return () => window.clearInterval(timer)
      }, [])
      const secs = Math.max(0, Math.round((now - (pending.at || now)) / 1000))
      return h('div', { className: 'sd-empty', style: { lineHeight: 1.9, padding: '42px 24px', maxWidth: 720 } },
        h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, fontSize: 16, fontWeight: 650 } },
          h('span', { className: 'spin' }, '◌'), '扫描监工项目中…'),
        h('div', { className: 'sd-sub', style: { marginTop: 10 } },
          `已下发：${KIND_LABEL[pending.kind] || pending.kind}${pending.scriptName ? ` ｜ 剧本：${pending.scriptName}` : ''}`),
        pending.targetPath
          ? h('div', { className: 'sd-sub', style: { marginTop: 4, wordBreak: 'break-all' } }, `在等这个项目落盘：${pending.targetPath}`)
          : null,
        h('div', { className: 'sd-sub', style: { marginTop: 4 } },
          `已等 ${secs} 秒，每 4 秒自动重扫；扫到之后这页自动补全。`),
        candidates && candidates.length
          ? h('div', { className: 'sd-sub', style: { marginTop: 10 } },
              '扫到这些刚更新的项目，不像就继续等：',
              h('div', { style: { display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 } },
                candidates.map((item) => h('button', {
                  key: item.path,
                  type: 'button',
                  className: 'sd-btn ghost',
                  title: item.path,
                  onClick: () => onPick(item.path),
                }, (item.title || item.name || item.path).slice(0, 28)))))
          : null,
        h('div', { style: { display: 'flex', gap: 8, marginTop: 16 } },
          h('button', { type: 'button', className: 'sd-btn primary', onClick: onRescan }, '立即重新扫描'),
          h('button', { type: 'button', className: 'sd-btn ghost', onClick: onCancel }, '不等了，先看当前项目')),
      )
    }

    function StatusView({ project, judge, judgeLoading, judgeError, decisions, onRefresh, openPath, nudge, nudgeSessions, nudgeSessionId, setNudgeSessionId, onNudge, onUserStop, onSolve, onWatch, authPhase, authLog, onDecide, onResync, scope, onScope, onContinue, continueBusy }) {
      const lastTaskScope = (() => {
        try {
          const list = readTasks() || []
          const want = scopeKeyOf(project)
          const hit = list.find((task) => scopeKeyOf(task.project || '') === want)
          if (!hit) return null
          const kind = hit.kind === 'test' ? 'full' : hit.kind
          const mapped = scopeForKind(kind)
          return { scope: mapped, label: SCOPE_LABEL[mapped] || mapped, at: hit.at || '', kind: hit.kind || '' }
        } catch {
          return null
        }
      })()
      const [dshRunners, setDshRunners] = useState([])
      useEffect(() => {
        let alive = true
        const load = () => {
          fetch(`${JAPI}/runners?minutes=30&project=${encodeURIComponent(project || '')}`)
            .then((r) => r.json())
            .then((d) => { if (alive) setDshRunners(Array.isArray(d.sessions) ? d.sessions : []) })
            .catch(() => {})
        }
        load()
        const timer = window.setInterval(load, 20000)
        return () => { alive = false; window.clearInterval(timer) }
      }, [project])
      // 只认当前项目：判定里没有就显示「扫描中」，绝不拿别的项目顶替
      const rep = judge && (judge.projects || []).find((item) => item && item.path === project) || null
      if (project && judge && !judgeLoading && !rep) {
        return h('div', { className: 'sd-empty', style: { lineHeight: 1.9 } },
          h('div', { style: { fontSize: 15, fontWeight: 650 } }, '扫描监工项目中…'),
          h('div', { className: 'sd-sub', style: { marginTop: 8 } }, `当前项目：${project}`),
          h('div', { className: 'sd-sub', style: { marginTop: 6 } },
            '判定结果里还没扫到这个项目（可能刚下发、目录还没建好）。每轮刷新会自动重扫，扫到就自动补全这页。'),
          h('button', { type: 'button', className: 'sd-btn primary', style: { marginTop: 12 }, onClick: onRefresh }, '马上重新扫描'))
      }
      const align = (judge && judge.align) || null
      const sessions = (judge && judge.sessions && judge.sessions.sessions) || []
      const activeSessions = sessions.filter((item) => (item.minutes_ago || 1e9) <= 15)
      // wb 状态直接取 Host 返回的会话 status（working/completed），不在前端自己推断
      const mainWb = sessions.find((item) => item && item.status === 'working') || sessions[0] || null
      const wbRunning = Boolean(mainWb && mainWb.status === 'working')
      const wbStatusText = mainWb
        ? `wb 会话${wbRunning ? '在跑' : '已停'}（${mainWb.status}，最后活动 ${Math.round(mainWb.minutes_ago ?? 0)} 分钟前）`
        : '没有 wb 会话记录'
      const anomalies = (rep && rep.anomalies) || []
      const actionableAnomalies = anomalies.filter((item) => (item[3] || 'action') === 'action')
      const warnings = (rep && rep.warnings) || []
      const allIssues = [...anomalies, ...warnings].map((item) => ({
        title: item[0] || '',
        detail: item[1] || '',
        id: item[2] || 'other',
        kind: item[3] || 'action',
        autoDue: Boolean(item[4] && item[4].auto_due),
        blockedBy: (item[4] && item[4].blocked_by) || '',
        userTouched: Boolean(item[4] && item[4].user_touched),
        forced: Boolean(item[4] && item[4].forced),
        p0: Boolean(item[4] && item[4].priority === 'p0'),
      }))
      const actionable = allIssues.filter((item) => item.kind === 'action')
      const deferred = allIssues.filter((item) => item.kind !== 'action')
      const scopeKey = scope || 'full'
      const scopeLabel = SCOPE_LABEL[scopeKey] || '全流程'
      const issueInScope = (item) => scopeIn(scopeKey, stageOfText(`${item.title || ''} ${item.detail || ''}`))
      const scopedActionable = scopeKey === 'full' ? actionable : actionable.filter(issueInScope)
      const offScopeActionable = scopeKey === 'full' ? [] : actionable.filter((item) => !issueInScope(item))
      const scopedDeferred = scopeKey === 'full' ? deferred : deferred.filter(issueInScope)
      const scopedWarnings = warnings.filter((item) => scopeKey === 'full' || scopeIn(scopeKey, stageOfText(`${item[0] || ''} ${item[1] || ''}`)))
      const infos = (rep && rep.info) || []
      const chain = (rep && rep.chain) || {}
      const assetJobs = chain['资产作业'] || {}
      const assetDone = Object.values(assetJobs).reduce((n, v) => n + Number((v && v.done) || 0), 0)
      const assetTotal = Object.values(assetJobs).reduce((n, v) => n + Number((v && v.total) || 0), 0)
      const nextStep = rep && rep.next_step
      const nextGroup = nextStep ? stageOfText(nextStep) : ''
      const RANK = { asset: 1, story: 2, full: 3 }
      const scopeRank = scopeKey === 'asset' ? 1 : scopeKey === 'story' ? 2 : 2
      const boundary = Boolean(scopeKey !== 'full' && nextGroup && !scopeIn(scopeKey, nextGroup) && RANK[nextGroup] > scopeRank)
      const upstream = Boolean(scopeKey !== 'full' && nextGroup && !scopeIn(scopeKey, nextGroup) && RANK[nextGroup] < scopeRank)
      const userStop = Boolean(rep && rep.user_stop && rep.user_stop.stopped)
      const watchOff = Boolean(rep && rep.watch === false)
      const stalled = rep && (rep.minutes_since_change || 0) > 30 && !activeSessions.length && !watchOff && !userStop
      const hasAction = scopedActionable.length > 0
      const historyCount = Math.max(0, anomalies.length - actionableAnomalies.length)
      const kind = watchOff || userStop ? 'warn'
        : boundary ? (hasAction ? 'bad' : 'ok')
          : upstream ? (hasAction ? 'bad' : 'ok')
            : stalled || hasAction ? 'bad' : scopedWarnings.some((item) => (item[3] || '') === 'action') ? 'warn' : 'ok'
      const title = watchOff
        ? '监工已暂停，不巡检也不自动处理'
        : userStop
          ? '用户已手动停止，监工不介入'
          : boundary
            ? `本段已到界：下一步 ${nextStep}`
            : upstream
              ? `${scopeLabel}还没开工（等前置）`
              : stalled
                ? `任务停着：没人推进（${Math.round(rep.minutes_since_change || 0)} 分钟没动）`
                : hasAction ? `有 ${scopedActionable.length} 个必须处理的问题`
              : scopedWarnings.some((item) => (item[3] || '') === 'action') ? `无阻塞，有 ${scopedWarnings.length} 条提醒`
                : scopedWarnings.length ? `正常运转（${scopedWarnings.length} 条进度提示）` : '正常运转'
      const subtitle = watchOff
        ? '项目已停或你关闭了监工 · 恢复请点「激活监工」'
        : userStop
          ? `${rep.user_stop.note || '用户手动停止'} · 不接手、不重跑、不纠正；要恢复请先解除标记`
          : rep
            ? upstream
              ? `${rep.project || project} · 前置：${nextStep || '未完成'} · 本台只盯${scopeLabel}，前置好了再动`
              : `${rep.project || project} · 下一步 ${nextStep || '无缺口'} · 最后改动 ${rep.last_change || '-'}（${Math.round(rep.minutes_since_change || 0)} 分钟前）${historyCount ? ` · 历史记录 ${historyCount} 条已归档` : ''}`
            : '还没有判定结果'
      const recovered = infos.filter((line) => /已有图|已重跑|已认领|已恢复|已补|已解决/.test(line))
      const decisionLines = (decisions && decisions.decisions && decisions.decisions.lines) || []
      const auditLines = (decisions && decisions.audit_log && decisions.audit_log.lines) || []
      const pendingAuth = decisionLines.filter(isPendingDecision)
      const decisionHistory = decisionLines.filter((line) => !isPendingDecision(line))
      const solvedDecision = (line) => /认领|补|核对|修复|已改|已回写|已重跑|已解决|用户已同意|用户已跳过/.test(line)
      const solvedCount = recovered.length + decisionHistory.filter(solvedDecision).length

      return h('div', null,
        h('div', { className: 'cmdbar' },
          h('button', { type: 'button', className: 'sd-btn primary', title: '重新跑一次监工判定', disabled: judgeLoading, onClick: onRefresh },
            judgeLoading ? h('span', { className: 'spin' }, '◌') : '重新检测'),
          h('button', { type: 'button', className: 'sd-btn ghost', title: '重新扫描 manju-v3 技能并对齐监工标准', onClick: onResync }, '同步监工标准'),
          h('span', { className: 'grow' }),
          h('button', { type: 'button', className: 'sd-btn ghost' + (watchOff ? ' on' : ''), title: '暂停后不巡检、不自动处理', onClick: () => onWatch(watchOff) },
            watchOff ? '激活监工' : '暂停监工'),
          h('button', { type: 'button', className: 'sd-btn ghost' + (userStop ? ' on' : ''), title: '记录“用户手动停止”，监工不接手', onClick: () => onUserStop(!userStop) },
            userStop ? '解除手动停止' : '标记手动停止'),
          h('span', { className: 'sep' }),
          h('button', { type: 'button', className: 'sd-btn ghost', title: '打开项目 _jobs 目录', onClick: () => openPath(joinProject(project, '_jobs')) }, '打开作业目录'),
        ),
        h('div', { className: 'cmdbar', style: { marginBottom: 8 } },
          h('span', { className: 'sd-sub', style: { opacity: 0.55, letterSpacing: 1 } }, '监工范围'),
          WATCH_SCOPES.map(([value, label]) => h('button', {
            key: value,
            type: 'button',
            className: 'sd-btn ghost' + (scopeKey === value ? ' on' : ''),
            title: value === 'full' ? '整条链路都盯'
              : value === 'asset' ? '只盯资产段：提示词 / 资产图 / 音色'
                : value === 'story' ? '只盯分镜段：分镜稿 / 封存 / 台词审核 / 分组'
                  : '只盯资产段 + 分镜段',
            onClick: () => { if (typeof onScope === 'function') onScope(value) },
          }, label)),
          h('span', { className: 'sd-sub', style: { opacity: 0.55 } },
            scopeKey === 'full' ? '整条链路都盯' : '本段外的问题不催不动；本段到界后走下方「读盘续跑完整流程」'),
          lastTaskScope
            ? (scopeKey === lastTaskScope.scope
                ? h('span', { className: 'sd-sub', style: { color: 'var(--mj-ok)', opacity: 0.9 }, title: `最近一次派活：${lastTaskScope.label}` },
                    `跟随本次任务：${lastTaskScope.label}${lastTaskScope.at ? '（' + lastTaskScope.at + '）' : ''}`)
                : h('span', { style: { display: 'flex', alignItems: 'center', gap: 6 } },
                    h('span', { className: 'sd-sub', style: { color: 'var(--mj-warn)', opacity: 0.95 } },
                      `本次派的是${lastTaskScope.label}，监工范围现在是${SCOPE_LABEL[scopeKey]}`),
                    h('button', {
                      type: 'button', className: 'sd-btn ghost',
                      style: { height: 24, minHeight: 24, padding: '0 9px', fontSize: 11.5 },
                      title: `把监工范围切回本次任务的${lastTaskScope.label}`,
                      onClick: () => { if (typeof onScope === 'function') onScope(lastTaskScope.scope) },
                    }, '对齐本次任务')))
            : null,
        ),
        (pendingAuth.length || (authLog && authLog.length))
          ? h(AuthPanel, { pending: pendingAuth, phase: authPhase, log: authLog, onDecide })
          : null,
        h('div', { className: `st-hero ${kind}` },
          h('div', { className: 'st-hero-title' }, h('span', { className: `st-dot ${kind}` }), title),
          h('div', { className: 'st-hero-sub' }, subtitle),
          rep ? h('div', { className: 'st-hero-meta' },
            h('span', null, `最后改动 ${rep.last_change || '-'}（${Math.round(rep.minutes_since_change || 0)} 分钟前）`),
            nextStep && !upstream && !boundary ? h('span', null, `下一步：${nextStep}`) : null,
            h('span', null, `监工范围：${scopeLabel}`),
            align ? h('span', null, `流程 ${rep.flow_version || 'v3'} · 判定 ${rep.skill_used || '?'} · 对齐 ${align.snapshot_version || '?'}`) : null,
            pendingAuth.length ? h('span', { style: { color: 'var(--mj-warn)' } }, `待你拍板 ${pendingAuth.length}`) : null,
          ) : null,
          rep ? h('div', { className: 'sd-chiprow' },
            scopeKey === 'full' || scopeKey === 'asset' || scopeKey === 'both'
              ? [
                  h('span', { key: 'p', className: 'sd-chip' }, `提示词 ${chain['提示词'] ?? 0}`),
                  h('span', { key: 'a', className: 'sd-chip' }, `资产图 ${assetDone}/${assetTotal}`),
                  h('span', { key: 'v', className: 'sd-chip' }, `音色 ${chain['音色'] ?? 0}`),
                ]
              : null,
            scopeKey === 'full' || scopeKey === 'story' || scopeKey === 'both'
              ? [
                  h('span', { key: 's', className: 'sd-chip' }, `分镜稿 ${chain['分镜稿'] ?? '-'} / 封存 ${chain['封存'] ?? '-'}`),
                  h('span', { key: 't', className: 'sd-chip' }, `台词审核 ${chain['台词审核'] ?? 0}`),
                  h('span', { key: 'g', className: 'sd-chip' }, `分组 ${chain['分组'] ?? '-'}`),
                ]
              : null,
            scopeKey === 'full'
              ? [
                  h('span', { key: 'c', className: `sd-chip${chain.scene_coverage ? '' : ' warn'}` }, `场景 coverage ${chain.scene_coverage ? '有' : '无'}`),
                  h('span', { key: 'n', className: 'sd-chip' }, `视频节点 ${chain['视频节点'] ?? 0}`),
                  h('span', { key: 'w', className: 'sd-chip' }, `待出作业 ${rep.pending_jobs ?? 0}`),
                ]
              : null,
          ) : null,
        ),
        rep ? h(ProgressFlow, { chain, nextStep, scope: scopeKey }) : null,
        rep
          ? h('div', { className: 'mj-card', style: { margin: '0 0 14px' } },
              h('div', { className: 'mj-head', style: { cursor: 'default' } },
                h('b', null, scopeKey === 'full' ? '这一段做完之后' : '做完这一段，后面的活怎么交出去'),
                h('span', { className: 'sd-grow' }),
                h('span', { className: 'sd-sub' }, scopeKey === 'full' ? '读盘判断缺口，接着往下推' : `监工只催${scopeLabel}这一段 · 后面的活等交接后由新会话接手`)),
              h('div', { className: 'mj-body', style: { borderTop: 0, paddingTop: '9px', display: 'flex', flexDirection: 'column', gap: 9 } },
                h('div', { style: { display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', fontSize: 11.5 } },
                  h('span', {
                    className: 'sd-chip',
                    style: { padding: '3px 9px', ...(boundary ? { color: 'var(--mj-ok)', borderColor: 'color-mix(in srgb, var(--mj-ok) 45%, transparent)' } : upstream ? { color: 'var(--mj-warn)' } : {}) },
                  }, scopeKey === 'full'
                    ? `① 全流程任务 · ${nextStep ? '进行中' : '已完成'}`
                    : `① 本段任务 · ${boundary ? '到界' : upstream ? '等前置' : '进行中'}`),
                  h('span', { className: 'sd-sub', style: { opacity: 0.5 } }, '→'),
                  h('span', { className: 'sd-chip', style: { padding: '3px 9px', opacity: boundary || !nextStep ? 1 : 0.5 } }, `② 读盘判断 · ${boundary || (scopeKey === 'full' && !nextStep) ? '待触发' : '未到'}`),
                  h('span', { className: 'sd-sub', style: { opacity: 0.5 } }, '→'),
                  h('span', { className: 'sd-chip', style: { padding: '3px 9px', opacity: 0.5 } }, scopeKey === 'full' ? '③ 继续跑' : '③ 跑剩余流程'),
                  h('span', { className: 'sd-sub', style: { opacity: 0.5 } }, '→'),
                  h('span', { className: 'sd-chip', style: { padding: '3px 9px', opacity: 0.5 } }, '④ 成片')),
                h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
                  h('span', { className: 'sd-sub', style: { flex: '1 1 260px', lineHeight: 1.8 } }, scopeKey === 'full'
                    ? (nextStep
                        ? `点按钮＝新开一个会话接手：先读磁盘看进度，缺什么补什么，按 v3 一路跑到成片。当前下一步：${nextStep}`
                        : '当前没有缺口。要重跑或推进后续流程，点按钮读盘判断。')
                    : boundary
                      ? `「${scopeLabel}」这一段已经做完了；${nextStep || '场景 / 视频 / 成片'}不归这台管。点按钮＝新开一个会话接手：先读磁盘看还缺什么，再按 v3 一路跑到成片，中间按停点报数。`
                      : upstream
                        ? `前置段还没做完（${nextStep}），「${scopeLabel}」开不了工。点按钮会先补前置，再进${scopeLabel}。`
                        : `「${scopeLabel}」还没跑完，监工只催这一段、不碰后面。这一段跑完后，再点按钮把后面的活交出去。`),
                  h('button', {
                    type: 'button',
                    className: 'sd-btn primary',
                    disabled: continueBusy || userStop || !project,
                    title: scopeKey === 'full' ? '读磁盘判断缺口，接着往下推' : boundary ? '读磁盘判断缺口，续跑到成片' : '本段还没到界，也可以强制读盘续跑',
                    onClick: () => { if (typeof onContinue === 'function') onContinue() },
                  }, continueBusy ? '下发中…' : scopeKey === 'full' ? '接着往下推 →' : '读盘续跑完整流程 →'))))
          : null,
        h('div', { className: 'st-grid' },
          h(Lane, {
            title: '现在在跑吗',
            badge: (() => {
              const runnerActive = dshRunners.some((item) => item.active)
              const projectFresh = (rep?.minutes_since_change ?? 999) <= 5
              if (wbRunning || runnerActive) return h(MjBadge, { kind: 'ok' }, runnerActive && !wbRunning ? '本台在跑' : '在跑')
              if (projectFresh) return h(MjBadge, { kind: 'ok' }, '在跑（文件在动）')
              return h(MjBadge, { kind: 'warn' }, dshRunners.length ? '都停了' : '没在跑')
            })(),
          }, [
            h('div', { key: 'a', className: 'st-list' },
              h('div', { key: 'd', className: 'st-line' },
                dshRunners.some((item) => item.active)
                  ? h('span', { className: 'tag ok' }, '跑')
                  : h('span', { className: 'tag' + (dshRunners.length ? ' warn' : '') }, dshRunners.length ? '停' : '无'),
                h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } },
                  dshRunners.length
                    ? `本台派给此项目的会话 ${dshRunners.length} 个${dshRunners.some((item) => item.active)
                        ? `·${dshRunners.filter((item) => item.active).length} 个近 5 分钟在跑`
                        : (() => {
                            const known = dshRunners.map((item) => item.minutesAgo).filter((v) => typeof v === 'number')
                            return known.length ? `·最近活动 ${Math.min(...known)} 分钟前` : '·没读到会话活动'
                          })()}`
                    : (rep && (rep.minutes_since_change ?? 999) <= 5
                        ? `本台没派过项目会话，但项目 ${Math.round(rep.minutes_since_change)} 分钟前有文件改动（在跑）`
                        : '本台没派过项目会话（别的项目的会话不算）'))),
              h('div', { key: 'w', className: 'st-line' },
                wbRunning ? h('span', { className: 'tag ok' }, '跑') : h('span', { className: 'tag warn' }, '停'),
                h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, wbStatusText)),
              h('div', { key: 'b', className: 'st-line' },
                h('span', { className: 'tag' }, '项目'),
                h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, `最后改动 ${rep?.last_change || '-'}，${Math.round(rep?.minutes_since_change || 0)} 分钟前更新`)),
              h('div', { key: 'c', className: 'st-line' },
                h('span', { className: 'tag' }, '作业'),
                h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, `待出 ${rep?.pending_jobs ?? 0} 条`)),

            ),
          ]),
          h(Lane, {
            title: '刚才出的问题',
            badge: h(MjBadge, { kind: scopedActionable.length ? 'bad' : scopedDeferred.length ? 'info' : 'ok' }, `${scopedActionable.length} 条待解决`),
          }, [
            h('div', { key: 'p', className: 'st-list' },
              scopedActionable.length
                ? scopedActionable.map((item, index) => h('div', { key: `p${index}`, className: 'st-line', style: { alignItems: 'flex-start' } },
                    h('span', { className: 'tag bad' }, '✗'),
                    h('span', { style: { flex: '1 1 auto', minWidth: 0 } },
                      h('div', { className: 'issue-title' },
                        item.p0 ? h('span', { className: 'tag bad', style: { marginRight: '5px' } }, 'P0') : null,
                        item.title || '问题'),
                      item.detail ? h('div', { className: 'issue-detail', title: item.detail }, item.detail) : null,
                      item.autoDue
                        ? h('span', { className: 'tag warn', style: { display: 'inline-block', marginTop: '4px' } },
                            item.blockedBy === 'wb-running' ? '排队中（等 wb 停）' : '下轮自动处理')
                        : item.userTouched
                          ? h('span', { className: 'tag ok', style: { display: 'inline-block', marginTop: '4px' } },
                              '已手动处理过，不再自动（4 小时后失效）')
                          : h('span', { className: 'tag', style: { display: 'inline-block', marginTop: '4px' } },
                              item.blockedBy === 'wb-running' ? '排队中（wb 在跑）' : '本轮已记录，等下一轮巡检判')),
                    h('button', { key: 's', type: 'button', className: 'sd-btn sd-btn-xs', title: '把这条问题派给当前会话处理', 'aria-label': `让监工处理：${item.title || ''}`, onClick: () => onSolve(item) }, '让监工处理')))
                : h('div', { className: 'st-line' }, h('span', { className: 'tag ok' }, '✓'), h('span', { className: 'sd-sub' }, scopeKey === 'full' ? '没有未解决的问题' : `本段（${scopeLabel}）没有未解决的问题`)),
            ),
            offScopeActionable.length
              ? h('details', { key: 'off', style: { marginTop: '8px' } },
                  h('summary', { className: 'sd-sub', style: { cursor: 'pointer' } },
                    `本段之外 ${offScopeActionable.length} 条（只盯${scopeLabel}，不催不动）`),
                  h('div', { className: 'st-list', style: { marginTop: '6px' } },
                    offScopeActionable.map((item, index) => h('div', { key: `off${index}`, className: 'st-line' },
                      h('span', { className: 'tag' }, '本段外'),
                      h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, `${item.title}：${item.detail}`)))))
              : null,
            scopedDeferred.length
              ? h('details', { key: 'df', style: { marginTop: '8px' } },
                  h('summary', { className: 'sd-sub', style: { cursor: 'pointer' } },
                    `历史 / 后续阶段 ${scopedDeferred.length} 条（不计入待办）`),
                  h('div', { className: 'st-list', style: { marginTop: '6px' } },
                    scopedDeferred.map((item, index) => h('div', { key: `df${index}`, className: 'st-line' },
                      h('span', { className: 'tag' }, item.kind === 'history' ? '历史' : '后续'),
                      h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, `${item.title}：${item.detail}`)))))
              : null,
          ]),
          h(Lane, {
            title: '已解决',
            className: 'lane-solved',
            badge: h(MjBadge, { kind: solvedCount ? 'ok' : 'info' }, solvedCount ? `已解决 ${solvedCount} 条` : '暂无'),
          }, [
            h('div', { key: 'd', className: 'st-list' },
              recovered.length
                ? recovered.slice(0, 3).map((line, index) => h('div', { key: `r${index}`, className: 'st-line clamp' },
                    h('span', { className: 'tag ok' }, '已解决'), h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, line)))
                : null,
              decisionHistory.length
                ? decisionHistory.slice(-3).map((line, index) => h('div', { key: `dl${index}`, className: 'st-line clamp' },
                    h('span', { className: `tag ${/用户已跳过/.test(line) ? 'warn' : solvedDecision(line) ? 'ok' : 'warn'}` },
                      /用户已跳过/.test(line) ? '用户跳过' : /用户已同意/.test(line) ? '用户同意' : solvedDecision(line) ? '已解决' : '记录'),
                    h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, line)))
                : null,
              (decisionHistory.length > 3 || auditLines.length)
                ? h('details', { key: 'sm', className: 'solved-more' },
                    h('summary', null, `展开更早记录（${Math.max(0, decisionHistory.length - 3) + auditLines.length} 条）`),
                    h('div', { className: 'st-list', style: { marginTop: '6px' } },
                      decisionHistory.slice(0, Math.max(0, decisionHistory.length - 3)).map((line, index) => h('div', { key: `dm${index}`, className: 'st-line clamp' },
                        h('span', { className: 'tag' }, '记录'), h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, line))),
                      auditLines.slice(-2).map((line, index) => h('div', { key: `al${index}`, className: 'st-line clamp' },
                        h('span', { className: 'tag' }, '记录'), h('span', { className: 'sd-sub', style: { flex: '1 1 auto' } }, line)))))
                : null,
              (!recovered.length && !decisionHistory.length && !auditLines.length)
                ? h('div', { className: 'st-line' }, h('span', { className: 'tag warn' }, '空'), h('span', { className: 'sd-sub' }, '还没有处置记录（_jobs/决策记录.md 不存在）'))
                : null,
            ),
          ]),
        ),
        h('div', { className: 'mj-h' }, '纠正 wb 的方向'),
        h('div', { className: 'mj-card' },
          h('div', { className: 'mj-body', style: { borderTop: 0, paddingTop: '10px' } },
            h('div', { className: 'mj-row', style: { borderBottom: 0 } },
              h('select', {
                className: 'sd-select',
                style: { flex: '1 1 220px', maxWidth: '360px' },
                value: nudgeSessionId,
                onChange: (event) => setNudgeSessionId(event.target.value),
              }, [h('option', { key: '', value: '' }, '自动：最近活动的 manju 会话')].concat(
                (nudgeSessions || []).slice(0, 8).map((s) => h('option', { key: s.id, value: s.id },
                  `${(s.title || s.id).slice(0, 26)} · ${Math.round(s.minutes_ago || 0)} 分钟前`)))),
              h('button', { type: 'button', className: 'sd-btn primary', disabled: nudge.loading || judgeLoading || userStop, onClick: onNudge },
                userStop ? '已手动停止' : nudge.loading ? '下发中…' : '纠正 wb'),
              userStop ? h('span', { className: 'sd-sub' }, '已手动停止：纠正被禁用，先解除标记') : null,
              nudge.status
                ? h(MjBadge, { kind: nudge.status === 'done' || nudge.status === 'automation' ? 'ok' : nudge.status === 'running' ? 'info' : 'bad' },
                    nudge.status === 'done' ? '已执行完' : nudge.status === 'automation' ? '已转定时任务' : nudge.status === 'running' ? '正在执行' : nudge.status === 'error' ? '下发失败' : nudge.status)
                : null,
            ),
            nudge.message ? h('div', { className: 'sd-sub', style: { marginTop: '6px' } }, nudge.message) : null,
            nudge.error ? h('div', { className: 'sd-err' }, nudge.error) : null,
            nudge.prompt
              ? h('details', { style: { marginTop: '8px' } },
                  h('summary', { className: 'sd-sub', style: { cursor: 'pointer' } }, `下发的指令（${nudge.sessionTitle || '目标会话'}）`),
                  h('pre', { className: 'mj-mono', style: { whiteSpace: 'pre-wrap', maxHeight: '200px', overflow: 'auto', fontSize: '11px', marginTop: '6px' } }, nudge.prompt))
              : null,
            nudge.output
              ? h('pre', { className: 'mj-mono', style: { whiteSpace: 'pre-wrap', maxHeight: '240px', overflow: 'auto', fontSize: '11px', marginTop: '6px', opacity: 0.85 } }, nudge.output)
              : null,
          ),
        ),
        judgeError ? h('div', { className: 'sd-err', style: { marginTop: '8px' } }, judgeError) : null,
      )
    }

    /* ---------------------------------------------------------------- 产出物页（照搬一键成片） */
    /* 已下发任务记录只在当前页面生命周期内保留：不写 localStorage、不落盘，刷新/重进就空。
       不按会话 id 分桶——下发会开新会话、当前会话就切过去了，按会话存会立刻丢（2026-12-03 用户令）。 */
    const LAUNCH_TASKS = new Map()

    /* 首页导入的剧本留一份（工作区级）：切到监工台再回首页、同标签页刷新都还在（关页清空）。
       同样不能用会话 id 做 key：下发开新会话后当前会话就变了。 */
    const LAUNCH_SCRIPT = { value: '' }
    const SCRIPT_STORE_KEY = 'manju-jianshi.draft'
    function readScript() {
      if (LAUNCH_SCRIPT.value) return LAUNCH_SCRIPT.value
      try { return window.sessionStorage.getItem(SCRIPT_STORE_KEY) || '' } catch { return '' }
    }
    function saveScript(value) {
      LAUNCH_SCRIPT.value = value ? String(value) : ''
      try {
        if (value) window.sessionStorage.setItem(SCRIPT_STORE_KEY, String(value))
        else window.sessionStorage.removeItem(SCRIPT_STORE_KEY)
      } catch {}
    }

    function readTasks() {
      return (LAUNCH_TASKS.get('launch') || []).slice()
    }

    function saveTasks(list) {
      LAUNCH_TASKS.set('launch', (list || []).slice(0, 30))
    }

    function openSessionById(ctx, sessionId) {
      try {
        const uiWorkspace = getService(ctx, 'uiWorkspace')
        if (uiWorkspace && typeof uiWorkspace.openSession === 'function') {
          uiWorkspace.openSession(sessionId)
          return true
        }
      } catch {}
      return false
    }

    const KIND_LABEL = { asset: '资产', story: '分镜', both: '资产+分镜', full: '一键成片', test: '小样测试', next: '继续推进' }

    /* v3 开工五问的项目配置：风格 / 画幅 / 视频画质 / 装箱档 / 档位模式。
       画质档位按 model_caps 实查（Seedance 2.5：4k / 480p / 720p / 1080p）。 */
    const V3_STYLE = [['real', '仿真人'], ['3d', '3D 漫剧']]
    const V3_RATIO = [['9:16', '竖屏 9:16'], ['16:9', '横屏 16:9']]
    const V3_RESOLUTION = [['480p', '480p'], ['720p', '720p'], ['1080p', '1080p'], ['4k', '4K']]
    const V3_PACK = [['20-30', '20–30s'], ['10-15', '≤15s']]
    const V3_TIER = [['premium', '精品'], ['standard', '常规'], ['downmarket', '下沉']]
    const V3_CONFIG_DEFAULT = { style: 'real', ratio: '9:16', resolution: '720p', packMode: '20-30', tierMode: 'standard' }
    const V3_CONFIG_KEYS = Object.keys(V3_CONFIG_DEFAULT)
    /* 首页开工必选项：五组都选过才允许下发（2026-12-03 用户令） */
    const CONFIG_GROUPS = [
      ['style', '风格', V3_STYLE],
      ['ratio', '画幅', V3_RATIO],
      ['resolution', '画质', V3_RESOLUTION],
      ['packMode', '装箱', V3_PACK],
      ['tierMode', '档位', V3_TIER],
    ]

    function readV3Config() {
      const out = { ...V3_CONFIG_DEFAULT }
      try {
        const doc = JSON.parse(readPref('v3config', '') || 'null')
        if (doc && typeof doc === 'object') {
          for (const key of V3_CONFIG_KEYS) if (doc[key]) out[key] = String(doc[key])
        }
      } catch {}
      return out
    }

    /* 用项目 _config.json 覆盖一份配置；缺的字段保留原值 */
    function configFromDoc(doc, base) {
      const next = { ...(base || readV3Config()) }
      if (!doc || typeof doc !== 'object') return next
      const video = doc.video && typeof doc.video === 'object' ? doc.video : {}
      if (doc.style === 'real' || doc.style === '3d') next.style = doc.style
      const ratio = String(video.ratio || doc.aspect || '')
      if (ratio === '9:16' || ratio === '16:9') next.ratio = ratio
      if (video.resolution) next.resolution = String(video.resolution)
      if (video.pack_mode === '20-30' || video.pack_mode === '10-15') next.packMode = video.pack_mode
      if (['premium', 'standard', 'downmarket'].includes(doc.tier_mode)) next.tierMode = doc.tier_mode
      return next
    }

    function v3ConfigBlock(config) {
      const style = config.style === '3d' ? '3D 漫剧' : '仿真人'
      const ratio = config.ratio === '16:9' ? '16:9 横屏' : '9:16 竖屏'
      const pack = config.packMode === '10-15' ? '每组折算后 15s 以内（10–15s）' : '每组折算后 20–30s'
      const tier = config.tierMode === 'premium'
        ? '精品（全剧卡前）'
        : config.tierMode === 'downmarket' ? '下沉世情（全剧卡后）' : '常规（1–10 集卡前、第 11 集起卡后）'
      const lines = [
        '【项目配置（开工五问，已在监工台定好，不要再问）】',
        `- 风格：${style}｜_config.json.style = ${config.style}`,
        `- 项目画幅：${ratio}｜_config.json.video.ratio = ${config.ratio}`,
        `- 视频画质：${config.resolution}｜_config.json.video.resolution = ${config.resolution}`,
        `- 装箱档：${pack}｜_config.json.video.pack_mode = ${config.packMode}`,
        `- 档位模式：${tier}｜_config.json.tier_mode = ${config.tierMode}`,
      ]
      if (config.style === 'real' && config.ratio === '16:9') {
        lines.push('- 仿真人 + 16:9 走抖音短视频分镜路线：稿内按 G 组装，不折算、不装箱，装箱档与档位不适用。')
      }
      lines.push('若与项目 _config.json 现值不一致，以上面为准并按 manju-v3 更新配置；已封存的导演稿不动。')
      return lines.join('\n')
    }

    /* 监工范围：首页派哪种活，监工台就只盯哪一段；「一键成片 / 继续推进」= 全流程 */
    const WATCH_SCOPES = [['full', '全流程'], ['asset', '资产段'], ['story', '分镜段'], ['both', '资产+分镜']]
    const SCOPE_LABEL = { full: '全流程', asset: '资产段', story: '分镜段', both: '资产+分镜' }
    const STEP_SCOPE = { '提示词': 'asset', '资产图': 'asset', '分镜': 'story', '封存': 'story', '台词审核': 'story', '分组': 'story', '场景': 'full', '视频节点': 'full', '成片': 'full' }

    function scopeIn(scope, group) {
      if (!scope || scope === 'full') return true
      if (scope === 'both') return group === 'asset' || group === 'story'
      return group === scope
    }
    function scopeForKind(kind) {
      if (kind === 'asset' || kind === 'story' || kind === 'both') return kind
      return 'full'
    }
    /* 监工范围的存取 key：按规范化路径（斜杠/大小写统一）——派活时给的是 D:/…，扫回来是 D:\…，不归一就存不到一起 */
    function scopeKeyOf(project) {
      return String(project || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
    }
    function readScope(project) {
      const raw = String(project || '')
      const norm = scopeKeyOf(raw)
      // 先读归一化 key；再兼容旧版按原样路径（含反斜杠/大写盘符）存的老 key
      const candidates = [
        'scope:' + norm,
        'scope:' + raw,
        'scope:' + raw.replace(/\\/g, '/'),
        'scope:' + norm.replace(/^([a-z]):/, (m, drive) => drive.toUpperCase() + ':'),
      ]
      for (const key of candidates) {
        const value = readPref(key, '')
        if (SCOPE_LABEL[value]) return value
      }
      return 'full'
    }

    /* 问题/下一步归段：先认后段（场景/视频/成片），再认分镜，最后落到资产，避免「场景资产」被算进资产段 */
    const ISSUE_STAGE = [
      ['full', /场景|coverage|p3g|p4s|站位|视频|成片|像素验收|节点/],
      ['story', /分镜|封存|台词|导演稿|seal|④c|分组/],
      ['asset', /资产|提示词|核对|音色|试跑|p2|p3a|p3b|配对|多状态|画报|三视图|合图|预算|角色/],
    ]
    function stageOfText(text) {
      const value = String(text || '')
      for (const [group, re] of ISSUE_STAGE) if (re.test(value)) return group
      return 'full'
    }

    /* 继续推进：首页「继续推进」和监工台「读盘续跑完整流程」共用同一段指令 */
    function continuePrompt(project, config) {
      const cfg = config || readV3Config()
      return `【继续推进】\n项目：${project}\n\n${v3ConfigBlock(cfg)}\n\n先读磁盘判断当前阶段（01_总表 / 02_提示词 / 03_设定图 / 04_精修 / 05_多状态 / 06_分镜 / 07_音色 / 08_成片 / _jobs / _jobs/_stage.json 若有），按 manju-v3 从当前进度**继续推进到 v3 规定停点**：\n1. 资产未终态 → 继续资产段（提示词/核对/试跑/p3a/p3b，run_jobs.py --parallel 4）；\n2. 资产终态但分镜未全 → 按 v3 分镜段并发规则（断点切组，写 _jobs/storyboard/组表.json）写分镜；\n3. 分镜封存后 → 场景 coverage（首状态 Image 16:9＋p3g 清理扩 21:9、后续 p3b/p2b Seedream 直出 21:9）→ p4s 站位图（默认 21:9）→ 音色 → 全量建节点；\n4. 节点齐了 → 视频生成（审核不通过删节点重建，不重试）；\n5. 成片合成（merge_episodes 默认重编码）。\n\n**停点**：全流程只按 v3 两个停点——开工五问已在监工台点过，实际只剩**首轮资产终态确认**；确认后一路做到成片，分镜、建节点、跑视频、成片都不停。每阶段写 _jobs/决策记录.md 与 _jobs/接续.md，跑完给实测清单（张数/组数/失败隔离）。`
    }

    /* ---------------------------------------------------------------- 首页：拖入剧本 → 一键派活 */
    /** 剧名归一：去标点空格、去“正文/全集/剧本”等后缀，用于宽松匹配等待中的项目目录 */
    function normProjectName(value) {
      let name = String(value || '').split(/[\\/]/).pop() || ''
      name = name.replace(/[《》「」【】()（）<>:：,，、.。!！?？'"“”‘’·\s_-]/g, '')
      name = name.replace(/(正文|全集|全本|剧本|文本|原稿|成稿|docx|txt|md)$/i, '')
      return name.toLowerCase()
    }

    function looseProjectMatch(candidatePath, targetPath) {
      const a = normProjectName(candidatePath)
      const b = normProjectName(targetPath)
      if (!a || !b) return false
      return a === b || a.startsWith(b) || b.startsWith(a) || a.includes(b) || b.includes(a)
    }

    function LaunchView({ project, onDispatched }) {
      const ctx = PLUGIN_CTX.ctx
      const [script, setScript] = useState(() => readScript())
      const [dragOver, setDragOver] = useState(false)
      const [log, setLog] = useState([])
      const [busy, setBusy] = useState('')
      const [testEps, setTestEps] = useState('3')
      const [toast, setToast] = useState(null)
      const [tasks, setTasks] = useState(() => readTasks())
      const [cfg, setCfg] = useState({})
      const [touched, setTouched] = useState({})
      const [cfgSource, setCfgSource] = useState('')
      const [gateFlash, setGateFlash] = useState(false)
      const cfgRowRef = useRef(null)

      // 点“下发”但五问没选完：把配置行闪出来并滚到视野中间，别让用户以为按钮坏了
      function flashConfigRow() {
        setGateFlash(true)
        try { cfgRowRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }) } catch {}
        window.setTimeout(() => setGateFlash(false), 1800)
      }

      // 项目 _config.json 里已有的值：一键全部采用（不是替用户选，是复用项目现值）
      function adoptCfg() {
        setTouched((prev) => {
          const next = { ...prev }
          for (const [key] of activeGroups) if (cfg[key] != null) next[key] = true
          return next
        })
        showToast('已采用项目现值：' + activeGroups.filter(([k]) => cfg[k] != null).map(([, label]) => label).join('、'), 'ok')
      }

      // 路线判定：仿真人 + 16:9 → 抖音短视频 G 稿路线（不折算、不装箱）
      const liyuanxiuRoute = cfg.style === 'real' && cfg.ratio === '16:9'
      // v3 2026-12-03：real+16:9 也照样问五问、照样写配置；装箱档/档位只是不适用
      const activeGroups = CONFIG_GROUPS
      // 开工必选项：按路线要求的组，全都选过才允许下发任务
      const missingChoices = activeGroups.filter(([key]) => !touched[key]).map(([, label]) => label)
      const configReady = missingChoices.length === 0
      const gateHint = configReady ? '开工必选项已齐，可以下发' : `开工必选项还差：${missingChoices.join('、')}（选完才能下发）`

      function showToast(text, kind) {
        setToast({ text, kind: kind || 'ok' })
        window.setTimeout(() => setToast(null), 6000)
      }

      function rememberTask(kind, sessionId) {
        const list = [{ at: new Date().toLocaleString(), kind, project: targetProject || project, sessionId }, ...readTasks()].slice(0, 30)
        saveTasks(list)
        setTasks(list)
        reportTask(kind, sessionId)
      }

      // 只给 Host 的 /runners 用：判断「本台派给这个项目的会话还在不在跑」；不再参与首页记录展示
      function reportTask(kind, sessionId) {
        try {
          fetch(`${JAPI}/task`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ project: targetProject || project, kind, sessionId }),
          }).catch(() => {})
        } catch {}
      }

      // 选中项目后，把它的 _config.json 读出来当「建议值」填进配置行；但不算已选，五问必须逐组点一下确认
      useEffect(() => {
        let alive = true
        setCfgSource('')
        setCfg({})
        setTouched({})
        if (!project) return () => { alive = false }
        jTextGet(joinProject(project, '_config.json'))
          .then((text) => {
            if (!alive) return
            const doc = JSON.parse(text)
            const video = doc && typeof doc.video === 'object' && doc.video ? doc.video : {}
            const next = {}
            if (doc.style === 'real' || doc.style === '3d') next.style = doc.style
            const ratio = String(video.ratio || doc.aspect || '')
            if (ratio === '9:16' || ratio === '16:9') next.ratio = ratio
            if (video.resolution) next.resolution = String(video.resolution)
            if (video.pack_mode === '20-30' || video.pack_mode === '10-15') next.packMode = video.pack_mode
            if (['premium', 'standard', 'downmarket'].includes(doc.tier_mode)) next.tierMode = doc.tier_mode
            if (!alive) return
            setCfg(next)
            setCfgSource(Object.keys(next).length ? '项目现值已带入（点一下才算选）' : '新项目 · 还没 _config.json，五问要你选')
          })
          .catch(() => {
            if (alive) setCfgSource('新项目 · 还没 _config.json，五问要你选')
          })
        return () => { alive = false }
      }, [project])

      const push = (line) => setLog((prev) => [{ at: new Date().toLocaleTimeString(), line }, ...prev].slice(0, 30))
      const scriptLabel = script ? script.split(/[\\/]/).pop() : ''
      // 导入剧本 = 在项目根下按剧本名建新项目；没导入剧本 = 对当前选中项目派活
      const projectRoot = parentPathOf(project) || PROJECT_ROOT_FALLBACK
      const newProjectTitle = script ? deriveProjectTitle(script) : ''
      const targetProject = script ? `${projectRoot}/${newProjectTitle}` : project
      const projectLine = script
        ? `项目：${targetProject}（**新建项目**：目录不存在就先按 manju-v3 init_project 建项目与 _config.json，配置用上面五问；再从 ① 提取总表开始）`
        : `项目：${project}`

      function pathOfFile(file) {
        try {
          const api = window.__DSH_HOST_PATHS__
          if (api && typeof api.pathFor === 'function') return String(api.pathFor(file) || '')
        } catch {}
        try { return String(file.path || '') } catch {}
        return ''
      }

      function onDrop(event) {
        event.preventDefault()
        setDragOver(false)
        const file = event.dataTransfer?.files?.[0]
        if (!file) return
        const path = pathOfFile(file)
        if (path) {
          setScript(path)
          saveScript(path)
          // 新剧本 = 新项目：五问清空重新选，也不带老项目的建议值
          setCfg({})
          setTouched({})
          push('已接收剧本：' + path + '；会按剧本名建新项目，开工五问请逐项确认')
        } else {
          push('拖入成功但拿不到绝对路径（浏览器限制），请在下方手动填剧本路径')
        }
      }

      function clearScript() {
        setScript('')
        saveScript('')
        setCfg({})
        setTouched({})
        push('已清除剧本：之后下发按当前选中项目走，不再建新项目')
      }

      function assetPrompt() {
        return `【帮我做资产】\n${projectLine}\n剧本：${script || '（项目目录内剧本，见 00_剧本.txt）'}\n\n${v3ConfigBlock(cfg)}\n\n按 manju-v3 资产段做：\n1. 先确认/补全 01_总表（状态号与角色形象定义冻结，后面不许改编号）；\n2. 设计定稿 → 首状态提示词（asset_prompts.py，不许手写剧情）→ check_prompts → review 核对；\n3. 试跑 p2/p3a（Lib Image 2.6 Pro / 2K / 16:9；2026-12-06 起画报 count=1），批量并发：run_jobs.py --parallel 4；\n4. 先跑 asset_tier.py --apply 写 45 号档位（主角及主要配角/配角/龙套/群演）；龙套/群演走 build_light_jobs.py（只出清理画报/群像，不出三视图/合图）；换装整套变的标 full_change，走 p2x 新画报 → p3x 两参考两段式；然后 p3b 多状态（配对表 pair.py init + check；非首状态提示词 asset_prompts.py --sid <sid> --state）；\n5. 审核拦截按 v3：图片/音色原样重提 1 次，仍拦截按「审核拦截改写」改到通过，非角色最多 5 轮（未成年/性/极端血腥 2 轮）；角色资产卡审转子任务、只改语法、不设上限；\n6. 只写 02_提示词 / 03_设定图 / 04_精修 / 05_多状态，不碰 06_分镜；\n7. 资产到成功/失败/跳过终态后出「资产汇总+音色试听」等用户确认（停点②，这是本段末）；写 _jobs/接续.md：提示词数、图数、失败隔离、合图是否齐。\n\n付费：试跑先跑后报；全量出图前报张数。`
      }

      function storyboardPrompt() {
        return `【帮我出分镜】\n${projectLine}\n剧本：${script || '（项目目录内剧本，见 00_剧本.txt）'}\n\n${v3ConfigBlock(cfg)}\n\n按 manju-v3 分镜段做：\n1. 读 01_总表 的状态号与角色形象定义（只读，不许改编号）；\n2. 按 _config.style 与 video.ratio 选分镜路线（real 9:16 → 1024；3d → 1026；real 16:9 → 抖音短视频 G 稿）；\n3. 按 v3 分镜段并发规则：先按集间天然断点切组（A 场次不接、B 时空重置必须，C 人物组合变化分档）；断点切不到 min(16, 集数//5) 组时按 34 三-b 强制补齐（breakpoints.py --fill 默认开；强切点组头写「无」、不等上一集），组内逐集、本集过门禁才派下一集，组间并行；并发上限取当前 Host 的 maxActiveSubagents；切完写 _jobs/storyboard/组表.json（breakpoints.py --write）；\n4. 每批落 06_分镜/EPxx.md；全部写完先做 ④d 强切点接戏回修（按组表 forced_cut 逐条补，只改开场接戏，回修完再封存），再 seal --ep all → verify；\n5. 只写 06_分镜，不碰 02–05；\n6. 结束写 _jobs/接续.md：各链写到第几集、封存状态、剩余集数。\n\n分镜只写文本，不建节点、不跑视频。本段做到封存+分组即到界（这是任务边界，不是 v3 流程停点）；用户手工改稿走 storyboard.py rebaseline。`
      }

      function testPrompt() {
        const n = Math.max(1, Math.min(10, Number(testEps) || 3))
        return `【测试跑：前 ${n} 集全流程】\n${projectLine}\n剧本：${script || '（项目目录内剧本，见 00_剧本.txt）'}\n\n${v3ConfigBlock(cfg)}\n\n只做前 ${n} 集（EP01–EP0${n}）的端到端测试，跑完停下等我验片：\n1. 资产：总表冻结 → 设计定稿 → 提示词核对 → 试跑 → 前 ${n} 集涉及角色/场景的首状态与多状态；\n2. 分镜：只写 EP01–EP0${n}，按集派（集内逐场），过门禁、封存；\n3. 场景：只出前 ${n} 集用到的空间机位源图，首状态 p3g 清理、后续 p3b/p2b Seedream 直出；\n4. 音色：前 ${n} 集开口角色；\n5. p4s 站位图 + 建节点 + 跑视频：只建/只跑 EP01–EP0${n}（视频审核不通过删节点重建）；\n6. 成片：前 ${n} 集用 merge_episodes 重编码合成。\n\n这是测试跑：控制张数、控制成本，出问题记录到 _jobs/决策记录.md；跑完给一张实测清单（资产图张数、视频组数、成片数、失败隔离）。\n付费：出图/视频前先报数。`
      }

      function fullPrompt() {
        return `【一键成片】\n${projectLine}\n剧本：${script || '（项目目录内剧本，见 00_剧本.txt）'}\n\n${v3ConfigBlock(cfg)}\n\n按 manju-v3 全流程跑到成片：\n1. 资产段：总表冻结 → 设计定稿 → asset_tier.py --apply 判 45 号档位（龙套/群演走 build_light_jobs.py，不出三视图/合图）→ 提示词核对 → 试跑 → p3a/p3b 全量（Lib Image 2.6 Pro；run_jobs.py --parallel 4；审核拦截：图片/音色原样 1 次+最多 5 轮改写，角色资产卡审转任务不设上限）；\n2. 分镜段：按断点切组写全剧；断点不够按 16 路强制补齐（强切点跑完统一 ④d 接戏回修）→ seal → verify；\n3. 场景：space.py coverage → 逐空间机位源图 → 首状态 p3g 清理并扩 21:9、后续 p3b/p2b Seedream 直出 21:9 → 像素验收 → p4s 站位图（21:9，旧项目 plate_ratio 16:9 的仍 16:9）；\n4. 音色：全剧音色卡与绑定，补 07_音色/voices.json；\n5. 建节点：全剧 build_video_nodes，缺参考的照建但列清单，不许静默；\n6. 视频：按组提交生成；审核不通过不重试、删节点重建后重提；\n7. 成片：EP 用 merge_episodes 重编码合成 + 终审。\n\n停点：只有首轮资产终态确认（开工五问已在监工台点过）；确认后全剧分镜、建节点、全量视频、成片连续跑，不再停。每阶段写 _jobs/决策记录.md 与 _jobs/接续.md。`
      }

      async function launch(kind, prompts) {
        if (!project && !script) { showToast('先选项目，或把剧本拖进来（会按剧本建新项目）', 'err'); return }
        // 之前被「移出监工台」过 = 上次做得不好：重头再来（旧产物归档，从①重跑）
        try {
          const target = targetProject || project
          if (target) {
            const forgotten = await jGet('/forgotten').catch(() => ({ projects: [] }))
            const hitForgotten = (forgotten.projects || []).some((item) => normProjectName(item) === normProjectName(target))
            if (hitForgotten) {
              const res = await jPost('/reset-project', { project: target }).catch(() => null)
              if (res && res.ok) {
                push('该项目之前被移出过监工台 → 已归档旧产物，从头开始：' + (res.moved || []).join('、'))
                await jPost('/unforget', { project: target }).catch(() => null)
              }
            }
          }
        } catch {}

        if (!configReady) {
          flashConfigRow()
          showToast('还差必选项：' + missingChoices.join('、') + ' → 点上方「项目配置」那几组小胶囊，选完按钮才生效', 'warn')
          return
        }
        setBusy(kind)
        const list = Array.isArray(prompts) ? prompts : [prompts]
        push(kind === 'both' ? '并行开两个会话：资产 + 分镜…' : '开新会话投指令…')
        const results = list.length > 1 ? await launchManyInNewSessions(ctx, list) : [await launchInNewSession(ctx, list[0])]
        results.forEach((r, index) => {
          const name = list.length > 1 ? (index === 0 ? '资产' : '分镜') : KIND_LABEL[kind] || kind
          if (r.ok) {
            rememberTask(index === 0 || list.length === 1 ? kind : (index === 0 ? 'asset' : 'story'), r.sessionId)
            push(`${name}会话已开：${r.sessionId}`)
          } else {
            push(`${name}会话没开成：${(r.reasons || []).join('；')}`)
          }
        })
        const ids = results.filter((r) => r.ok).map((r) => r.sessionId)
        if (ids.length > 1 && new Set(ids).size !== ids.length) {
          showToast('注意：两个任务落进了同一个会话（' + ids[0].slice(0, 8) + '），没有真正分开', 'err')
        }
        const okCount = results.filter((r) => r.ok).length
        if (okCount === results.length) {
          showToast(kind === 'both' ? '两个任务已下发，正在并行跑' : `任务已下发（${KIND_LABEL[kind] || kind}）`, 'ok')
        } else if (okCount) {
          showToast(`部分下发成功（${okCount}/${results.length}）`, 'warn')
        } else {
          showToast('下发失败：' + (results[0]?.reasons || []).join('；'), 'err')
        }
        setBusy('')
        // 下发成功就切到监工台，并按这次派活的种类只盯对应那一段（一键成片/小样测试 = 全流程）
        if (okCount > 0 && typeof onDispatched === 'function') {
          onDispatched({
            scope: scopeForKind(kind === 'test' ? 'full' : kind),
            project: targetProject,
            kind,
            scriptName: script ? script.split(/[\\/]/).pop() : '',
            sessionIds: results.filter((r) => r.ok).map((r) => r.sessionId),
          })
        }
      }

      const bigBtn = { minHeight: 46, padding: '9px 20px', fontSize: 13.5, fontWeight: 600, borderRadius: 10, letterSpacing: '0.3px' }

      // v3 开工五问配置行：小胶囊，选中填色；读到的项目配置算已选，没选过的组标 *
      const chipSet = (key, options) => h('div', { style: { display: 'flex', gap: 3, flex: '0 0 auto' } }, options.map(([value, label]) => {
        const on = Boolean(touched[key]) && String(cfg[key]) === String(value)
        const suggested = !touched[key] && cfg[key] != null && String(cfg[key]) === String(value)
        return h('button', {
          key: `${key}-${value}`,
          type: 'button',
          className: 'sd-btn',
          title: suggested ? `${label}（项目现值，点一下确认）` : label,
          'aria-pressed': on,
          onClick: () => {
            setCfg((prev) => ({ ...prev, [key]: value }))
            setTouched((prev) => ({ ...prev, [key]: true }))
          },
          style: {
            height: 24, minHeight: 24, padding: '0 9px', borderRadius: 7, fontSize: 11.5, lineHeight: '22px',
            background: on ? 'rgba(91,140,255,.26)' : 'transparent',
            border: `1px ${suggested ? 'dashed' : 'solid'} ${on ? 'rgba(91,140,255,.55)' : suggested ? 'rgba(127,127,127,.55)' : 'rgba(127,127,127,.22)'}`,
            color: 'inherit', opacity: on ? 1 : suggested ? 0.8 : 0.62,
          },
        }, label)
      }))
      const chipGroup = (title, key, options) => h('div', { style: { display: 'flex', alignItems: 'center', gap: 5, flex: '0 0 auto' } },
        h('span', {
          title: touched[key] ? '' : '必选项：还没选',
          style: { fontSize: 11, opacity: touched[key] ? 0.5 : 0.9, color: touched[key] ? 'inherit' : 'var(--mj-warn)' },
        }, title + (touched[key] ? '' : ' *')),
        chipSet(key, options))

      const canDispatch = configReady && !busy
      const gateTitle = configReady ? undefined : '先选完开工必选项，才能下发'

      const hero = h('div', {
        style: {
          display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
          gap: 30, height: 'calc(100vh - 120px)', minHeight: 600, overflow: 'auto',
          padding: '12px 16px 56px', boxSizing: 'border-box',
        },
      },
        h('img', {
          src: `${JAPI}/logo?v=20261203b`,
          alt: '澜川剧场',
          style: {
            width: 'clamp(200px, 34vh, 380px)', height: 'clamp(200px, 34vh, 380px)',
            flex: '0 0 auto', objectFit: 'contain',
            opacity: 0.95, filter: 'drop-shadow(0 8px 28px rgba(0,0,0,.4))',
            marginBottom: 6,
          },
        }),
        h('div', {
          onDragOver: (e) => { e.preventDefault(); setDragOver(true) },
          onDragLeave: () => setDragOver(false),
          onDrop,
          style: {
            width: 'min(880px, 90%)', minHeight: 156, borderRadius: 18,
            border: `2px dashed ${dragOver ? 'rgba(91,140,255,.85)' : 'rgba(127,127,127,.42)'}`,
            background: dragOver ? 'color-mix(in srgb, #5b8cff 12%, transparent)' : 'rgba(127,127,127,.05)',
            display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 8,
            padding: 16, boxSizing: 'border-box', transition: 'border-color .15s, background .15s',
          },
        },
          h('div', { style: { fontSize: 17, fontWeight: 650 } }, scriptLabel || '把剧本拖到这里'),
          scriptLabel
            ? h('div', { style: { display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1 } },
                h('div', { style: { fontSize: 12.5, opacity: 0.78, textAlign: 'center', lineHeight: 1.7 } }, `新项目：${newProjectTitle}`),
                h('div', { style: { opacity: 0.5, fontSize: 10.5, textAlign: 'center', wordBreak: 'break-all' } }, targetProject),
                h('button', {
                  type: 'button',
                  className: 'sd-btn ghost',
                  title: '清掉剧本，之后按当前选中项目派活',
                  style: { height: 20, minHeight: 20, padding: '0 8px', fontSize: 10.5, marginTop: 2 },
                  onClick: (event) => { event.stopPropagation(); clearScript() },
                }, '清除剧本（改派当前项目）'))
            : h('div', { style: { fontSize: 12.5, opacity: 0.65, textAlign: 'center', lineHeight: 1.8 } },
                '支持 .txt / .docx / .md｜导入后会按剧本名在项目根下建新项目'),

        ),
        h('div', {
          ref: cfgRowRef,
          style: {
            width: 'min(880px, 90%)', display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
            padding: gateFlash ? '9px 14px' : '7px 12px', borderRadius: 12,
            background: gateFlash ? 'rgba(224,162,60,.14)' : 'rgba(127,127,127,.05)',
            border: gateFlash ? '2px solid rgba(224,162,60,.85)' : '1px solid rgba(127,127,127,.14)',
            transition: 'border-color .2s, background .2s',
          },
        },
          h('span', { style: { fontSize: 11.5, opacity: 0.55, letterSpacing: 1, flex: '0 0 auto' } }, '项目配置'),
          activeGroups.map(([key, label, options]) => h('span', { key }, chipGroup(label, key, options))),
          liyuanxiuRoute
            ? h('span', {
                title: '仿真人 + 16:9 自动走抖音短视频分镜：稿内 G 组装，不折算、不装箱；装箱档/档位照样选、照样写配置，只是不适用',
                style: { fontSize: 11, color: 'var(--mj-ok)', opacity: 0.9, whiteSpace: 'nowrap' },
              }, '抖音短视频路线：自动装箱 · 无装箱档/档位')
            : null,
          Object.keys(cfg).length && !configReady
            ? h('button', {
                type: 'button', className: 'sd-btn', title: '项目 _config.json 里已经有值：一次性全部采用',
                style: { height: 24, minHeight: 24, padding: '0 10px', fontSize: 11.5, borderRadius: 7, background: 'rgba(63,191,143,.22)', border: '1px solid rgba(63,191,143,.5)' },
                onClick: adoptCfg,
              }, '采用项目现值')
            : null,
          cfgSource
            ? h('span', { title: cfgSource, style: { fontSize: 10.5, opacity: 0.42, whiteSpace: 'nowrap' } }, cfgSource)
            : null,
        ),
        // 开工必选提示放在左侧三个下发按钮的正上方
        h('div', { style: { width: 'min(880px, 90%)', display: 'flex', flexDirection: 'column', gap: 6 } },
          h('div', { style: { display: 'flex', gap: 14, flexWrap: 'wrap', alignItems: 'baseline' } },
            h('div', {
              style: {
                fontSize: 11, fontWeight: 600, letterSpacing: '0.3px',
                color: configReady ? 'var(--mj-ok)' : 'var(--mj-warn)',
              },
              title: configReady ? '五问都选完了，可以下发' : '五问没选完不能下发',
            }, gateHint),
            h('div', { style: { fontSize: 11, opacity: 0.55 }, title: script ? targetProject : project },
              script ? `下发目标：新项目 ${newProjectTitle}` : `下发目标：当前项目 ${baseName(project) || '（未选）'}`)),
          h('div', { style: { display: 'flex', gap: 14, alignItems: 'stretch', flexWrap: 'wrap' } },
            h('div', { style: { display: 'flex', gap: 10, flex: '1 1 auto', flexWrap: 'wrap' } },
              h('button', { type: 'button', className: 'sd-btn', title: gateTitle, style: { ...bigBtn, opacity: configReady ? 1 : 0.5, background: 'color-mix(in srgb, #3fbf8f 26%, transparent)', border: '1px solid color-mix(in srgb, #3fbf8f 55%, transparent)' }, disabled: !canDispatch, onClick: () => launch('story', storyboardPrompt()) }, busy === 'story' ? '开会话中…' : '帮我出分镜'),
              h('button', { type: 'button', className: 'sd-btn', title: gateTitle, style: { ...bigBtn, opacity: configReady ? 1 : 0.5, background: 'color-mix(in srgb, #5b8cff 30%, transparent)', border: '1px solid color-mix(in srgb, #5b8cff 62%, transparent)' }, disabled: !canDispatch, onClick: () => launch('asset', assetPrompt()) }, busy === 'asset' ? '开会话中…' : '帮我做资产'),
              h('button', { type: 'button', className: 'sd-btn', title: gateTitle, style: { ...bigBtn, opacity: configReady ? 1 : 0.5, background: 'color-mix(in srgb, #e0a23c 26%, transparent)', border: '1px solid color-mix(in srgb, #e0a23c 58%, transparent)' }, disabled: !canDispatch, onClick: () => launch('both', [assetPrompt(), storyboardPrompt()]) }, busy === 'both' ? '并行开会话中…' : '两个都要（并发）'),
            ),
            h('button', { type: 'button', className: 'sd-btn', title: gateTitle, style: {
              ...bigBtn, minWidth: 150, opacity: configReady ? 1 : 0.5,
              background: 'linear-gradient(180deg, rgba(255,255,255,.16), rgba(255,255,255,.06))',
              color: 'inherit',
              border: '1px solid rgba(255,255,255,.30)',
              boxShadow: '0 4px 16px rgba(0,0,0,.28), inset 0 1px 0 rgba(255,255,255,.22)',
              backdropFilter: 'blur(10px)',
              letterSpacing: '1px',
            }, disabled: !canDispatch, onClick: () => launch('full', fullPrompt()) }, busy === 'full' ? '开会话中…' : '一键成片'),
          ),
        ),
        h('div', {
          style: {
            width: 'min(880px, 90%)', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
            padding: '10px 14px', borderRadius: 12, fontSize: 12.5,
            background: 'rgba(127,127,127,.06)', border: '1px solid rgba(127,127,127,.16)',
          },
        },
          h('span', { style: { opacity: 0.62, fontWeight: 600, letterSpacing: '1px' } }, '小样测试'),
          h('span', { style: { opacity: 0.72 } }, '只跑前'),
          h('input', {
            type: 'text',
            inputMode: 'numeric',
            value: testEps,
            onChange: (e) => setTestEps(e.target.value.replace(/[^0-9]/g, '').slice(0, 2)),
            onBlur: () => setTestEps(String(Math.max(1, Math.min(10, Number(testEps) || 3)))),
            title: '测试集数（1–10）',
            style: {
              width: 42, height: 30, padding: '0 6px', borderRadius: 8,
              background: 'rgba(0,0,0,.32)', border: '1px solid rgba(255,255,255,.16)',
              color: 'inherit', fontSize: 13.5, fontWeight: 600, textAlign: 'center',
              boxSizing: 'border-box', outline: 'none',
            },
          }),
          h('div', { style: { display: 'flex', gap: 4 } },
            [2, 3, 5, 10].map((n) => h('button', {
              key: 'q' + n,
              type: 'button',
              className: 'sd-btn ghost',
              title: `只跑前 ${n} 集`,
              onClick: () => setTestEps(String(n)),
              style: {
                minWidth: 26, height: 24, padding: '0 6px', borderRadius: 6, fontSize: 11,
                opacity: String(n) === String(testEps) ? 1 : 0.6,
                background: String(n) === String(testEps) ? 'rgba(91,140,255,.28)' : 'transparent',
              },
            }, String(n))),
          ),
          h('span', { style: { opacity: 0.72 } }, '集：资产 → 分镜 → 场景 → 视频 → 成片'),
          h('button', {
            type: 'button', className: 'sd-btn', title: gateTitle,
            style: { ...bigBtn, minHeight: 34, padding: '6px 14px', fontSize: 12.5, marginLeft: 'auto', opacity: configReady ? 1 : 0.5 },
            disabled: !canDispatch,
            onClick: () => launch('test', testPrompt()),
          }, busy === 'test' ? '开会话中…' : `开始测试（前 ${Math.max(1, Math.min(10, Number(testEps) || 3))} 集）`),
        ),
        tasks.length
          ? h('div', { style: { width: 'min(880px, 90%)', display: 'flex', flexDirection: 'column', gap: 6 } },
              h('div', { style: { fontSize: 11.5, opacity: 0.55, letterSpacing: 1 } }, '已下发任务'),
              tasks.slice(0, 6).map((task, index) => h('div', {
                key: `t${index}`,
                style: {
                  display: 'flex', alignItems: 'center', gap: 8, padding: '6px 10px', borderRadius: 9,
                  background: 'rgba(127,127,127,.06)', border: '1px solid rgba(127,127,127,.14)', fontSize: 12,
                },
              },
                h('span', { style: { fontWeight: 600 } }, KIND_LABEL[task.kind] || task.kind),
                h('span', { style: { opacity: 0.55, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: '1 1 auto' } }, (task.project || '').split(/[\\/]/).pop() + ' · ' + task.at),
                h('button', {
                  type: 'button', className: 'sd-btn ghost', style: { minHeight: 24, padding: '2px 9px', fontSize: 11.5 },
                  onClick: () => { if (!openSessionById(ctx, task.sessionId)) showToast('打不开会话（已结束或插件未就绪）', 'warn') },
                }, '打开会话'),
              )))
          : null,
        log.length
          ? h('div', { style: { width: 'min(880px, 90%)', display: 'flex', flexDirection: 'column', gap: 3, maxHeight: 110, overflow: 'auto' } },
              log.map((item, index) => h('div', { key: `l${index}`, style: { fontSize: 11, opacity: 0.6, fontFamily: 'ui-monospace,Consolas,monospace' } }, `${item.at}  ${item.line}`)))
          : null,
        toast
          ? h('div', {
              style: {
                position: 'fixed', left: '50%', bottom: 34, transform: 'translateX(-50%)', zIndex: 9999,
                padding: '11px 18px', borderRadius: 10, fontSize: 13, fontWeight: 600,
                background: toast.kind === 'err' ? 'rgba(180,60,60,.94)' : toast.kind === 'warn' ? 'rgba(190,150,60,.94)' : 'rgba(45,120,90,.94)',
                color: '#fff', boxShadow: '0 10px 30px rgba(0,0,0,.4)', maxWidth: '80vw',
              },
            }, toast.text)
          : null,
      )

      return hero
    }

    /* ---------------------------------------------------------------- 站位图：每张 + 审查结论 */
    function BlockingView({ project, openPath }) {
      const [items, setItems] = useState([])
      const [note, setNote] = useState('')
      const [sel, setSel] = useState(null)
      const [tick, setTick] = useState(0)
      const api = (path) => `${JAPI}${path}`

      useEffect(() => {
        if (!project) return
        let alive = true
        fetch(api(`/blockings?project=${encodeURIComponent(project)}`))
          .then((r) => r.json())
          .then((d) => { if (!alive) return; setItems(Array.isArray(d.items) ? d.items : []); setNote(d.note || '') })
          .catch((e) => setNote('读站位图失败：' + String(e?.message || e)))
        return () => { alive = false }
      }, [project, tick])

      const media = (file, w) => `${api('/media?path=' + encodeURIComponent(file) + '&w=' + (w || 900))}`
      const badgeOf = (it) => it.verdict === 'pass' ? { cls: 'ok', text: '审过 pass' }
        : it.verdict === 'fail' ? { cls: 'bad', text: '审为 fail' }
          : it.file ? { cls: 'warn', text: '出了没审' } : { cls: '', text: '还没出图' }

      const left = h('div', { style: { minHeight: 0, height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 4 } },
        items.length ? items.map((it) => {
          const b = badgeOf(it)
          return h('button', {
            key: it.jobId, type: 'button',
            className: sel && sel.jobId === it.jobId ? 'sd-btn' : 'sd-btn ghost',
            style: { width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 8, padding: '6px' },
            onClick: () => setSel(it),
          },
            h('span', { style: { fontWeight: 600, fontSize: 12.5 } }, `EP${String(it.ep).padStart(2, '0')} · ${it.code}`),
            h('span', { className: 'sd-sub', style: { flex: '1 1 auto', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' } }, (it.groups || []).join(' ')),
            h('span', { className: `proj-state ${b.cls}` }, b.text))
        }) : h('div', { className: 'sd-empty' }, note || '还没有站位图'),
        h('button', { type: 'button', className: 'sd-btn ghost', style: { marginTop: 8 }, onClick: () => setTick((v) => v + 1) }, '刷新'),
      )

      const right = sel
        ? h('div', { style: { minHeight: 0, height: '100%', display: 'flex', flexDirection: 'column', gap: 8 } },
            h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
              h('b', null, `站位图 ${sel.code}`),
              h('span', { className: 'sd-sub' }, (sel.groups || []).join('、')),
              h('span', { className: 'sd-grow' }),
              sel.file ? h('button', { type: 'button', className: 'sd-btn ghost', onClick: () => openPath(sel.file) }, '在文件夹中打开') : null),
            sel.file
              ? h('img', { src: media(sel.file, 1400), alt: '', style: { maxWidth: '100%', maxHeight: '56vh', objectFit: 'contain', borderRadius: 8, background: '#0d1016' } })
              : h('div', { className: 'sd-empty' }, '这张还没出图'),
            h('div', { style: { overflow: 'auto', flex: '1 1 auto' } },
              h('div', { className: 'sd-sub', style: { whiteSpace: 'pre-wrap', lineHeight: 1.8 } }, sel.note || '（没有审查结论）')),
          )
        : h('div', { className: 'sd-empty' }, '左侧选一张站位图，看图和审查结论')

      return h('div', {
        style: {
          display: 'grid', gridTemplateColumns: '230px minmax(0,1fr)', gap: 10,
          padding: '8px 10px', width: '100%', boxSizing: 'border-box',
          height: 'calc(100vh - 168px)', minHeight: 460, overflow: 'hidden',
        },
      }, left, right)
    }

    /* ---------------------------------------------------------------- 精修分镜脚本：选集 / 编辑 / 保存 */
    /* 布局对齐「修图」页（2026-12-03 用户令）：左树 / 右「概览 + 正文 + 底部按钮」。
       保存＝写盘 + 重封存 + （已分组的集）重分组；节点已建时再点「覆盖到视频节点」。
       用户改稿优先：门禁只记录不拦。 */
    function StoryboardView({ project, openPath }) {
      const [items, setItems] = useState([])
      const [sel, setSel] = useState(null)
      const [text, setText] = useState('')
      const [meta, setMeta] = useState(null)
      const [busy, setBusy] = useState('')
      const [msg, setMsg] = useState('')
      const [msgKind, setMsgKind] = useState('')
      const [log, setLog] = useState('')
      const [tick, setTick] = useState(0)
      const [collapsed, setCollapsed] = useState({})
      const [selGroup, setSelGroup] = useState(null)
      const textRef = useRef(null)
      const textVal = useRef('')
      const autoPicked = useRef(false)
      textVal.current = text

      const api = (path) => `${JAPI}${path}`

      // 项目变了：先清空，再重扫集列表
      useEffect(() => {
        if (!project) return
        setSel(null); setText(''); setMeta(null); setMsg(''); setMsgKind(''); setLog(''); setSelGroup(null)
        setItems([]); autoPicked.current = false
      }, [project])

      useEffect(() => {
        if (!project) return
        let alive = true
        fetch(api(`/storyboards?project=${encodeURIComponent(project)}`))
          .then((r) => r.json())
          .then((d) => {
            if (!alive) return
            const list = Array.isArray(d.items) ? d.items : []
            setItems(list)
            setCollapsed((prev) => {
              const next = { ...prev }
              for (const it of list) if (next[it.ep] === undefined) next[it.ep] = true
              return next
            })
            if (!autoPicked.current && list.length) { autoPicked.current = true; open(list[0].ep) }
          })
          .catch((e) => { if (alive) { setMsgKind('err'); setMsg('读分镜列表失败：' + String(e?.message || e)) } })
        return () => { alive = false }
      }, [project, tick])

      async function open(ep) {
        setSel(ep); setText(''); setMeta(null); setMsg(''); setMsgKind(''); setLog(''); setSelGroup(null)
        try {
          const d = await fetch(api(`/storyboard?project=${encodeURIComponent(project)}&ep=${encodeURIComponent(ep)}`)).then((r) => r.json())
          if (d.error) { setMsgKind('err'); setMsg(d.error); return }
          setText(d.text || ''); setMeta(d)
          setCollapsed((prev) => ({ ...prev, [ep]: false }))
        } catch (e) { setMsgKind('err'); setMsg('读分镜失败：' + String(e?.message || e)) }
      }

      async function save() {
        if (!sel) return
        setBusy('save'); setMsg(''); setMsgKind(''); setLog('')
        try {
          const d = await fetch(api('/storyboard'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ project, ep: sel, text }),
          }).then((r) => r.json())
          if (d.error) { setMsgKind('err'); setMsg(d.error); return }
          const rb = d.rebaseline
          if (!rb) {
            if (meta && meta.groups) {
              setMsgKind('warn')
              setMsg(`已保存 ${sel}（${d.bytes} 字节）。监工台 Host 还是旧版：重启 DSH 后，保存会自动重封存＋重分组。`)
            } else {
              setMsgKind('ok')
              setMsg(`已保存 ${sel}（${d.bytes} 字节，sha ${d.sha256}…）。这一集还没封存：你的版本会成为之后封存的基准。`)
            }
          } else if (rb.ok) {
            const g = rb.groups ? `重分组 ${rb.groups} 组` : '还没到分组阶段（④a 会按你的版本分组）'
            setMsgKind(rb.flags ? 'warn' : 'ok')
            setMsg(rb.flags ? `已保存并重定基准（${g}），但分组带 ${rb.flags} 条 flag，展开日志看过再往下走。` : `已保存并按你的版本重定基准：重封存完成，${g}。`)
            setMeta((m) => (m ? { ...m, groups: rb.groups, nodes: rb.nodes, dirty: false } : m))
          } else {
            const last = String(rb.log || '').split('\n').filter((x) => x.trim()).slice(-3).join(' ／ ')
            setMsgKind('err')
            setMsg(`已保存，但重定基准没完成（exit ${rb.code}）：${last || '看日志'}`)
          }
          if (rb) setLog(rb.log || '')
          setTick((v) => v + 1)
          // 后台刷一次这一集的下游状态（sha / 分组 / 节点 / 手工改稿时间），不动编辑框里的文字
          fetch(api(`/storyboard?project=${encodeURIComponent(project)}&ep=${encodeURIComponent(sel)}`))
            .then((r) => r.json()).then((x) => { if (!x.error) setMeta(x) }).catch(() => {})
        } catch (e) { setMsgKind('err'); setMsg('保存失败：' + String(e?.message || e)) } finally { setBusy('') }
      }

      async function syncNodes() {
        if (!sel) return
        setBusy('nodes'); setMsg(''); setMsgKind(''); setLog('')
        try {
          const d = await fetch(api('/storyboard/nodes'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ project, ep: sel }),
          }).then((r) => r.json())
          if (d.error) { setMsgKind('err'); setMsg(d.error); return }
          for (;;) {
            await new Promise((r) => setTimeout(r, 1500))
            const s = await fetch(api(`/storyboard/nodes-status?id=${encodeURIComponent(d.id)}`)).then((r) => r.json())
            if (s.error) { setMsgKind('err'); setMsg('覆盖失败：' + s.error); return }
            if (s.status === 'running') { setMsg(`覆盖中…（${Math.round((Date.now() - (s.startedAt || Date.now())) / 1000)}s）`); continue }
            setLog(s.log || '')
            if (s.status === 'done') {
              const n = String(s.log || '').split('\n').filter((x) => x.includes('覆盖') && !x.trim().startsWith('ERR')).length
              setMsgKind('ok')
              setMsg(`已把你的版本覆盖到视频节点：${n} 组（不新建、不花积分；已出片的组没动）。`)
              setMeta((m) => (m ? { ...m, dirty: false } : m))
              setTick((v) => v + 1)
              fetch(api(`/storyboard?project=${encodeURIComponent(project)}&ep=${encodeURIComponent(sel)}`))
                .then((r) => r.json()).then((x) => { if (!x.error) setMeta(x) }).catch(() => {})
            } else {
              setMsgKind('err')
              setMsg('覆盖失败：' + String(s.error || '看日志').slice(0, 200))
            }
            break
          }
        } catch (e) { setMsgKind('err'); setMsg('覆盖失败：' + String(e?.message || e)) } finally { setBusy('') }
      }

      // 点组 → 光标跳到正文里那一组的开头（组号行形如「### G1｜」）
      function jumpToGroup(g) {
        setSelGroup(g)
        const ta = textRef.current
        const body = textVal.current
        if (!ta || !body) return
        const num = String(g).replace(/^G0+/i, 'G').replace(/^G/i, '')
        const cands = [`### G${num}｜`, `### G${num} `, `### ${g}｜`]
        let pos = -1
        for (const c of cands) { pos = body.indexOf(c); if (pos >= 0) break }
        if (pos < 0) return
        ta.focus()
        ta.setSelectionRange(pos, pos)
        const line = body.slice(0, pos).split('\n').length - 1
        const total = body.split('\n').length || 1
        ta.scrollTop = Math.max(0, Math.round((ta.scrollHeight - ta.clientHeight) * (line / total)))
      }

      const bigBtn = { minHeight: 42, padding: '10px 20px', fontSize: 13.5, fontWeight: 600, borderRadius: 10 }
      const primaryBtn = {
        ...bigBtn,
        background: 'color-mix(in srgb, #5b8cff 30%, transparent)',
        border: '1px solid color-mix(in srgb, #5b8cff 62%, transparent)',
        boxShadow: '0 2px 10px rgba(70,120,255,.25)',
      }
      const warnBtn = {
        ...bigBtn,
        background: 'color-mix(in srgb, #e0a23c 26%, transparent)',
        border: '1px solid color-mix(in srgb, #e0a23c 58%, transparent)',
      }

      const groupsOf = (it) => (it.ep === sel && meta && meta.groupsDetail && meta.groupsDetail.length ? meta.groupsDetail : (it.groupList || []))
      const detail = (meta && meta.groupsDetail) || []
      const active = detail.find((g) => g.g === selGroup) || null
      const metaLines = sel
        ? text.split('\n').slice(0, 15).map((l) => /^\*\*(.+?)\*\*：(.*)$/.exec(l)).filter(Boolean).slice(0, 6)
        : []

      const left = h('div', {
        style: { minHeight: 0, height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 6, paddingRight: 4 },
      },
        h('div', {
          style: {
            fontSize: 11, letterSpacing: 1, opacity: 0.6, fontWeight: 600,
            padding: '4px 0 2px', borderBottom: '1px solid rgba(127,127,127,.18)', marginBottom: 2,
          },
        }, `分镜脚本 · ${items.length} 集`),
        items.length
          ? items.map((it) => {
              const isCollapsed = collapsed[it.ep] !== false
              const groups = groupsOf(it)
              const nShots = Number(it.shots) || 0
              const nGroups = Number(it.groups) || groups.length || 0
              const nNodes = Number(it.nodes) || 0
              return h('div', { key: it.ep, style: { marginBottom: 6 } },
                h('button', {
                  type: 'button',
                  className: sel === it.ep ? 'sd-btn' : 'sd-btn ghost',
                  style: { width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 6, padding: '4px 6px' },
                  title: it.file,
                  onClick: () => {
                    if (sel === it.ep) setCollapsed((prev) => ({ ...prev, [it.ep]: !isCollapsed }))
                    else open(it.ep)
                  },
                },
                  h('span', { style: { width: 10, flex: '0 0 10px', fontSize: 10, opacity: 0.7 } }, groups.length ? (isCollapsed ? '▸' : '▾') : ''),
                  h('span', { style: { fontWeight: 600, fontSize: 12.5, flex: '0 0 auto' } }, it.ep),
                  h('span', { className: 'sd-sub', style: { flex: '1 1 auto', minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', fontSize: 10.5 } },
                    `${nShots}镜 · ${nGroups}组${nNodes ? ` · 节点${nNodes}` : ''}`),
                  it.dirty
                    ? h('span', { style: { fontSize: 10, color: 'var(--mj-warn, #d8962b)', flex: '0 0 auto' } }, '待覆盖')
                    : it.sealed
                      ? h('span', { style: { fontSize: 10, color: 'var(--mj-ok)', flex: '0 0 auto' } }, '已封存')
                      : null,
                ),
                isCollapsed
                  ? null
                  : h('div', { style: { display: 'flex', flexDirection: 'column', gap: 2, margin: '3px 0 2px 12px' } },
                      groups.length
                        ? groups.map((g) => h('button', {
                            key: g.g,
                            type: 'button',
                            className: selGroup === g.g ? 'sd-btn' : 'sd-btn ghost',
                            style: { width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 6, padding: '2px 5px', fontSize: 11 },
                            title: `${g.g} · ${g.title || ''} · ${g.seconds}s · ${g.shots}镜`,
                            onClick: () => {
                              if (sel !== it.ep) open(it.ep).then(() => setTimeout(() => jumpToGroup(g.g), 120))
                              else jumpToGroup(g.g)
                            },
                          },
                            h('span', { style: { flex: '0 0 auto', opacity: 0.75, fontFamily: 'ui-monospace,Consolas,monospace' } }, g.g),
                            h('span', { style: { flex: '1 1 auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, g.title || '—'),
                            h('span', { style: { opacity: 0.5, flex: '0 0 auto', fontSize: 10 } }, `${g.seconds}s`),
                          ))
                        : h('div', { className: 'sd-sub', style: { fontSize: 10.5, padding: '2px 5px' } }, '还没分组'),
                    ),
              )
            })
          : h('div', { className: 'sd-empty' }, '06_分镜 里没有 .md'),
      )

      const head = sel
        ? h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
            h('b', { style: { fontSize: 14 } }, sel),
            meta ? h('span', { className: 'sd-sub' }, `sha ${meta.sha256}`) : null,
            meta && meta.groups ? h('span', { className: 'sd-sub' }, `${meta.groups} 组`) : null,
            meta && meta.shots ? h('span', { className: 'sd-sub' }, `${meta.shots} 镜`) : null,
            meta && meta.seconds ? h('span', { className: 'sd-sub' }, `${meta.seconds}s`) : null,
            meta && meta.sealed ? h('span', { style: { fontSize: 11, color: 'var(--mj-ok, #3fae5a)' } }, '已封存') : null,
            meta && meta.dialogue
              ? h('span', { className: 'sd-sub' }, meta.dialogue.issues ? `台词 ${meta.dialogue.issues} 条待处理` : '台词 0 问题')
              : null,
            meta && meta.groupMismatch
              ? h('span', { style: { fontSize: 11, color: 'var(--mj-warn, #d8962b)' } }, `分组文件 ${meta.groupJsonShots} 镜 / 稿 ${meta.shots} 镜`)
              : null,
            meta && meta.nodes ? h('span', { className: 'sd-sub' }, `节点 ${meta.nodes}`) : null,
            meta && meta.dirty
              ? h('span', { style: { fontSize: 11, color: 'var(--mj-warn, #d8962b)' } }, '稿已改，节点还是旧版')
              : null,
            meta && meta.userEditAt ? h('span', { className: 'sd-sub' }, `手工改稿 ${meta.userEditAt}`) : null,
          )
        : null

      const overview = sel
        ? h('div', {
            style: {
              minHeight: 0, overflow: 'auto', borderRadius: 10, padding: '8px 11px',
              background: 'color-mix(in srgb, #000 18%, transparent)',
              border: '1px solid rgba(127,127,127,.16)',
              display: 'flex', flexDirection: 'column', gap: 7,
            },
          },
            h('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' } },
              h('span', { className: 'mj-h', style: { fontSize: 11.5 } }, '本集'),
              metaLines.map((m, i) => h('span', { key: `m${i}`, className: 'sd-sub', style: { fontSize: 11 } },
                `${m[1]}：${m[2].length > 46 ? m[2].slice(0, 46) + '…' : m[2]}`)),
            ),
            h('div', { style: { display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' } },
              h('span', { className: 'mj-h', style: { fontSize: 11.5 } }, `组目录 ${detail.length}`),
              detail.length
                ? detail.map((g) => h('button', {
                    key: g.g,
                    type: 'button',
                    className: 'sd-btn ghost',
                    style: { fontSize: 10.5, padding: '2px 7px', minHeight: 0 },
                    title: `${g.title || ''} · ${g.seconds}s · ${g.shots}镜`,
                    onClick: () => jumpToGroup(g.g),
                  }, `${g.g} ${g.title || ''} ${g.seconds}s`))
                : h('span', { className: 'sd-sub', style: { fontSize: 11 } }, '还没分组'),
            ),
            active
              ? h('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 11 } },
                  h('span', { className: 'mj-h', style: { fontSize: 11.5 } }, '当前组'),
                  h('span', null, `${active.g} · ${active.title} · ${active.seconds}s · ${active.shots}镜`),
                  active.scene ? h('span', { className: 'sd-sub' }, `场次 ${active.scene}`) : null,
                  active.light ? h('span', { className: 'sd-sub' }, `光感 ${active.light.length > 34 ? active.light.slice(0, 34) + '…' : active.light}`) : null,
                  active.refs && active.refs.length ? h('span', { className: 'sd-sub' }, `参考 ${active.refs.join(' ')}`) : null,
                )
              : null,
          )
        : null

      const mid = sel
        ? h('div', { style: { minHeight: 0, display: 'flex', flexDirection: 'column', gap: 4 } },
            h('div', { className: 'mj-h', style: { display: 'flex', alignItems: 'baseline', gap: 8 } },
              '脚本正文',
              h('span', { className: 'sd-sub', style: { fontSize: 10.5 } }, '点左侧组号可跳到正文对应位置')),
            h('textarea', {
              ref: textRef,
              value: text,
              spellCheck: false,
              onChange: (e) => setText(e.target.value),
              style: {
                flex: '1 1 auto', minHeight: 160, width: '100%', boxSizing: 'border-box',
                fontFamily: 'ui-monospace,Consolas,monospace', fontSize: 14.5, lineHeight: 2,
                letterSpacing: '0.45px', borderRadius: 8, padding: '11px 14px', resize: 'none',
              },
            }),
          )
        : null

      const msgColor = msgKind === 'err' ? 'var(--mj-bad, #e5484d)' : msgKind === 'warn' ? 'var(--mj-warn, #d8962b)' : 'var(--mj-ok, #3fae5a)'

      const foot = sel
        ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
            h('div', { style: { display: 'flex', gap: 8, flexWrap: 'wrap' } },
              h('button', { type: 'button', className: 'sd-btn', style: primaryBtn, disabled: busy === 'save' || busy === 'nodes', onClick: save }, busy === 'save' ? '保存中…' : '保存脚本'),
              meta && meta.nodes
                ? h('button', { type: 'button', className: 'sd-btn', style: warnBtn, disabled: busy === 'save' || busy === 'nodes', onClick: syncNodes }, busy === 'nodes' ? '覆盖中…' : '覆盖到视频节点')
                : null,
              h('button', { type: 'button', className: 'sd-btn ghost', style: bigBtn, onClick: () => meta && openPath(meta.file) }, '在文件夹中打开')),
            h('div', { className: 'sd-sub', style: { fontSize: 11.5 } },
              '保存＝按你的版本重封存＋重分组（用户优先，门禁只记录不拦）。节点建好后点「覆盖到视频节点」写进节点；已出片的组不动。'),
            msg ? h('div', { style: { fontSize: 12, color: msgColor } }, msg) : null,
            log
              ? h('details', { style: { flex: '0 0 auto' } },
                  h('summary', { className: 'sd-sub', style: { cursor: 'pointer' } }, '执行日志'),
                  h('pre', {
                    style: {
                      maxHeight: 150, overflow: 'auto', margin: '6px 0 0', padding: '8px 10px', borderRadius: 8,
                      fontSize: 11, lineHeight: 1.5, background: 'color-mix(in srgb, #000 22%, transparent)',
                      whiteSpace: 'pre-wrap', wordBreak: 'break-all',
                    },
                  }, log))
              : null,
          )
        : null

      const right = sel
        ? h('div', { style: { minHeight: 0, height: '100%', display: 'grid', gridTemplateRows: 'auto minmax(84px,0.62fr) minmax(160px,1.3fr) auto', gap: 8 } },
            head, overview, mid, foot)
        : h('div', { className: 'sd-empty' }, '左侧选一集分镜：本集信息、组目录、正文分三块。')

      return h('div', {
        style: {
          display: 'grid', gridTemplateColumns: '210px minmax(0,1fr)', gap: 10,
          padding: '8px 10px', width: '100%', boxSizing: 'border-box',
          height: 'calc(100vh - 168px)', maxHeight: 'calc(100vh - 150px)', minHeight: 420, overflow: 'hidden', alignItems: 'stretch',
        },
      }, left, right)
    }

    /* ---------------------------------------------------------------- 修图页：左列表 / 大图 / 大提示词框 */
    function EditView({ project, openPath, kind = 'char' }) {
      const [data, setData] = useState(null)
      const [sel, setSel] = useState(null)
      const [prompt, setPrompt] = useState(null)
      const [draft, setDraft] = useState('')
      const [busy, setBusy] = useState('')
      const [msg, setMsg] = useState('')
      const [redo, setRedo] = useState(null)
      const [tick, setTick] = useState(0)
      const [collapsed, setCollapsed] = useState({})

      const api = (path) => `${JAPI}${path}`
      const mediaUrl = (file, w) => `${JAPI}/media?path=${encodeURIComponent(file)}&w=${w || 900}`
      const bigBtn = { minHeight: 42, padding: '10px 20px', fontSize: 13.5, fontWeight: 600, borderRadius: 10, letterSpacing: '0.3px' }
      const primaryBtn = {
        ...bigBtn,
        background: 'color-mix(in srgb, #5b8cff 30%, transparent)',
        border: '1px solid color-mix(in srgb, #5b8cff 62%, transparent)',
        boxShadow: '0 2px 10px rgba(70,120,255,.25)',
      }
      const warnBtn = {
        ...bigBtn,
        background: 'color-mix(in srgb, #e0a23c 26%, transparent)',
        border: '1px solid color-mix(in srgb, #e0a23c 58%, transparent)',
      }

      useEffect(() => {
        if (!project) return
        let cancelled = false
        fetch(api(`/assets?project=${encodeURIComponent(project)}`))
          .then((r) => r.json())
          .then((d) => { if (!cancelled) setData(d) })
          .catch((e) => setMsg('读资产图失败：' + String(e?.message || e)))
        return () => { cancelled = true }
      }, [project, tick])

      const characters = (data && data.characters) || []
      // 默认全部折叠（第一次拿到数据时把每个角色都设为收起）
      const autoCollapsedRef = useRef(false)
      useEffect(() => {
        if (!characters.length || autoCollapsedRef.current) return
        autoCollapsedRef.current = true
        setCollapsed((prev) => {
          const next = { ...prev }
          for (const item of characters) if (next[item.charId] === undefined) next[item.charId] = true
          return next
        })
      }, [characters])

      // 三类资产：C=角色、P=道具、S=场景
      const kindOf = (charId) => {
        const k = String(charId || '').charAt(0).toUpperCase()
        if (k === 'C') return 'char'
        if (k === 'P') return 'prop'
        if (k === 'S') return 'scene'
        return 'other'
      }
      const SECTION_LABEL = { char: '角色资产', prop: '道具资产', scene: '场景资产', other: '其他' }
      // 按当前 tab 只显示一类：角色 / 道具 / 场景
      const assetSections = [{
        key: kind,
        label: SECTION_LABEL[kind] || '资产',
        items: characters.filter((item) => kindOf(item.charId) === kind),
      }].filter((section) => section.items.length)
      const stateItems = (char) => char.states.flatMap((st) => st.items.map((it) => ({ ...it, stateSid: st.sid, stateName: st.stateName })))

      async function open(item) {
        setSel(item); setPrompt(null); setDraft(''); setMsg(''); setRedo(null)
        try {
          const r = await fetch(api(`/prompt?project=${encodeURIComponent(project)}&sid=${encodeURIComponent(item.sid || '')}`))
          const d = await r.json()
          if (d.error) { setMsg(d.error); return }
          setPrompt(d); setDraft(d.text || '')
        } catch (e) { setMsg('读提示词失败：' + String(e?.message || e)) }
      }

      async function save() {
        if (!sel || sel.editable === false) return
        setBusy('save')
        try {
          const r = await fetch(api('/prompt'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ project, sid: sel.sid, text: draft }),
          })
          const d = await r.json()
          if (d.error) setMsg(d.error)
          else setMsg(`已保存 ${sel.sid}（${d.bytes} 字节）。提示词改了 → 原核对结论失效；重出后需重跑核对。`)
        } catch (e) { setMsg('保存失败：' + String(e?.message || e)) } finally { setBusy('') }
      }

      async function redoNow() {
        if (!sel) return
        if (sel.editable === false) { setMsg('合图由头部 + 全身三视图自动拼合，不能单独重出；改面部或全身三视图后会自动重拼。'); return }
        if (!sel.sid) { setMsg('这张图没有识别到状态号（sid），无法重出'); return }
        setBusy('redo'); setRedo(null); setMsg('')
        try {
          const r = await fetch(api('/redo'), {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ project, sid: sel.sid, imageFile: sel.file, prompt: draft, type: sel.type }),
          })
          const d = await r.json()
          if (d.error) { setMsg(d.error); return }
          setRedo(d)
          for (let i = 0; i < 120; i += 1) {
            await new Promise((res) => setTimeout(res, 3000))
            const s = await fetch(api(`/redo-status?id=${encodeURIComponent(d.id)}`)).then((x) => x.json())
            setRedo({ ...d, ...s })
            if (s.status === 'done') {
              const extra = (['face', 'body'].includes(sel.type) ? '；合图已自动重拼' : '') + (s.overridden && s.overridden.length ? '；已接管该状态（流程不再覆盖）' : '')
              setMsg('重出完成 → ' + (s.out || '') + extra + (s.overridden && s.overridden.length ? '｜作业已标 done+user_override：' + s.overridden.join('、') : ''))
              setTick((v) => v + 1)
              break
            }
            if (s.status === 'failed') { setMsg('重出失败：' + (s.error || '')); break }
          }
        } catch (e) { setMsg('重出失败：' + String(e?.message || e)) } finally { setBusy('') }
      }

      if (!project) return h('div', { className: 'sd-empty' }, '先选项目')

      const left = h('div', {
        style: { minHeight: 0, height: '100%', overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 6, paddingRight: 4 },
      },
        characters.length
          ? assetSections.map((section) => h('div', { key: section.key, style: { marginBottom: 4 } },
              h('div', {
                style: {
                  fontSize: 11, letterSpacing: 1, opacity: 0.6, fontWeight: 600,
                  padding: '4px 0 2px', borderBottom: '1px solid rgba(127,127,127,.18)', marginBottom: 4,
                },
              }, `${section.label} · ${section.items.length}`),
              section.items.map((char) => {
              const isCollapsed = Boolean(collapsed[char.charId])
              return h('div', { key: char.charId, style: { marginBottom: 6 } },
                h('button', {
                  type: 'button',
                  className: 'mj-h',
                  style: {
                    width: '100%', textAlign: 'left', background: 'transparent', border: 0, color: 'inherit',
                    cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6, padding: '3px 0', fontSize: 12.5,
                  },
                  title: isCollapsed ? '展开' : '收起',
                  onClick: () => setCollapsed((prev) => ({ ...prev, [char.charId]: !prev[char.charId] })),
                },
                  h('span', { style: { fontSize: 10, opacity: 0.7, width: 10, flex: '0 0 10px' } }, isCollapsed ? '▸' : '▾'),
                  `${char.name}（${char.charId}）`,
                ),
                isCollapsed
                  ? null
                  : char.states.map((st) => h('div', { key: st.sid },
                      h('div', {
                        style: {
                          fontSize: 10.5, opacity: 0.75, margin: '6px 0 3px', paddingTop: 4,
                          borderTop: '1px solid rgba(127,127,127,.22)', whiteSpace: 'nowrap',
                          overflow: 'hidden', textOverflow: 'ellipsis',
                        },
                      }, st.stateName ? `${st.sid} · ${st.stateName}` : st.sid),
                      st.items.map((it) => h('button', {
                        key: it.file,
                        type: 'button',
                        className: sel && sel.file === it.file ? 'sd-btn' : 'sd-btn ghost',
                        style: { width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 8, padding: 3, marginBottom: 2 },
                        title: it.file,
                        onClick: () => open(it),
                      },
                        h('img', {
                          src: mediaUrl(it.file, 120), alt: '',
                          style: { width: 44, height: 44, flex: '0 0 44px', objectFit: 'cover', borderRadius: 5, background: '#151922' },
                        }),
                        h('span', { style: { flex: '1 1 auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 11 } }, it.label),
                        it.editable === false ? h('span', { style: { fontSize: 9.5, opacity: 0.5, flex: '0 0 auto' } }, '自动') : null,
                      )),
                    ))
              )
            })))
          : h('div', { className: 'sd-empty' }, '该项目没有资产图'),
      )

      let right = h('div', { className: 'sd-empty' }, '左侧选一张图：看提示词、改完直接重出；合图只读、自动更新')
      if (sel) {
        const head = h('div', { style: { minHeight: 0, display: 'flex', flexDirection: 'column', gap: 4 } },
          h('div', { className: 'mj-h' }, `${sel.sid || '—'} · ${sel.label} · ${sel.name}`),
          h('img', {
            src: mediaUrl(sel.file, 2000),
            alt: '',
            style: { width: '100%', maxHeight: '50vh', objectFit: 'contain', borderRadius: 8, background: '#0b0d12', display: 'block' },
          }),
        )
        const mid = sel.editable === false
          ? h('div', { className: 'sd-sub', style: { paddingTop: 6 } },
              '合图 = 头部三视图 + 全身三视图 拼合产物，不单独编辑；改上面两张后这里会自动重拼。')
          : h('div', { style: { minHeight: 0, display: 'flex', flexDirection: 'column', gap: 5 } },
              h('div', { className: 'mj-h' },
                '提示词',
                prompt && !prompt.exists ? '（02_提示词 缺失，显示作业内 prompt）' : '',
                prompt && prompt.jobs && prompt.jobs.length ? `　作业：${prompt.jobs.map((j) => `${j.name}=${j.state}`).join(' / ')}` : ''),
              h('textarea', {
                value: draft,
                spellCheck: false,
                onChange: (e) => setDraft(e.target.value),
                style: {
                  width: '100%', boxSizing: 'border-box', flex: '1 1 auto', minHeight: 92,
                  fontFamily: 'ui-monospace,Consolas,monospace', fontSize: 14.5, lineHeight: 2,
                  letterSpacing: '0.45px', borderRadius: 8, padding: '11px 14px', resize: 'none',
                },
              }),
            )
        const foot = h('div', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
          h('div', { style: { display: 'flex', gap: 8, flexWrap: 'wrap' } },
            sel.editable === false ? null : h('button', { type: 'button', className: 'sd-btn', style: primaryBtn, disabled: busy === 'save', onClick: save }, busy === 'save' ? '保存中…' : '保存提示词'),
            sel.editable === false ? null : h('button', { type: 'button', className: 'sd-btn', style: warnBtn, disabled: busy === 'redo', onClick: redoNow }, busy === 'redo' ? '重出中…（最多 6 分钟）' : '按此提示词重出 1 张'),
            h('button', { type: 'button', className: 'sd-btn ghost', style: bigBtn, onClick: () => openPath(sel.file) }, '在文件夹中打开'),
          ),
          redo ? h('div', { className: 'sd-sub' }, `重出：${redo.status}${redo.node ? ' · 节点 ' + redo.node : ''}${redo.stitched ? ' · 合图已重拼' : ''}${redo.error ? ' · ' + redo.error : ''}`) : null,
          msg ? h('div', { className: 'sd-sub' }, msg) : null,
        )
        right = h('div', { style: { minHeight: 0, height: '100%', display: 'grid', gridTemplateRows: 'minmax(0,1.35fr) minmax(0,1fr) auto', gap: 8 } }, head, mid, foot)
      }

      return h('div', {
        style: {
          display: 'grid', gridTemplateColumns: '210px minmax(0,1fr)', gap: 10,
          padding: '8px 10px', width: '100%', boxSizing: 'border-box',
          height: 'calc(100vh - 168px)', maxHeight: 'calc(100vh - 150px)', minHeight: 420, overflow: 'hidden', alignItems: 'stretch',
        },
      }, left, right)
    }

    function OutputsView({ project, status, tab, setTab, openPath, onlySection = 0 }) {
      // 视频页直读磁盘（2026-12-03 用户：新产出的要立刻看到，不等监控脚本刷 status.json）
      const [liveEpisodes, setLiveEpisodes] = useState(null)
      useEffect(() => {
        let alive = true
        if (!project) return
        const load = () => {
          fetch(`${JAPI}/videos?project=${encodeURIComponent(project)}`)
            .then((r) => r.json())
            .then((d) => { if (alive && Array.isArray(d.episodes)) setLiveEpisodes(d.episodes) })
            .catch(() => {})
        }
        load()
        const timer = window.setInterval(load, 8000)
        return () => { alive = false; window.clearInterval(timer) }
      }, [project, tab, onlySection])

      const [viewer, setViewer] = useState(null)
      const [promptView, setPromptView] = useState(null)
      const st = status.data
      const sec = (key) => ((st?.sections || []).find((item) => item.key === key)?.data) || {}
      if (status.error) {
        return h('div', { className: 'sd-err' }, `产出物数据读不到：${status.error}（需要 @local/dsh-manju-monitor 插件）`)
      }
      if (!st) return h('div', { className: 'sd-empty' }, status.loading ? '扫描项目…' : '选择项目')

      // 索引条右侧的计数徽标：资产/视频/成片给条数，⑤⑦ 给问题数（0 显示绿色 0）
      const countOf = (value) => (Array.isArray(value) ? value.length : 0)
      const s1 = sec('s1_prompts')
      const s2 = sec('s2_char_assets')
      const s3 = sec('s3_prop_assets')
      const s4 = sec('s4_scene_assets')
      const s5 = sec('s5_asset_issues')
      const s6 = sec('s6_video_outputs')
      const s7 = sec('s7_video_issues')
      const s8 = sec('s8_final_outputs')
      // ⑤ 的数字只来自 _审查/出图问题.json 与作业失败表；没跑资产图审核时不能当成「0 问题」
      const assetAudit = ((s5.folders || []).find((item) => item && item.path === '_审查')) || null
      const assetAudited = Boolean(assetAudit && assetAudit.exists)
      const videoJobCount = (s6.episodes || []).reduce(
        (sum, ep) => sum + (ep.scenes || []).reduce((n, scene) => n + (scene.jobs || []).length, 0), 0)
      const TAB_COUNTS = {
        1: countOf(s1.chars) + countOf(s1.storyboards),
        2: countOf(s2.items),
        3: countOf(s3.items),
        4: countOf(s4.items),
        5: countOf(s5.issues) + countOf(s5.failed_jobs),
        6: videoJobCount,
        7: countOf(s7.issues),
        8: countOf(s8.files),
      }
      const tabBadge = (index) => {
        const value = TAB_COUNTS[index] || 0
        if (index === 5 && !assetAudited) {
          return h('span', { className: 'mj-tab-count warn', title: '未跑资产图审核：_审查/出图问题.json 不存在，0 不代表图没问题' }, '未审')
        }
        const isIssueTab = index === 5 || index === 7
        if (!value && !isIssueTab) return null
        const kind = isIssueTab ? (value ? 'bad' : 'ok') : ''
        return h('span', { className: `mj-tab-count ${kind}` }, String(value))
      }

      let content = null
      if (tab === 1) {
        const d = sec('s1_prompts')
        content = h('div', null,
          h('div', { className: 'mj-h' }, '角色资产文生图提示词卡'),
          h('div', { className: 'mj-grid' },
            (d.chars || []).length
              ? d.chars.map((c) => h(MjPromptCard, { key: c.id, project, c, onOpen: openPath, onViewPrompt: setPromptView }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无提示词')]),
          h('div', { className: 'mj-h' }, '全量分镜脚本'),
          h('div', { className: 'mj-grid' },
            (d.storyboards || []).length
              ? d.storyboards.map((e) => h(MjStoryCard, { key: e.ep, project, e, onOpen: openPath }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无分镜')]),
        )
      } else if (tab === 2 || tab === 3 || tab === 4) {
        const key = tab === 2 ? 's2_char_assets' : tab === 3 ? 's3_prop_assets' : 's4_scene_assets'
        const items = sec(key).items || []
        content = h('div', null,
          h('div', { className: 'mj-grid' },
            items.length
              ? items.map((a) => h(MjAsset, { key: a.id, project, a, onOpen: openPath, onView: setViewer, onViewPrompt: setPromptView }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无')]),
        )
      } else if (tab === 5) {
        const d = sec('s5_asset_issues')
        const issueStats = (d.issues || []).reduce((acc, it) => {
          const key = it.level || '?'
          acc[key] = (acc[key] || 0) + 1
          return acc
        }, {})
        const statText = ['重', '轻', 'P0', 'P1', 'P2'].filter((key) => issueStats[key]).map((key) => `${key} ${issueStats[key]}`).join(' / ')
        content = h('div', null,
          assetAudited
            ? h('div', { className: 'sd-sub', style: { marginBottom: '10px' } },
                `口径：${(d.issues || []).length} 条来自 _审查/出图问题.json，${(d.failed_jobs || []).length} 条来自作业失败表（failed/skipped/stale）`)
            : h('div', {
                className: 'sd-sub',
                style: { marginBottom: '10px', color: 'var(--dsw-alias-state-warn-primary,#c98a1b)', opacity: 1 },
              }, '这项没跑资产图审核（_审查/出图问题.json 不存在）：下面只列已记录的问题与失败作业，0 不代表图已核对。'),
          h('div', { className: 'mj-h' }, `出图问题（${(d.issues || []).length}${statText ? '：' + statText : ''}）`),
          h('div', { className: 'mj-grid' },
            (d.issues || []).length
              ? d.issues.map((it, index) => h(MjIssueCard, { key: `i${index}`, it, project, onView: setViewer }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无')]),
          h('div', { className: 'mj-h' }, `失败/跳过作业（${(d.failed_jobs || []).length}）`),
          h('div', { className: 'mj-grid' },
            (d.failed_jobs || []).length
              ? d.failed_jobs.map((it, index) => h(MjIssueCard, { key: `f${index}`, it, project, onView: setViewer }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '无失败作业')]),
        )
      } else if (tab === 6) {
        const d = sec('s6_video_outputs')
        if (liveEpisodes && liveEpisodes.length) d.episodes = liveEpisodes
        const localMap = {}
        for (const ep of d.episodes || []) {
          for (const file of ep.files || []) {
            const match = /(EP\d+)[_-](G\d+)/i.exec(file)
            if (match) localMap[`${match[1].toUpperCase()}_${match[2].toUpperCase()}`] = file
          }
        }
        const blocks = []
        for (const ep of d.episodes || []) {
          blocks.push(h('div', { key: `e${ep.ep}`, className: 'mj-ep' }, ep.ep))
          // 本地文件路径清单不展示（2026-12-03 用户：琐碎标注去掉）
          for (const scene of ep.scenes || []) {
            // 「幕 未标场次」这类标注不展示（2026-12-03 用户）
            blocks.push(h('div', { key: `g${ep.ep}${scene.scene}`, className: 'mj-grid' },
              (scene.jobs || []).map((job) => h(MjVideoCard, {
                key: `${ep.ep}-${job.group}`,
                project,
                job,
                ep: ep.ep,
                local: localMap[`${ep.ep}_${job.group}`],
                onOpen: openPath,
              }))))
          }
        }
        content = h('div', null,
          blocks.length ? blocks : [h('div', { key: 'e', className: 'sd-empty' }, '暂无视频作业')])
      } else if (tab === 7) {
        const d = sec('s7_video_issues')
        content = h('div', null,
          h('div', { className: 'mj-h' }, `成片问题（${(d.issues || []).length}）`),
          h('div', { className: 'mj-grid' },
            (d.issues || []).length
              ? d.issues.map((it, index) => h(MjIssueCard, { key: `v${index}`, it, project, onView: setViewer }))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无')]),
        )
      } else if (tab === 8) {
        const d = sec('s8_final_outputs')
        content = h('div', null,
          h('div', { className: 'mj-grid' },
            (d.files || []).length
              ? d.files.map((file) => h(MjCard, {
                  key: file.file,
                  title: baseName(file.file),
                  meta: `${((file.size || 0) / 1048576).toFixed(1)} MB`,
                }, [h('video', {
                  key: 'v',
                  className: 'mj-video',
                  controls: true,
                  preload: 'metadata',
                  src: mjMedia(project, file.file),
                })]))
              : [h('div', { key: 'e', className: 'sd-empty' }, '暂无，导出后放到 08_成片/成片/')]),
          h('div', { className: 'mj-actions', style: { marginTop: '10px' } },
            h('button', { type: 'button', className: 'sd-btn sd-btn-xs', onClick: () => openPath(joinProject(project, '08_成片/成片')) }, '打开文件夹')),
        )
      }

      return h('div', null,
        onlySection ? null : h('div', { className: 'mj-nav', role: 'tablist', 'aria-label': '产出物分区' },
          MJ_SECTIONS.map((label, index) => {
            const value = index + 1
            const on = tab === value
            return h('button', {
              key: label,
              type: 'button',
              role: 'tab',
              'aria-selected': on,
              title: MJ_SECTION_TITLES[index] || label,
              className: `mj-tab${on ? ' on' : ''}`,
              onClick: () => {
                setViewer(null)
                setTab(value)
              },
            },
              h('span', { className: 'mj-tab-num', 'aria-hidden': 'true' }, String(value)),
              h('span', { className: 'mj-tab-label' }, label),
              tabBadge(value),
            )
          })),
        content,
        viewer ? h(MjLightbox, { project, rel: viewer.rel, label: viewer.label, onClose: () => setViewer(null) }) : null,
        promptView ? h(PromptModal, { project, rel: promptView.rel, label: promptView.label, onClose: () => setPromptView(null) }) : null,
      )
    }

    /* ---------------------------------------------------------------- 主视图 */
    function readPref(key, fallback) {
      try {
        const value = window.localStorage.getItem('manju-jianshi.' + key)
        return value == null ? fallback : value
      } catch {
        return fallback
      }
    }

    function writePref(key, value) {
      try {
        window.localStorage.setItem('manju-jianshi.' + key, String(value))
      } catch {}
    }

    class PanelErrorBoundary extends React.Component {
      constructor(props) {
        super(props)
        this.state = { error: null }
      }
      static getDerivedStateFromError(error) {
        return { error }
      }
      componentDidCatch(error, info) {
        try { console.error('[manju-jianshi] 面板渲染错误：', error, info) } catch {}
      }
      render() {
        if (this.state.error) {
          const e = this.state.error
          const text = String((e && (e.stack || e.message)) || e)
          return h('div', {
            style: { padding: '16px', color: '#ff8a8a', fontFamily: 'monospace', fontSize: '12px', whiteSpace: 'pre-wrap', lineHeight: '1.5' },
          }, '监工台渲染出错（把这段发给开发定位）：\n\n' + text)
        }
        return this.props.children
      }
    }

    function ManjuViewSafe(props) {
      return h(PanelErrorBoundary, null, h(ManjuView))
    }

    function ManjuView() {
      const [projects, setProjects] = useState({ loading: true, list: [], error: '' })
      const [projOpen, setProjOpen] = useState(() => readPref('projOpen', '0') === '1')
      const [mobilePanel, setMobilePanel] = useState(null)
      const [project, setProject] = useState(() => readPref('project', ''))
      const [view, setView] = useState(() => readPref('view', 'launch'))
      const [tab, setTab] = useState(() => Number(readPref('tab', '1')) || 1)
      const [status, setStatus] = useState({ loading: false, data: null, error: '' })
      const [judge, setJudge] = useState(null)
      const [judgeLoading, setJudgeLoading] = useState(false)
      const [judgeError, setJudgeError] = useState('')
      const [decisions, setDecisions] = useState(null)
      const [authPhase, setAuthPhase] = useState({})
      const [authLog, setAuthLog] = useState([])
      const [nudgeSessionId, setNudgeSessionId] = useState('')
      const [nudge, setNudge] = useState({ loading: false, id: '', status: '', error: '', output: '', prompt: '', sessionTitle: '', message: '', mode: '' })
      const [tick, setTick] = useState(0)
      const [scope, setScope] = useState(() => readScope(project))
      const [continuing, setContinuing] = useState(false)
      const [pending, setPending] = useState(null)
      const [pendingCandidates, setPendingCandidates] = useState([])
      const [scanNonce, setScanNonce] = useState(0)
      const [detecting, setDetecting] = useState(false)
      const [toastState, setToastState] = useState(null)
      const toastTimer = useRef(null)
      const rootRef = useRef(null)
      const width = usePanelWidth(rootRef)

      const toast = useCallback((text, kind) => {
        setToastState({ text, kind: kind ?? 'ok' })
        if (toastTimer.current) clearTimeout(toastTimer.current)
        toastTimer.current = setTimeout(() => setToastState(null), kind === 'err' || kind === 'warn' ? 4600 : 2200)
      }, [])
      useEffect(() => () => {
        if (toastTimer.current) clearTimeout(toastTimer.current)
      }, [])

      const loadProjects = useCallback((announce) => {
        setDetecting(true)
        jGet('/projects')
          .then((data) => {
            const list = []
            for (const root of data.roots || []) for (const item of root.projects || []) list.push(item)
            setProjects({ loading: false, list, error: '' })
            // 已选项目即使这轮没扫到也保留（新项目还没落盘时不能跳去别的项目），没选过才取第一个
            setProject((current) => (current ? current : list[0]?.path || ''))
            if (announce) toast(`检测到 ${list.length} 个项目`)
          })
          .catch((error) => {
            setProjects({ loading: false, list: [], error: String(error?.message ?? error) })
            if (announce) toast(`检测失败：${error?.message ?? error}`, 'err')
          })
          .finally(() => setDetecting(false))
      }, [toast])

      useEffect(() => { loadProjects(false) }, [loadProjects])


      // 页面状态记忆：切走再切回不重置
      useEffect(() => { if (project) writePref('project', project) }, [project])
      useEffect(() => { writePref('view', view) }, [view])
      useEffect(() => { writePref('tab', tab) }, [tab])
      useEffect(() => { writePref('projOpen', projOpen ? '1' : '0') }, [projOpen])
      useEffect(() => { setScope(project ? readScope(project) : 'full') }, [project])

      // 派活之后等目标项目落盘：每 4 秒重扫一次，扫到就自动切过去补全页面
      useEffect(() => {
        if (!pending) { setPendingCandidates([]); return undefined }
        let alive = true
        let timer = null
        const scan = () => {
          jGet('/projects')
            .then((data) => {
              if (!alive) return
              const list = []
              for (const root of data.roots || []) for (const item of root.projects || []) list.push(item)
              setProjects({ loading: false, list, error: '' })
              const exact = pending.targetPath ? list.find((item) => samePathText(item.path, pending.targetPath)) : null
              const loose = !exact && pending.targetPath ? list.find((item) => looseProjectMatch(item.path, pending.targetPath)) : null
              const target = exact || loose || null
              if (target) {
                setProject(target.path)
                setPending(null)
                jPost('/watch', { project: target.path, enabled: true }).catch(() => {})
                setTick((value) => value + 1)
                return
              }
              const fresh = list
                .filter((item) => item.mtime && Date.parse(item.mtime) >= pending.at - 30000)
                .sort((a, b) => String(b.mtime).localeCompare(String(a.mtime)))
                .slice(0, 3)
              setPendingCandidates(fresh)
            })
            .catch(() => {})
        }
        scan()
        timer = window.setInterval(scan, 4000)
        return () => { alive = false; if (timer) window.clearInterval(timer) }
      }, [pending, scanNonce])

      useEffect(() => {
        if (!project) return undefined
        let alive = true
        setJudgeLoading(true)
        setJudgeError('')
        const load = () => {
          const url = '/judge?project=' + encodeURIComponent(project) + (tick ? '&refresh=1' : '')
          jGet(url)
            .then((data) => { if (alive) setJudge(data) })
            .catch((error) => { if (alive) setJudgeError(String(error?.message ?? error)) })
            .finally(() => { if (alive) setJudgeLoading(false) })
        }
        load()
        // 页面停留时自动刷新（2026-12-03 用户：打开就该看到最新，不能停在一开始那份）
        const timer = window.setInterval(load, 20000)
        return () => { alive = false; window.clearInterval(timer) }
      }, [project, tick])

      useEffect(() => {
        if (!project) return undefined
        let alive = true
        const load = () => {
          mjGet('/status?project=' + encodeURIComponent(project) + (tick ? '&refresh=1' : ''))
            .then((data) => { if (alive) setStatus({ loading: false, data: data.status, error: '' }) })
            .catch((error) => { if (alive) setStatus({ loading: false, data: null, error: String(error?.message ?? error) }) })
        }
        setStatus((previous) => ({ ...previous, loading: true, error: '' }))
        load()
        const timer = window.setInterval(load, 20000)
        return () => { alive = false; window.clearInterval(timer) }
      }, [project, tick])

      useEffect(() => {
        if (!project) return undefined
        let alive = true
        jGet('/decisions?project=' + encodeURIComponent(project))
          .then((data) => { if (alive) setDecisions(data) })
          .catch(() => { if (alive) setDecisions(null) })
        return () => { alive = false }
      }, [project, tick])

      useEffect(() => {
        setAuthPhase({})
        setAuthLog([])
      }, [project])

      const reloadDecisions = useCallback(() => {
        if (!project) return Promise.resolve()
        return jGet('/decisions?project=' + encodeURIComponent(project))
          .then((data) => setDecisions(data))
          .catch(() => {})
      }, [project])

      /* 首页派活成功后：切到监工台，开启监工，并按派活种类限定监工范围（一键成片/小样测试=全流程） */
      const onDispatched = useCallback((info) => {
        const detail = info && typeof info === 'object' ? info : { scope: info }
        const value = SCOPE_LABEL[detail.scope] ? detail.scope : 'full'
        const target = detail.project || project
        if (target) {
          writePref('scope:' + scopeKeyOf(target), value)
          // 派了活就把这个项目的监工打开（用户手动停止仍是硬边界，不受影响）
          jPost('/watch', { project: target, enabled: true }).then(() => loadProjects(false)).catch(() => {})
        }
        setScope(value)
        setView('status')
        focusPanel()
        window.setTimeout(focusPanel, 400)
        window.setTimeout(focusPanel, 1200)
        // 目标项目还没扫进列表：先进「扫描中」空白页，扫到再补全，绝不拿别的项目顶替
        const known = Boolean(target) && projects.list.some((item) => samePathText(item.path, target))
        if (target && !known) {
          setPending({ at: Date.now(), targetPath: target, kind: detail.kind || '', scriptName: detail.scriptName || '', sessionIds: detail.sessionIds || [] })
          setPendingCandidates([])
        } else {
          setPending(null)
        }
        setTick((current) => current + 1)
        toast(target && !known
          ? '任务已下发：目标项目还没落盘，监工台在扫描中，扫到自动补全'
          : value === 'full' ? '已切到监工台：全流程监工' : `已切到监工台：只盯${SCOPE_LABEL[value]}（本段外不催）`)
      }, [project, toast, loadProjects, projects.list])

      const doScope = useCallback((next) => {
        if (!SCOPE_LABEL[next]) return
        setScope(next)
        if (project) writePref('scope:' + scopeKeyOf(project), next)
        toast(next === 'full' ? '监工范围：全流程' : `监工范围：只盯${SCOPE_LABEL[next]}（本段外不催）`)
      }, [project, toast])

      /* 交接收口：读项目 _config.json 组指令 → 开新会话下发「继续推进」→ 范围切回全流程 */
      const doContinue = useCallback(async () => {
        const ctx = PLUGIN_CTX.ctx
        if (!ctx) { toast('插件 ctx 未就绪：重启 DSH 再试', 'err'); return }
        if (!project) { toast('先选项目', 'err'); return }
        setContinuing(true)
        try {
          let cfg = readV3Config()
          try { cfg = configFromDoc(JSON.parse(await jTextGet(joinProject(project, '_config.json'))), cfg) } catch {}
          const result = await launchInNewSession(ctx, continuePrompt(project, cfg))
          if (result.ok) {
            writePref('scope:' + scopeKeyOf(project), 'full')
            setScope('full')
            window.setTimeout(() => {
              try {
                const el = document.querySelector('.axis')
                if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
              } catch {}
            }, 500)
            focusPanel()
            window.setTimeout(focusPanel, 400)
            window.setTimeout(focusPanel, 1200)
            toast('已读盘续跑完整流程 → ' + String(result.sessionId).slice(0, 8))
            setTick((current) => current + 1)
          } else {
            toast('下发失败：' + (result.reasons || []).join('；'), 'err')
          }
        } catch (error) {
          toast('下发失败：' + String(error?.message ?? error), 'err')
        } finally {
          setContinuing(false)
        }
      }, [project, toast])

      /* 同意＝先下发 wb，成功后再在决策记录该条追加「用户已同意」；跳过＝只留痕不下发 */
      const decideAuth = useCallback(async (line, choice) => {
        const id = decisionId(line)
        const file = joinProject(project, '_jobs/决策记录.md')
        const clearPhase = () => setAuthPhase((previous) => {
          const next = { ...previous }
          delete next[id]
          return next
        })
        if (choice !== 'approve') {
          setAuthPhase((previous) => ({ ...previous, [id]: { phase: 'saving', message: '写决策记录…' } }))
          try {
            const data = await mjTextGet(file)
            await mjTextPut(file, applyUserChoice(data.text, line, choice))
          } catch (error) {
            setAuthPhase((previous) => ({ ...previous, [id]: { phase: 'error', message: '写决策记录失败：' + String(error?.message ?? error) } }))
            toast('写决策记录失败', 'err')
            return
          }
          clearPhase()
          setAuthLog((previous) => [{ id, line, phase: 'skipped', message: '已留痕，不再执行', at: stampNow() }].concat(previous).slice(0, 6))
          toast('已跳过并留痕')
          await reloadDecisions()
          return
        }
        setAuthPhase((previous) => ({ ...previous, [id]: { phase: 'dispatching', message: '正在下发给 wb…' } }))
        let sent = null
        try {
          sent = await jPost('/nudge', { project, prompt: buildApprovePrompt(project, line) })
        } catch (error) {
          setAuthPhase((previous) => ({
            ...previous,
            [id]: { phase: 'error', message: '下发失败：' + String(error?.message ?? error) + '（未留痕，可重试）' },
          }))
          toast('下发失败：' + String(error?.message ?? error), 'err')
          return
        }
        setAuthPhase((previous) => ({ ...previous, [id]: { phase: 'saving', message: '已下发，写决策记录…' } }))
        try {
          const data = await mjTextGet(file)
          await mjTextPut(file, applyUserChoice(data.text, line, 'approve'))
        } catch (error) {
          setAuthPhase((previous) => ({
            ...previous,
            [id]: { phase: 'error', message: '已下发，但写决策记录失败：' + String(error?.message ?? error) + '（别重复点同意，可手动补一行留痕）' },
          }))
          setAuthLog((previous) => [{
            id,
            line,
            phase: 'sent',
            message: `已下发到 ${sent.sessionTitle || sent.session || 'wb 会话'}（留痕失败）`,
            at: stampNow(),
          }].concat(previous).slice(0, 6))
          toast('已下发；写决策记录失败', 'warn')
          return
        }
        clearPhase()
        setAuthLog((previous) => [{
          id,
          line,
          phase: 'sent',
          message: `已下发到 ${sent.sessionTitle || sent.session || 'wb 会话'}`,
          at: stampNow(),
        }].concat(previous).slice(0, 6))
        toast('已同意并下发')
        await reloadDecisions()
      }, [project, reloadDecisions, toast])

      const openPath = useCallback(async (path, reveal) => {
        try {
          await jPost('/open', { path, reveal: Boolean(reveal) })
          toast('已打开')
        } catch (error) {
          toast(`打开失败：${error?.message ?? error}`, 'err')
        }
      }, [toast])

      const doNudge = useCallback(async () => {
        setNudge({ loading: true, id: '', status: '', error: '', output: '', prompt: '', sessionTitle: '', message: '', mode: '' })
        try {
          const data = await jPost('/nudge', { project, sessionId: nudgeSessionId || undefined })
          setNudge({
            loading: false,
            id: data.id,
            status: data.status || 'running',
            error: '',
            output: '',
            prompt: data.prompt || '',
            sessionTitle: data.sessionTitle || data.session || '',
            message: data.message || '',
            mode: data.mode || 'cli',
          })
          toast(`已下发到 ${(data.sessionTitle || data.session || '').slice(0, 24)}`)
        } catch (error) {
          setNudge({ loading: false, id: '', status: 'error', error: String(error?.message ?? error), output: '', prompt: '', sessionTitle: '', message: '', mode: '' })
          toast(`下发失败：${error?.message ?? error}`, 'err')
        }
      }, [project, nudgeSessionId, toast])

      useEffect(() => {
        if (!nudge.id || nudge.status !== 'running') return undefined
        const timer = setInterval(() => {
          jGet('/nudge/status?id=' + encodeURIComponent(nudge.id))
            .then((data) => setNudge((prev) => ({
              ...prev,
              status: data.status,
              error: data.error || '',
              output: data.outputTail || '',
              sessionTitle: data.sessionTitle || prev.sessionTitle,
              message: data.message || prev.message,
              mode: data.mode || prev.mode,
            })))
            .catch(() => {})
        }, 3000)
        return () => clearInterval(timer)
      }, [nudge.id, nudge.status])

      const doResync = useCallback(async () => {
        try {
          const out = await jPost('/resync', { project })
          toast(`已对齐技能 ${out.version || ''}（${out.checked || 0} 个文件）`)
          setTick((value) => value + 1)
        } catch (error) {
          toast(`对齐失败：${error?.message ?? error}`, 'err')
        }
      }, [project, toast])

      const doWatch = useCallback(async (enabled) => {
        try {
          await jPost('/watch', { project, enabled })
          toast(enabled ? '已激活监工' : '已暂停监工：不再巡检、不再自动处理')
          loadProjects(false)
          setTick((value) => value + 1)
        } catch (error) {
          toast(`操作失败：${error?.message ?? error}`, 'err')
        }
      }, [project, toast, loadProjects])

      const doUserStop = useCallback(async (stopped) => {
        try {
          await jPost('/user-stop', { project, stopped, note: stopped ? '用户手动停止' : '' })
          toast(stopped ? '已标记手动停止：监工不再接手' : '已解除手动停止')
          loadProjects(false)
          setTick((value) => value + 1)
        } catch (error) {
          toast(`操作失败：${error?.message ?? error}`, 'err')
        }
      }, [project, toast, loadProjects])

      const openMobile = useCallback(async () => {
        try {
          const info = await jGet('/mobile/info')
          setMobilePanel(info || {})
        } catch (error) {
          toast(`读取手机版信息失败：${error?.message ?? error}`, 'err')
        }
      }, [toast])

      const rotateMobile = useCallback(async () => {
        try {
          const info = await jPost('/mobile/rotate', {})
          setMobilePanel(info || {})
          toast('已换新连接码（已配对设备不受影响）')
        } catch (error) {
          toast(`换码失败：${error?.message ?? error}`, 'err')
        }
      }, [toast])

      const solveIssue = useCallback(async (issue) => {
        try {
          await jPost('/issue-handled', { project, issueId: issue.id || 'other' })
        } catch {}  // 标记失败不挡派活
        try {
          const res = await jPost('/issue-queue', {
            project,
            issueId: issue.id || 'other',
            title: issue.title || '',
            detail: issue.detail || '',
          })
          toast(res && res.duplicate
            ? `这条已在监工队列里：${issue.title || issue.id || ''}`
            : `已排入监工队列（不占你当前会话）：${issue.title || issue.id || ''}`)
        } catch (error) {
          toast(`入队失败：${error?.message ?? error}`, 'err')
        }
      }, [project, toast])

      const nudgeSessions = (judge && judge.sessions && judge.sessions.sessions) || []

      const currentItem = projects.list.find((item) => item.path === project) || null
      const pendingName = pending && pending.targetPath ? (pending.targetPath.split(/[\\/]/).pop() || pending.targetPath) : ''
      const currentState = currentItem ? projectState(currentItem) : (pendingName ? { cls: 'warn', label: '扫描中' } : { cls: '', label: '' })
      const forgetProject = useCallback(async (target) => {
        const name = String(target || '').split(/[\\/]/).pop()
        if (!window.confirm(`把「${name}」移出监工台？\n\n会清除：监工开关、手动停止标记、任务记录、已处理问题状态、对齐记录。\n磁盘上的项目文件（资产/分镜/成片）不动。`)) return
        try {
          const res = await jPost('/forget', { project: target })
          toast(`已移出监工台：${name}（清掉任务 ${res?.removed?.tasks ?? 0} 条）`)
          if (samePathText(project, target)) setProject('')
          loadProjects(true)
        } catch (error) {
          toast('移出失败：' + String(error?.message || error), 'err')
        }
      }, [project, toast, loadProjects])

      const side = h('div', { className: 'sd-side mj-side' },
        h('div', { className: 'proj-head' },
          h('span', { className: 'proj-toggle-label' }, projects.list.length ? `项目 · ${projects.list.length}` : '项目'),
          h('button', { type: 'button', className: 'sd-btn sd-btn-xs ghost', disabled: !project, title: '在资源管理器中打开项目文件夹', onClick: () => openPath(project) }, '打开项目文件夹')),
        projects.loading
          ? h('div', { className: 'sd-sub' }, '读项目…')
          : projOpen
            ? h('div', { className: 'projlist' }, projects.list.map((item) => {
                const state = projectState(item)
                const on = item.path === project
                return h('div', { key: item.path, style: { display: 'flex', alignItems: 'center', gap: 3 } },
                  h('button', {
                    type: 'button',
                    className: `proj-item${on ? ' on' : ''}`,
                    title: item.path,
                    style: { flex: '1 1 auto', minWidth: 0 },
                    onClick: () => {
                      setProject(item.path)
                      setPending(null)
                      setProjOpen(false)
                    },
                  },
                    h('span', { className: `pp-dot ${state.cls}` }),
                    h('span', { className: 'proj-name' }, item.title || item.name || item.path),
                    h('span', { className: `proj-state ${state.cls}` }, state.label)),
                  h('button', {
                    type: 'button',
                    className: 'sd-btn ghost',
                    title: '移出监工台（清监工项与任务记录，不删磁盘文件）',
                    style: { flex: '0 0 auto', width: 22, minHeight: 22, padding: 0, fontSize: 12, borderRadius: 6, opacity: 0.55 },
                    onClick: (event) => { event.stopPropagation(); forgetProject(item.path) },
                  }, '✕'))
              }))
            : h('div', { className: 'proj-current' },
                h('span', { className: `pp-dot ${currentState.cls}` }),
                h('span', { className: 'proj-name' }, currentItem ? (currentItem.title || currentItem.name) : (pendingName || '未选择项目')),
                h('span', { className: `proj-state ${currentState.cls}` }, currentState.label)),
        h('div', { className: 'sd-sub', style: { marginTop: '6px' } },
          projOpen && projects.list.length ? `共 ${projects.list.length} 个可监工项目` : ''),
        h('div', { className: 'mj-sidefoot' },
          h('button', { type: 'button', className: 'sd-btn ghost', 'aria-expanded': projOpen, onClick: () => setProjOpen((v) => !v) },
            projOpen ? '▴ 收起项目列表' : '▾ 展开项目列表'),
          h('button', { type: 'button', className: 'sd-btn ghost', onClick: openMobile }, '手机版'),
        ),
      )

      let content = null
      if (projects.error) content = h('div', { className: 'sd-err' }, projects.error)
      else if (!projects.loading && !projects.list.length) {
        content = h('div', null,
          h('div', { className: 'sd-empty' }, '没有找到 manju 项目（需要 _config.json + 流水线目录）'),
          h('button', { type: 'button', className: 'sd-btn', onClick: () => loadProjects(true) }, '检测新项目'))
      } else if (view === 'status') {
        content = pending
          ? h(ScanningView, {
              pending,
              candidates: pendingCandidates,
              onRescan: () => setScanNonce((value) => value + 1),
              onCancel: () => {
                if (pending && pending.targetPath) setProject(pending.targetPath)
                setPending(null)
                setTick((value) => value + 1)
              },
              onPick: (path) => {
                setProject(path)
                setPending(null)
                if (path) writePref('scope:' + scopeKeyOf(path), scope)
                setTick((value) => value + 1)
              },
            })
          : h(StatusView, {
              project,
              judge,
              judgeLoading,
              judgeError,
              decisions,
              onRefresh: () => setTick((value) => value + 1),
              openPath,
              nudge,
              nudgeSessions,
              nudgeSessionId,
              setNudgeSessionId,
              onNudge: doNudge,
              onUserStop: doUserStop,
              onSolve: solveIssue,
              onWatch: doWatch,
              authPhase,
              authLog,
              onDecide: decideAuth,
              onResync: doResync,
              scope,
              onScope: doScope,
              onContinue: doContinue,
              continueBusy: continuing,
            })
      } else if (view === 'launch') {
        content = h(LaunchView, { project, onDispatched })
      } else if (view === 'story') {
        content = h(StoryboardView, { project, openPath })
      } else if (view === 'blocking') {
        content = h(BlockingView, { project, openPath })
      } else if (view === 'edit') {
        content = h(EditView, { project, openPath, kind: 'char' })
      } else if (view === 'prop') {
        content = h(EditView, { project, openPath, kind: 'prop' })
      } else if (view === 'scene') {
        content = h(EditView, { project, openPath, kind: 'scene' })
      } else if (view === 'videos') {
        content = h(OutputsView, { project, status, tab: 6, setTab: () => {}, openPath, onlySection: 6 })
      } else if (view === 'films') {
        content = h(OutputsView, { project, status, tab: 8, setTab: () => {}, openPath, onlySection: 8 })
      } else {
        content = h(OutputsView, { project, status, tab, setTab, openPath })
      }

      const panelClass = `sd-root${width && width >= 900 ? ' sd-wide' : ''}`
      // 用户 2026-12-04：首页顶栏只留一颗「监工台」按钮；点进监工台后它改叫「首页」，
      // 八个视图页签这时才展开，首页不再挂一长条页签。
      const onHome = view === 'launch'
      const homeBtn = h('button', {
        type: 'button',
        className: 'sd-btn sd-homebtn',
        title: onHome ? '进入监工台' : '回首页',
        'aria-label': onHome ? '进入监工台' : '回首页',
        onClick: () => setView(onHome ? 'status' : 'launch'),
      }, onHome ? '监工台' : '首页')
      const viewTabs = onHome ? null : h('span', { className: 'seg seg-enter', role: 'tablist', 'aria-label': '视图' },
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'status', className: view === 'status' ? 'on' : '', onClick: () => setView('status') }, '监工状态'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'edit', className: view === 'edit' ? 'on' : '', onClick: () => setView('edit') }, '角色资产'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'prop', className: view === 'prop' ? 'on' : '', onClick: () => setView('prop') }, '道具资产'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'scene', className: view === 'scene' ? 'on' : '', onClick: () => setView('scene') }, '场景资产'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'story', className: view === 'story' ? 'on' : '', onClick: () => setView('story') }, '分镜脚本'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'blocking', className: view === 'blocking' ? 'on' : '', onClick: () => setView('blocking') }, '站位图'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'videos', className: view === 'videos' ? 'on' : '', onClick: () => setView('videos') }, '产出视频'),
        h('button', { type: 'button', role: 'tab', 'aria-selected': view === 'films', className: view === 'films' ? 'on' : '', onClick: () => setView('films') }, '成片提取区'),
      )
      return h('div', { className: panelClass, ref: rootRef },
        h('style', null, CSS),
        h('div', { className: 'sd-head' },
          homeBtn,
          viewTabs,
          onHome ? null : h('span', { className: 'sd-grow' }),
          onHome ? null : h('button', { type: 'button', className: 'sd-btn ghost', title: '重新扫描项目目录', disabled: detecting, onClick: () => loadProjects(true) }, detecting ? '扫描中…' : '扫描新项目'),
          onHome ? null : h('button', { type: 'button', className: 'sd-btn ghost', title: '重新读状态与判定', disabled: judgeLoading, onClick: () => setTick((value) => value + 1) }, judgeLoading ? '刷新中…' : '刷新状态'),
        ),
        h('div', { className: 'sd-body' },
          view === 'launch'
            ? content
            : h('div', { className: 'sd-split' + (['edit', 'prop', 'scene', 'blocking', 'story'].includes(view) ? ' mj-edit-active' : '') },
                side,
                h('div', { className: 'sd-detail mj-detail' + (['edit', 'prop', 'scene', 'blocking', 'story'].includes(view) ? ' mj-edit-active' : '') },
                  h('div', { className: 'sd-card-sep', style: { marginTop: 0 } }),
                  content,
                ),
              ),
        ),
        mobilePanel ? h(MobilePanel, { info: mobilePanel, onClose: () => setMobilePanel(null), onRotate: rotateMobile }) : null,
        toastState
          ? h('div', { className: `sd-toast${toastState.kind === 'err' ? ' err' : toastState.kind === 'warn' ? ' warn' : ''}` }, toastState.text)
          : null,
      )
    }

    function RailIcon({ size }) {
      const dim = size ?? 18
      return h('svg', {
        width: dim,
        height: dim,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.7,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        'aria-hidden': 'true',
        style: { display: 'block' },
      },
        h('rect', { x: 2.5, y: 5, width: 13, height: 12, rx: 2.5 }),
        h('path', { d: 'M2.5 8.5h13' }),
        h('path', { d: 'M6 5v3.5M12 5v3.5' }),
        h('circle', { cx: 16.5, cy: 14.5, r: 4 }),
        h('path', { d: 'M19.6 17.6l2.4 2.4' }),
      )
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        PLUGIN_CTX.ctx = ctx
        try {
          ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: PANEL_ID }, ManjuViewSafe))
          ctx.slots.inject('sidebar.panellist', () =>
            ctx.slots.register(
              { name: 'sidebar.panellist', id: PANEL_ID, order: 9, label: () => '监工台' },
              RailIcon,
            ),
          )
        } catch (error) {
          try { console.error('[manju-jianshi] 注册面板失败：', error) } catch {}
        }
      },
    }
  },
})
