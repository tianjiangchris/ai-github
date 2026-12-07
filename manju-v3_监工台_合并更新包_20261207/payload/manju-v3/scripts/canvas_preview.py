#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画布预览：把 _layout.json 的分区和所有节点坐标画成一张可缩放的本地网页。

2026-11-27 用户要求「生成一个画布预览」后加。用途是看排布对不对、哪块空着、成片离素材多远，
不用打开 LibTV 一点点拖。

用法：
  python -I canvas_preview.py --project "$P"          # 产出 $P/_审查/画布预览.html
  python -I canvas_preview.py --project "$P" --open

读：_jobs/_layout.json（分区）、_jobs/*.json（每个节点的 x/y/状态）。
不联网、不改任何产物。
"""
import argparse
import glob
import html
import io
import json
import os
import sys
import webbrowser

_s = sys.stdout
try:
    _s.reconfigure(encoding="utf-8")
except Exception:
    pass

ZONE_CN = {"char": "角色区", "prop": "道具区", "scene": "场景区",
           "video": "视频节点区", "final": "成片区", "extra": "额外生成区"}
ZONE_COLOR = {"char": "#e8f1fb", "prop": "#eef7ea", "scene": "#fff6e6",
              "video": "#f1ecfa", "final": "#e8f7f5", "extra": "#f7f0ea"}


def jload(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def nodes(P):
    """收集所有有坐标的节点：[(x, y, w, h, 标签, 状态, 来源文件)]。"""
    out = []
    for f in sorted(glob.glob(os.path.join(P, "_jobs", "*.json"))):
        b = os.path.basename(f)
        if b.startswith("_") or b.endswith(".tmp"):
            continue
        try:
            d = jload(f)
        except Exception:
            continue
        jobs = d.get("jobs") if isinstance(d, dict) else None
        if not jobs:
            continue
        kind = d.get("kind") or ("video" if b.endswith("_video.json") else "image")
        for j in jobs:
            x, y = j.get("x"), j.get("y")
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            if kind == "video":
                w, h = 640, 420
            else:
                w, h = 622, 350
            st = j.get("state") or ""
            label = j.get("name") or j.get("g") or j.get("sid") or j.get("job_id") or "?"
            out.append((x, y, w, h, str(label), st, b))
    return out


def build(P):
    cfg_path = os.path.join(P, "_config.json")
    title = jload(cfg_path).get("title") if os.path.isfile(cfg_path) else os.path.basename(P)
    lay = jload(os.path.join(P, "_jobs", "_layout.json")) if os.path.isfile(
        os.path.join(P, "_jobs", "_layout.json")) else {"zones": {}, "mode": "?"}
    zones = lay.get("zones") or {}
    mode = lay.get("mode") or "blocks"
    ns = nodes(P)

    maxx = max([z["x"] + z["w"] for z in zones.values()] + [n[0] + n[2] for n in ns] + [1000])
    maxy = max([n[1] + n[3] for n in ns] + [1000])
    band_h = maxy

    zdiv = []
    for k in ("char", "prop", "video", "final", "extra", "scene"):
        z = zones.get(k)
        if not z:
            continue
        zdiv.append(
            f'<div class="zone" style="left:{z["x"]}px;top:0;width:{z["w"]}px;height:{band_h}px;'
            f'background:{ZONE_COLOR.get(k, "#f4f4f4")}">'
            f'<span class="zt">{ZONE_CN.get(k, k)}<br><b>x {z["x"]:,}</b> · 宽 {z["w"]:,}</span></div>')

    colors = {"done": "#2e8b57", "submitted": "#c58a00", "submitting": "#c58a00",
              "pending": "#9aa0a6", "failed": "#c0392b", "skipped": "#b0a8a0",
              "blocked": "#7a6fbf", "run_failed": "#c0392b", "node_ready": "#3b6fb5"}
    nd = []
    for x, y, w, h, label, st, src in ns:
        c = colors.get(st, "#8a8a8a")
        op = "1" if st in ("done", "node_ready") else "0.55"
        nd.append(
            f'<div class="n" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
            f'border-color:{c};opacity:{op}" title="{html.escape(label)} · {st or "无状态"} · {src}">'
            f'<i>{html.escape(label.split("·")[0][:14])}</i></div>')

    from collections import Counter
    cnt = Counter(n[5] or "无状态" for n in ns)
    stat = " · ".join(f"{k} <b>{v}</b>" for k, v in cnt.most_common())

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{html.escape(title)} · 画布预览</title>
<style>
 body{{margin:0;background:#f7f7f7;color:#1a1a1a;
   font:13px/1.5 "Microsoft YaHei",system-ui,sans-serif}}
 header{{position:sticky;top:0;z-index:20;background:#fff;border-bottom:1px solid #e3e3e3;
   padding:10px 16px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}}
 h1{{font-size:15px;margin:0}}
 .sum{{color:#666}}
 .sum b{{color:#1a1a1a}}
 label{{display:flex;gap:6px;align-items:center;color:#666}}
 input[type=range]{{width:180px}}
 .legend{{display:flex;gap:10px;margin-left:auto;flex-wrap:wrap}}
 .legend i{{display:inline-block;width:10px;height:10px;border:2px solid;border-radius:2px;margin-right:4px}}
 #wrap{{overflow:auto;height:calc(100vh - 52px);padding:16px}}
 #cv{{position:relative;transform-origin:0 0;background:#fff;box-shadow:0 0 0 1px #e3e3e3}}
 .zone{{position:absolute;border-right:1px dashed #ccc}}
 .zt{{position:sticky;top:0;left:0;display:inline-block;padding:6px 8px;font-size:12px;color:#555;
   background:rgba(255,255,255,.75);border-radius:0 0 6px 0;white-space:nowrap}}
 .n{{position:absolute;border:2px solid #999;border-radius:4px;background:rgba(255,255,255,.55);
   overflow:hidden}}
 .n i{{position:absolute;left:2px;top:1px;font-style:normal;font-size:9px;color:#444;
   white-space:nowrap;max-width:98%;display:none}}
 #cv.zoom .n i{{display:block}}
</style></head><body>
<header><h1>{html.escape(title)} · 画布预览</h1>
 <span class="sum">排布 {mode} · 节点 <b>{len(ns)}</b> · {stat} · 画布 <b>{maxx:,} × {maxy:,}</b> px</span>
 <label>缩放 <input type="range" id="sc" min="4" max="40" value="14"></label>
 <span class="legend">
  <span><i style="border-color:#2e8b57"></i>已出</span>
  <span><i style="border-color:#9aa0a6"></i>待出</span>
  <span><i style="border-color:#3b6fb5"></i>节点就绪</span>
  <span><i style="border-color:#c0392b"></i>失败</span>
 </span></header>
<div id="wrap"><div id="cv">{"".join(zdiv)}{"".join(nd)}</div></div>
<script>
 const cv=document.getElementById('cv'), sc=document.getElementById('sc');
 const W={maxx}, H={maxy};
 function fit(){{
   cv.style.width=W+'px'; cv.style.height=H+'px';
   const s=parseInt(sc.value,10)/100; cv.style.transform='scale('+s+')';
   cv.classList.toggle('zoom', s>0.3);
   cv.parentElement.style.setProperty('--w',(W*s)+'px');
   cv.style.marginBottom=(H*s-H)+'px';
 }}
 sc.addEventListener('input',fit); fit();
</script></body></html>"""
    out_dir = os.path.join(P, "_审查")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "画布预览.html")
    with io.open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    return out, len(ns), maxx, maxy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--open", action="store_true")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    out, n, mx, my = build(P)
    print(f"画布预览 → {out}")
    print(f"  节点 {n} 个，画布 {mx:,} × {my:,} px")
    if a.open:
        webbrowser.open("file:///" + out.replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
