#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""p3a 收尾：把大头三格与全身三视图拼成一张合图。

两张图原本是分开出的（面部 21:9、三视图 4:3），拼成一张便于一次性看完整造型。
**2026-12-07 起改为上下拼**：头部三格在上、全身三格在下；全身图先裁掉外围白边再拼，
三格靠得紧、不留大片空白。纯白底。

改版前的横向拼法保留在 `--no-fit` 里（左边大头、右边全身），只作历史对照与像素存档。

**默认出平台合规版（2026-12-01 起）**：平台对参考图有两条硬线——任一边小于 6000px、
宽高比 0.4–2.5。21:9 与 4:3 等高并排的比例恒等于 2.333+1.333=3.667，与分辨率无关，
缩多小都过不了，所以默认改成「缩到 5990 宽 + 上下补白到比例 2.45」，产物 5990×2445。
比例不足时补左右白边。这样一张图同时满足两条线，也顺带压进 20MB 上传上限。

`--no-fit` 退回老形态（像素基准存档用）：
- `--equal max`（老默认）等高贴齐：把较矮的大头放大到三视图高度，两列顶底齐平、无白边，
  产物 9142×2490。**这个尺寸现在挂到生成节点会被平台打回**，只留作对照。
- `--equal none` 原尺寸直贴：两张按出图像素 1:1，矮的下方留白（`--align top|center`）
- `--width N` 限定总宽：两张等比缩到同高并锁总宽

用法：
    python scripts/stitch_assets.py --project <项目> --sid C002-1
    python scripts/stitch_assets.py --project <项目> --sid C001-10 --from-single
    python scripts/stitch_assets.py --face a.png --body b.png --out c.png
    python scripts/stitch_assets.py --project <项目> --sid C002-1 --no-fit --equal none

`--from-single`（2026-12-03）：非人类状态（犬形/兽形/宠物）不出人物两段式，只有一张
`03_设定图/<sid>.png`（主体占满，无剪影与刻度线）。⑤ 视频节点统一按 `04_精修/<sid>_资产合图.png`
找参考、`video_gate --pre` 也要这个文件在，所以这里把那张单图**原样**复制到合图位：
不拼、不缩放、不改内容。它不是「拼」出来的第二张图，是人形两段式在非人类上的等价物。

PNG 无损，不做任何锐化或像素增强。
"""
import argparse
import glob
import io
import math
import os
import shutil
import sys

from PIL import Image

W6K = 6144          # 可选的宽度上限（只有显式 --width 才用）
GAP = 60            # 原尺寸直贴时的白缝
GAP_EQUAL = 12      # 等高贴齐时的细缝（2026-11-29 用户定）
MARGIN = 40         # 四周白边（只用于非等高模式）

# 平台参考图硬线（2026-12-01 实测报错文案）：任一边 <6000px、宽高比 0.4–2.5。
# 留一点余量，避免卡在边界上被四舍五入判超。
PLAT_MAX_W = 5990
PLAT_MAX_H = 5990
PLAT_RATIO = 2.45


def trim_white(im, tol=28, pad=10, step=4):
    """裁掉整图外围的白边（三视图格子外的留白）。格子之间的白缝不动。

    出图的"白底"不干净：四角实测 227–249，还有轻微渐变，直接按纯白 255 判差异裁不掉。
    这里取四角最大值当背景色，逐行逐列从外向内扫，一行里 99% 的采样点都接近背景色才算空行。
    停止条件是"遇到第一个有内容的行/列"，所以只会裁掉真正的外圈。
    """
    g = im.convert("L")
    w, h = g.size
    px = g.load()
    bg = max(px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1])

    def row_empty(y):
        n = hit = 0
        for x in range(0, w, step):
            n += 1
            if abs(px[x, y] - bg) > tol:
                hit += 1
        return hit <= max(1, n * 0.01)

    def col_empty(x):
        n = hit = 0
        for y in range(0, h, step):
            n += 1
            if abs(px[x, y] - bg) > tol:
                hit += 1
        return hit <= max(1, n * 0.01)

    top = 0
    while top < h - 1 and row_empty(top):
        top += 1
    bot = h - 1
    while bot > top and row_empty(bot):
        bot -= 1
    left = 0
    while left < w - 1 and col_empty(left):
        left += 1
    right = w - 1
    while right > left and col_empty(right):
        right -= 1

    if right <= left or bot <= top:
        return im
    return im.crop((max(0, left - pad), max(0, top - pad),
                    min(w, right + 1 + pad), min(h, bot + 1 + pad)))


def stitch_stack(face_path, body_path, out_path, gap=GAP_EQUAL,
                 max_w=PLAT_MAX_W, max_h=PLAT_MAX_H):
    """头部三格在上、全身三格在下，纵向拼。全身图先裁掉外围白边。

    宽度统一取两者较窄的一方（避免把小图放大）；总高超过平台 6000 线时整图等比缩。
    """
    a = Image.open(face_path).convert("RGB")
    b = trim_white(Image.open(body_path).convert("RGB"))
    ra = a.size[0] / a.size[1]
    rb = b.size[0] / b.size[1]

    w = min(a.size[0], b.size[0], max_w)
    ha, hb = round(w / ra), round(w / rb)
    if ha + gap + hb > max_h:
        k = max_h / (ha + gap + hb)
        w = max(1, int(w * k))
        ha, hb = round(w / ra), round(w / rb)

    a2 = a.resize((w, ha), Image.LANCZOS)
    b2 = b.resize((w, hb), Image.LANCZOS)
    ch = ha + gap + hb

    # 太窄（比例低于 0.4）时补左右白边，防止竖条过不了平台宽高比
    cw = w
    if cw / ch < 0.4:
        cw = int(math.ceil(ch * 0.4))
    canvas = Image.new("RGB", (cw, ch), (255, 255, 255))
    ox = (cw - w) // 2
    canvas.paste(a2, (ox, 0))
    canvas.paste(b2, (ox, ha + gap))
    canvas.save(out_path)
    return canvas.size, a.size, b.size, (w, ha, hb)


def stitch_fit(face_path, body_path, out_path, gap=GAP_EQUAL,
               max_w=PLAT_MAX_W, ratio=PLAT_RATIO):
    """直接按合规尺寸拼，一次重采样，不做「先放大再缩小」。

    左右并排的比例等于两张原图比例之和，缩尺寸改不了它；这里先把两张缩到同一内容高度，
    内容高度由目标总宽反推，再把白边补在上下（宽了）或左右（高了），最后落在比例上限内。
    """
    a = Image.open(face_path).convert("RGB")
    b = Image.open(body_path).convert("RGB")
    ra, rb = a.size[0] / a.size[1], b.size[0] / b.size[1]

    usable = max_w - gap
    h = usable / (ra + rb)          # 内容高度
    wa, wb = max(1, round(h * ra)), max(1, round(h * rb))
    h = round(h)

    a2 = a.resize((wa, h), Image.LANCZOS)
    b2 = b.resize((wb, h), Image.LANCZOS)
    cw = wa + gap + wb
    ch = h
    ox, oy = 0, 0
    if cw / ch > ratio:              # 太宽：上下补白
        ch = int(math.ceil(cw / ratio))
        oy = (ch - h) // 2
    elif cw / ch < 0.4:              # 太高：左右补白
        new_w = int(math.ceil(ch * 0.4))
        ox = (new_w - cw) // 2
        cw = new_w
    canvas = Image.new("RGB", (cw, ch), (255, 255, 255))
    canvas.paste(a2, (ox, oy))
    canvas.paste(b2, (ox + wa + gap, oy))
    canvas.save(out_path)
    return canvas.size, a.size, b.size, (wa, wb, h)


def _newest(patterns):
    files = []
    for pat in patterns:
        files += glob.glob(pat)
    if not files:
        return None
    return max(files, key=lambda f: (os.path.getmtime(f), len(f)))


def find_pair(P, sid):
    """在 _jobs/assets、04_精修 与项目根目录找该 sid 的面部与三视图，取最新的一份。

    2026-12-01：p3a 走 build_jobs 以后产物落在 04_精修/，原来只找 _jobs/assets 会报"缺图"。
    """
    roots = [os.path.join(P, "_jobs", "assets"), os.path.join(P, "04_精修"), P]
    face = body = None
    for r in roots:
        face = face or _newest([os.path.join(r, f"{sid}_面部*.png"), os.path.join(r, f"{sid}_面部*.jpg"),
                                os.path.join(r, f"{sid}_状态面部*.png")])
        body = body or _newest([os.path.join(r, f"{sid}_三视图*.png"), os.path.join(r, f"{sid}_三视图*.jpg"),
                                os.path.join(r, f"{sid}_多状态三视图*.png")])
    return face, body


def _is_support(P, sid):
    """45 号：配角档的合图左列固定用首图大头（换装不另出头），其余档沿用本套装造自己的头。"""
    try:
        ap = os.path.join(P, "01_总表", "assets.json")
        if not os.path.isfile(ap):
            return False
        import json as _j
        for a in _j.load(io.open(ap, encoding="utf-8")).get("assets", []):
            if any(s.get("sid") == sid for s in a.get("states", [])):
                return str(a.get("tier") or "") == "配角"
    except Exception:  # noqa: BLE001
        pass
    return False


def base_face_sid(P, sid):
    """配对表里这套装造的基准状态（pair.base_of）；没有配对表或总表时返回 None。"""
    import json
    pp = os.path.join(P, "01_总表", "配对.json")
    ap = os.path.join(P, "01_总表", "assets.json")
    if not (os.path.isfile(pp) and os.path.isfile(ap)):
        return None
    if _is_support(P, sid):
        return sid.split("-")[0] + "-1"
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import pair as PAI
        d = json.load(io.open(pp, encoding="utf-8"))
        order = PAI.char_states(json.load(io.open(ap, encoding="utf-8"))).get(sid.split("-")[0], [])
        return PAI.base_of(d, order, sid) if sid in order else None
    except Exception:  # noqa: BLE001
        return None


def find_single(P, sid):
    """非人类状态的唯一一张资产图：`03_设定图/<sid>.png`，有重出件（`<sid>_重出N.png`）取最新。"""
    cand = glob.glob(os.path.join(P, "03_设定图", f"{sid}.png"))
    cand += glob.glob(os.path.join(P, "03_设定图", f"{sid}_重出*.png"))
    return max(cand, key=lambda f: os.path.getmtime(f)) if cand else None


def stitch(face_path, body_path, out_path, width=0, gap=None, margin=MARGIN,
           align="top", equal="max"):
    a = Image.open(face_path).convert("RGB")
    b = Image.open(body_path).convert("RGB")

    # 显式给 --width 时以限宽为准，不再做等高
    eq = equal in ("min", "max") and not (width and width > 0)
    if gap is None:
        gap = GAP_EQUAL if eq else GAP

    if width and width > 0:
        # 限定总宽：两张等比缩到同高，高度由宽度反推
        ra, rb = a.size[0] / a.size[1], b.size[0] / b.size[1]
        usable = width - 2 * margin - gap
        h = usable / (ra + rb)
        wa, wb = int(round(h * ra)), int(round(h * rb))
        h = int(round(h))
        a2 = a.resize((wa, h), Image.LANCZOS)
        b2 = b.resize((wb, h), Image.LANCZOS)
        canvas = Image.new("RGB", (2 * margin + wa + gap + wb, h + 2 * margin), (255, 255, 255))
        canvas.paste(a2, (margin, margin))
        canvas.paste(b2, (margin + wa + gap, margin))
        canvas.save(out_path)
        return canvas.size, a.size, b.size

    if eq:
        # 等高贴齐：`max`（默认）把较矮者放大到较高者，`min` 缩到较矮者。
        # 放大方向只向上：不缩小任何一张，三视图零损失。
        h = max(a.size[1], b.size[1]) if equal == "max" else min(a.size[1], b.size[1])
        wa = int(round(a.size[0] * h / a.size[1]))
        wb = int(round(b.size[0] * h / b.size[1]))
        a2 = a.resize((wa, h), Image.LANCZOS) if a.size != (wa, h) else a
        b2 = b.resize((wb, h), Image.LANCZOS) if b.size != (wb, h) else b
        canvas = Image.new("RGB", (wa + gap + wb, h), (255, 255, 255))
        canvas.paste(a2, (0, 0))
        canvas.paste(b2, (wa + gap, 0))
        canvas.save(out_path)
        return canvas.size, a.size, b.size

    # 原尺寸直贴：两张都按出图像素 1:1，不缩不放；align=top 顶对齐、矮的下方留白，
    # align=center 垂直居中、上下均分
    wa, ha = a.size
    wb, hb = b.size
    h = max(ha, hb)
    a2, b2 = a, b
    canvas = Image.new("RGB", (2 * margin + wa + gap + wb, h + 2 * margin), (255, 255, 255))
    if align == "center":
        ya = margin + (h - a2.size[1]) // 2
        yb = margin + (h - b2.size[1]) // 2
    else:
        ya = yb = margin
    canvas.paste(a2, (margin, ya))
    canvas.paste(b2, (margin + wa + gap, yb))
    canvas.save(out_path)
    return canvas.size, a.size, b.size


def main():
    ap = argparse.ArgumentParser(description="把大头三格与全身三视图拼成合图（上头部、下全身）")
    ap.add_argument("--project")
    ap.add_argument("--sid", action="append", help="角色 sid，可重复")
    ap.add_argument("--face")
    ap.add_argument("--body")
    ap.add_argument("--out")
    ap.add_argument("--no-fit", action="store_true",
                    help="退回老形态（横向：左头部右全身），不做平台合规处理（像素基准存档用）。"
                         "此时 --equal/--width/--align 才生效；产物会被生成节点打回，别拿去挂参考")
    ap.add_argument("--from-single", action="store_true",
                    help="非人类状态专用：没有面部/三视图可拼，把 03_设定图/<sid>.png 原样复制到 "
                         "04_精修/<sid>_资产合图.png（同一张图，不缩放不改内容）")
    ap.add_argument("--width", type=int, default=0,
                    help="只在 --no-fit 下生效：等比缩到同高并锁该总宽")
    ap.add_argument("--equal", nargs="?", const="max", choices=["max", "min", "none"], default="max",
                    help="只在 --no-fit 下生效：max＝等高贴齐（9142×2490，超平台限制）；"
                         "min 缩到较矮者；none 原尺寸直贴")
    ap.add_argument("--align", default="top", choices=["top", "center"],
                    help="只在 --no-fit --equal none 时生效：top 顶对齐／center 垂直居中")
    ap.add_argument("--gap", type=int, default=None,
                    help=f"两图之间的白缝，缺省按模式取（合规版 {GAP_EQUAL}／其它 {GAP}）")
    ap.add_argument("--margin", type=int, default=MARGIN,
                    help="只在 --no-fit 下生效：四周白边")
    a = ap.parse_args()

    if a.from_single:
        if not (a.project and a.sid):
            ap.error("--from-single 需要 --project 与 --sid")
        P = os.path.abspath(a.project)
        bad = 0
        for sid in a.sid:
            face, body = find_pair(P, sid)
            if face or body:
                print(f"✗ {sid} 有面部/三视图（面部 {'有' if face else '无'}、三视图 {'有' if body else '无'}），"
                      f"这是人类两段式状态：跑 stitch_assets.py --project <项目> --sid {sid} 正常拼", file=sys.stderr)
                bad += 1
                continue
            src = find_single(P, sid)
            if not src:
                print(f"✗ {sid} 找不到 03_设定图/{sid}.png（非人类资产图还没出）", file=sys.stderr)
                bad += 1
                continue
            out = os.path.join(P, "04_精修", f"{sid}_资产合图.png")
            os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
            shutil.copyfile(src, out)
            sz = Image.open(out).size
            print(f"✓ {out}")
            print(f"  非人类状态没有两段式：{os.path.basename(src)} 原样落合图位（不拼不缩放）"
                  f"  输出 {sz[0]}×{sz[1]}＝{sz[0]/sz[1]:.2f}")
        return 1 if bad else 0

    jobs = []
    if a.face and a.body:
        jobs.append((a.face, a.body, a.out or "assets_6k.png"))
    elif a.project and a.sid:
        P = os.path.abspath(a.project)
        for sid in a.sid:
            f, b = find_pair(P, sid)
            if b and not f:
                # 2026-12-06：非完全换装状态不出新大头，左列用这套装造基准状态（首状态或最近一次完全换装）的面部
                bs = base_face_sid(P, sid)
                if bs and bs != sid:
                    f = find_pair(P, bs)[0]
                    if f:
                        print(f"  {sid} 没有自己的面部：左列取基准状态 {bs} 的 {os.path.basename(f)}")
            if not (f and b):
                print(f"⚠ {sid} 缺图：面部 {'有' if f else '无'}、三视图 {'有' if b else '无'}"
                      f"（找的是 {sid}*面部*.png 与 {sid}*三视图*.png）", file=sys.stderr)
                continue
            # 与 pair.py 的 `04_精修/<sid>_资产合图.png`、p3a.json 的 out 对齐；
            # 老默认写的是 _jobs/assets，与文档和验收门禁对不上（2026-12-01 修正）
            out = a.out or os.path.join(P, "04_精修", f"{sid}_资产合图.png")
            jobs.append((f, b, out))
    else:
        ap.error("要么给 --face 与 --body，要么给 --project 与 --sid")

    if not jobs:
        return 1

    for face, body, out in jobs:
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        if a.no_fit:
            size, sa, sb = stitch(face, body, out, a.width, a.gap, a.margin, a.align, a.equal)
            print(f"✓ {out}")
            if a.equal == "max" and not a.width:
                mode = "等高贴齐·放大较矮者，无白边（超平台限制，仅存档）"
            elif a.equal == "min" and not a.width:
                mode = "等高贴齐·缩到较矮者，无白边（超平台限制，仅存档）"
            elif a.width:
                mode = f"等比缩到同高、总宽 {a.width}（仅存档）"
            else:
                mode = "原尺寸直贴，未缩放，" + ("垂直居中" if a.align == "center" else "顶对齐")
        else:
            gap = GAP_EQUAL if a.gap is None else a.gap
            size, sa, sb, cell = stitch_stack(face, body, out, gap)
            print(f"✓ {out}")
            mode = (f"平台合规版（上头部下全身、全身已裁白边）；"
                    f"上 {cell[0]}×{cell[1]} ＋ {gap} ＋ 下 {cell[0]}×{cell[2]}")
        print(f"  输出 {size[0]}×{size[1]}＝{size[0]/size[1]:.2f}（{mode}）"
              f"  上 {os.path.basename(face)} {sa[0]}×{sa[1]}"
              f"  下 {os.path.basename(body)} {sb[0]}×{sb[1]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
