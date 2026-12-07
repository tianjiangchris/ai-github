#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审核总览：把全剧资产图排成一张本地网页，按角色/道具/场景分块，不用在画布上找。

2026-11-27 用户反馈「画布上乱糟糟、审核不方便查看」后加。
画布坐标建好就改不了，所以另开一条不依赖画布的查看通道。

用法：
  python -I contact_sheet.py --project "$P"            # 产出 $P/_审查/审核总览.html
  python -I contact_sheet.py --project "$P" --open     # 产出并尝试用默认浏览器打开

读的东西：01_总表/assets.json（顺序与状态名）+ 本地图片文件；不联网、不改任何产物。
"""
import argparse
import html
import io
import json
import os
import subprocess
import sys
import webbrowser

_s = sys.stdout
try:
    _s.reconfigure(encoding="utf-8")
except Exception:
    pass

TYPE_CN = {"char": "角色", "scene": "场景", "prop": "道具", "other": "其他"}


def jload(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def imgs_of(P, a, sid):
    """这个状态本地有哪些图：[(标签, 相对路径)]。"""
    rel = []
    p2 = os.path.join(P, "03_设定图", sid + ".png")
    p3a = os.path.join(P, "04_精修", sid + ".png")
    p3b = os.path.join(P, "05_多状态", sid + ".png")
    if a["type"] == "char":
        if os.path.isfile(p2):
            rel.append(("画报", "../03_设定图/" + sid + ".png"))
        if os.path.isfile(p3a):
            rel.append(("资产图", "../04_精修/" + sid + ".png"))
    else:
        if os.path.isfile(p2):
            rel.append(("设定图", "../03_设定图/" + sid + ".png"))
    if os.path.isfile(p3b):
        rel.append(("状态图", "../05_多状态/" + sid + ".png"))
    if a["type"] == "scene":
        d = os.path.join(P, "03_设定图", "_清理终稿")
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.startswith(sid) and f.endswith(".png"):
                    rel.append(("清理终稿", "../03_设定图/_清理终稿/" + f))
    return rel


def build(P):
    cfg = jload(os.path.join(P, "_config.json"))
    assets = jload(os.path.join(P, "01_总表", "assets.json"))["assets"]
    order = {"char": 0, "scene": 1, "prop": 2, "other": 3}
    assets = sorted(assets, key=lambda a: (order.get(a["type"], 9), a["id"]))

    rows, stat = [], {"有图": 0, "缺图": 0, "状态": 0}
    for a in assets:
        cells = []
        for st in a["states"]:
            stat["状态"] += 1
            ims = imgs_of(P, a, st["sid"])
            if ims:
                stat["有图"] += 1
            else:
                stat["缺图"] += 1
            _sid = st["sid"]
            fig = "".join(
                f'<figure><img loading="lazy" src="{html.escape(u)}" alt="{_sid}">'
                f'<figcaption>{lab}</figcaption></figure>'
                for lab, u in ims) or '<div class="miss">缺图</div>'
            cells.append(
                f'<div class="cell{" miss-cell" if not ims else ""}">'
                f'<div class="sid">{st["sid"]}</div>'
                f'<div class="lbl">{html.escape(str(st.get("label") or ""))}</div>{fig}</div>')
        rows.append(
            f'<section class="asset {a["type"]}" data-miss="{sum(1 for st in a["states"] if not imgs_of(P, a, st["sid"]))}">'
            f'<h2>{a["id"]} {html.escape(a["name"])}'
            f'<span class="meta">{TYPE_CN.get(a["type"], a["type"])} · {len(a["states"])} 态 · '
            f'挂 {len({b for st in a["states"] for b in st.get("beats") or []})} 幕</span></h2>'
            f'<div class="grid">{"".join(cells)}</div></section>')

    title = html.escape(cfg.get("title") or os.path.basename(P))
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{title} · 审核总览</title>
<style>
 :root{{--bd:#e3e3e3;--ink:#1a1a1a;--dim:#777;--bg:#fafafa}}
 *{{box-sizing:border-box}}
 body{{margin:0;padding:0 0 60px;background:var(--bg);color:var(--ink);
   font:14px/1.6 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}}
 header{{position:sticky;top:0;z-index:9;background:#fff;border-bottom:1px solid var(--bd);
   padding:14px 24px;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}}
 h1{{font-size:17px;margin:0}}
 .sum{{color:var(--dim);font-size:13px}}
 .sum b{{color:var(--ink)}}
 .tools{{margin-left:auto;display:flex;gap:8px}}
 .tools button{{border:1px solid var(--bd);background:#fff;border-radius:16px;padding:4px 12px;
   font-size:13px;cursor:pointer}}
 .tools button.on{{background:#1a1a1a;color:#fff;border-color:#1a1a1a}}
 section.asset{{margin:26px 24px 0;background:#fff;border:1px solid var(--bd);border-radius:10px;padding:16px 18px}}
 section.asset h2{{font-size:15px;margin:0 0 14px;display:flex;align-items:baseline;gap:10px}}
 .meta{{font-weight:400;color:var(--dim);font-size:12px}}
 .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:14px}}
 .cell{{border:1px solid var(--bd);border-radius:8px;padding:8px;background:#fff}}
 .cell.miss-cell{{background:#fff8f6;border-color:#f0c9c0}}
 .sid{{font-family:Consolas,monospace;font-size:12px;color:#0a58ca}}
 .lbl{{font-size:12px;color:var(--dim);margin-bottom:6px;min-height:18px}}
 figure{{margin:0 0 6px}}
 figure img{{width:100%;height:auto;border-radius:5px;border:1px solid #eee;display:block}}
 figure figcaption{{font-size:11px;color:var(--dim);margin-top:2px}}
 .miss{{padding:26px 0;text-align:center;color:#c0392b;border:1px dashed #e0b4ac;border-radius:6px}}
 body.onlymiss section[data-miss="0"]{{display:none}}
 body.onlychar section:not(.char){{display:none}}
</style></head><body>
<header><h1>{title} · 审核总览</h1>
 <span class="sum">资产 <b>{len(assets)}</b> · 状态 <b>{stat["状态"]}</b> ·
   有图 <b>{stat["有图"]}</b> · 缺图 <b>{stat["缺图"]}</b></span>
 <span class="tools">
  <button onclick="document.body.classList.toggle('onlymiss');this.classList.toggle('on')">只看缺图</button>
  <button onclick="document.body.classList.toggle('onlychar');this.classList.toggle('on')">只看角色</button>
 </span></header>
{"".join(rows)}
</body></html>"""
    out_dir = os.path.join(P, "_审查")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "审核总览.html")
    with io.open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    return out, stat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--open", action="store_true")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    out, stat = build(P)
    print(f"审核总览 → {out}")
    print(f"  资产 {len(jload(os.path.join(P, '01_总表', 'assets.json'))['assets'])} 个"
          f"／状态 {stat['状态']} 个／有图 {stat['有图']}／缺图 {stat['缺图']}")
    if a.open:
        try:
            webbrowser.open("file:///" + out.replace("\\", "/"))
        except Exception as e:
            print(f"（打不开浏览器：{e}，手动双击这个 html 即可）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
