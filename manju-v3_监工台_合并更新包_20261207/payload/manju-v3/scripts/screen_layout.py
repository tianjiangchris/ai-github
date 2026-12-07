#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""站位几何：空间档案坐标 + 人物坐标 + 机位 → 该机位下每个人的画面落点。

为什么要有这个：站位图的一致性不是形容词问题，是同一个世界坐标在不同机位下
投影出的不同画面位置。只要人物坐标和机位都写死在同一个房间坐标系里，
"换机位后人物还在原来的地方"就是可算的、可核的，不靠模型理解。

输入三样：
  1. 空间档案 01_总表/空间档案/<场景>.json（manju-space/v2，x 东正、y 北正、米）
  2. 站位 shift.json：{"code":"4-1C","people":[{"name":"伊莱娜","x":8,"y":12.6,"h":1.70,"face":0}]}
     face：0=朝北(+y)、90=朝东(+x)、180=朝南
  3. 机位 --cam cx,cy,lookx,looky,hfov

输出：
  plan.png     平面图（房间构件、机位、视锥、人物与朝向）
  wire.png     该机位的线框透视图（跟场景图同画幅，可对位）
  overlay.png  线框压在场景图上，用来核机位对不对
  layout.md    人物落点表（u/v、占画面高、谁挡谁、与布景前后关系）

用法：
  python -I screen_layout.py --project "$P" --scene S009 --shift s.json \
      --cam 3.4,7.6,8.4,18.6,52 --tag 021 --overlay "05_多状态/_试验B/S009-1_021侧面.png"
"""
import argparse
import json
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFont

_s = sys.stdout
try:
    _s.reconfigure(encoding="utf-8")
except Exception:
    pass

RATIOS = {"16:9": (2048, 1152), "9:16": (1080, 1920)}
W, H = RATIOS["16:9"]      # 默认与场景图同画幅，main() 按 --ratio 改
PPM = 46                   # 平面图 像素/米

HEIGHT = {
    "door": (0.0, 3.6),
    "window": (3.0, 6.8),
    "column": (0.0, 9.2),
    "platform": (0.0, 0.45),
    "block": (0.45, 1.85),
    "table": (0.0, 0.95),
    "drape": (3.2, 7.2),
    "light": (6.4, 7.4),
    "zone": None,
}
# 单件覆盖（只写跟 kind 默认不一样的）
OVERRIDE = {"table_council": (0.0, 0.78)}


def load_scene(project, sid):
    p = os.path.join(project, "01_总表", "空间档案", f"{sid}.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def font(sz):
    for n in ("msyh.ttc", "simhei.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(n, sz)
        except Exception:
            continue
    return ImageFont.load_default()


# ---------- 相机 ----------

class Cam:
    def __init__(self, cx, cy, lookx, looky, focal=None, hfov=None, eye=1.55, pitch=0.0):
        self.cx, self.cy, self.eye = cx, cy, eye
        self.yaw = math.atan2(lookx - cx, looky - cy)   # 0=北，顺时针为正（朝东）
        self.pitch = math.radians(pitch)
        self.PW, self.PH = W, H      # 投影框（场景图那张）
        self.CW, self.CH = W, H      # 输出画布
        self.crop_x0 = 0.0           # 竖幅取条：左边在投影框里的位置（0–1）
        if focal:
            self.f = focal
        else:
            self.f = (W / 2.0) / math.tan(math.radians(hfov) / 2.0)
        self.hfov = 2 * math.atan(self.PW / 2.0 / self.f)
        self.vfov = 2 * math.atan(self.PH / 2.0 / self.f)

    def set_canvas(self, cw, ch, crop_x0=0.0):
        """竖屏口径：从投影框里取一竖条。crop_x0=0.5 是居中，>0.5 取偏右。"""
        self.CW, self.CH = cw, ch
        self.crop_x0 = crop_x0
        self.wfrac = (cw / ch) / (self.PW / self.PH)
        self.scale = ch / self.PH
        self.hfov = 2 * math.atan((self.PW * self.wfrac) / 2.0 / self.f)   # 取条后的可见横向视角

    def project(self, x, y, z, raw=False):
        dx, dy = x - self.cx, y - self.cy
        s, c = math.sin(self.yaw), math.cos(self.yaw)
        depth = dx * s + dy * c                 # 沿视轴
        lateral = dx * c - dy * s               # 右手为正
        if depth <= 0.15:
            return None
        u = self.PW / 2.0 + self.f * lateral / depth
        # 俯仰：绕相机横轴旋转
        up = (z - self.eye)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        v_up = up * cp - depth * sp
        dep = depth * cp + up * sp
        if dep <= 0.15:
            return None
        v = self.PH / 2.0 - self.f * v_up / dep
        if not raw and (self.crop_x0 or self.CW != self.PW):
            wf = getattr(self, "wfrac", 1.0)
            sc = getattr(self, "scale", 1.0)
            u = (u - self.crop_x0 * self.PW) * sc
            v = v * sc
        return (u, v, dep)

    def bearing(self, x, y):
        return math.degrees(math.atan2(x - self.cx, y - self.cy))


# ---------- 平面图 ----------

def draw_plan(scene, cam, people, path, title):
    w, d = scene["size"]["w"], scene["size"]["d"]
    iw, ih = int(w * PPM) + 120, int(d * PPM) + 120
    im = Image.new("RGB", (iw, ih), (250, 249, 246))
    dr = ImageDraw.Draw(im)
    ox, oy = 60, 60

    def px(x, y):
        return (ox + x * PPM, oy + (d - y) * PPM)      # 北在上

    def rpx(x0, y0, x1, y1):
        a, b = px(x0, y0), px(x1, y1)
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]

    dr.rectangle(rpx(0, 0, w, d), outline=(40, 40, 40), width=3)
    # 2 米网格
    for gx in range(0, int(w) + 1, 2):
        dr.line([px(gx, 0), px(gx, d)], fill=(228, 226, 220))
    for gy in range(0, int(d) + 1, 2):
        dr.line([px(0, gy), px(w, gy)], fill=(228, 226, 220))

    for c in scene["fixed"]:
        k = c["kind"]
        if k == "zone":
            continue
        if "rect" in c:
            x, y, cw, cd = c["rect"]
            col = (150, 150, 150)
            if k == "table":
                col = (176, 143, 96)
            elif k == "platform":
                col = (196, 180, 152)
            elif k == "block":
                col = (140, 120, 96)
            dr.rectangle(rpx(x, y, x + cw, y + cd), fill=col, outline=(90, 90, 90))
        elif "at" in c and isinstance(c["at"], list):
            x, y = c["at"]
            r = (c.get("size", 0.4) / 2.0) * PPM
            cx_, cy_ = px(x, y)
            dr.ellipse([cx_ - r, cy_ - r, cx_ + r, cy_ + r], fill=(120, 120, 120), outline=(60, 60, 60))
        elif "at" in c and isinstance(c["at"], (int, float)):
            # 墙上的门窗
            if c["wall"] in ("S", "N"):
                yy = 0 if c["wall"] == "S" else d
                a, b = c["at"] - c["width"] / 2, c["at"] + c["width"] / 2
                dr.line([px(a, yy), px(b, yy)], fill=(200, 60, 60), width=6)
            else:
                xx = 0 if c["wall"] == "W" else w
                a, b = c["at"] - c["width"] / 2, c["at"] + c["width"] / 2
                dr.line([px(xx, a), px(xx, b)], fill=(60, 110, 200), width=6)

    # 机位 + 视锥
    cp = px(cam.cx, cam.cy)
    reach = 26
    for ang in (-cam.hfov / 2, cam.hfov / 2):
        a = cam.yaw + ang
        dr.line([cp, px(cam.cx + math.sin(a) * reach, cam.cy + math.cos(a) * reach)],
                fill=(230, 80, 40), width=2)
    dr.ellipse([cp[0] - 7, cp[1] - 7, cp[0] + 7, cp[1] + 7], fill=(230, 80, 40))
    dr.text((cp[0] + 10, cp[1] - 8), "CAM", fill=(230, 80, 40), font=font(20))

    # 人物
    for p in people:
        x, y = p["x"], p["y"]
        q = px(x, y)
        col = (40, 110, 200) if p.get("side") != "b" else (120, 60, 180)
        dr.ellipse([q[0] - 9, q[1] - 9, q[0] + 9, q[1] + 9], fill=col, outline=(255, 255, 255))
        fa = math.radians(p.get("face", 0))
        dr.line([q, (q[0] + math.sin(fa) * 34, q[1] - math.cos(fa) * 34)], fill=col, width=3)
        dr.text((q[0] + 12, q[1] + 6), p["name"], fill=col, font=font(20))

    dr.text((20, 16), title, fill=(30, 30, 30), font=font(24))
    dr.text((20, ih - 34), "北 ↑   红=门 蓝=窗 橙=机位视锥   坐标单位米", fill=(90, 90, 90), font=font(18))
    im.save(path)


# ---------- 线框透视图 ----------

def box_edges(x, y, z0, z1, cw, cd):
    p = [(x, y), (x + cw, y), (x + cw, y + cd), (x, y + cd)]
    e = []
    for i in range(4):
        ax, ay = p[i]
        bx, by = p[(i + 1) % 4]
        e.append(((ax, ay, z0), (bx, by, z0)))
        e.append(((ax, ay, z1), (bx, by, z1)))
        e.append(((ax, ay, z0), (ax, ay, z1)))
    return e


def _fit(im, x0=0.5):
    """把底图裁到目标画幅再缩放：换画幅时叠图才不会把透视拉变形。
    x0：取条的左边位置（0–1），跟 Cam 的 crop_x0 一致。"""
    tr = W / H
    r = im.width / im.height
    if r > tr:
        nw = int(im.height * tr)
        left = int((im.width - nw) * x0)
        im = im.crop((left, 0, left + nw, im.height))
    elif r < tr:
        nh = int(im.width / tr)
        top = int((im.height - nh) * 0.4)
        im = im.crop((0, top, im.width, top + nh))
    return im.resize((W, H))


def draw_wire(scene, cam, people, path, overlay=None, labels=False):
    w, d, h = scene["size"]["w"], scene["size"]["d"], scene["size"]["h"]
    base = Image.new("RGB", (W, H), (245, 244, 240)) if overlay is None else \
        _fit(Image.open(overlay).convert("RGB"), getattr(cam, "crop_x0", 0.5) if cam.CW != cam.PW else 0.5)
    dr = ImageDraw.Draw(base, "RGBA")
    RED = (255, 50, 30, 210)

    def line(a, b, col=RED, wd=3):
        pa, pb = cam.project(*a), cam.project(*b)
        if pa and pb:
            dr.line([pa[:2], pb[:2]], fill=col, width=wd)

    # 地面网格 + 房间轮廓
    for gx in range(0, int(w) + 1, 2):
        line((gx, 0, 0), (gx, d, 0), (255, 50, 30, 70), 1)
    for gy in range(0, int(d) + 1, 2):
        line((0, gy, 0), (w, gy, 0), (255, 50, 30, 70), 1)
    for e in box_edges(0, 0, 0, h, w, d):
        line(e[0], e[1], (255, 30, 10, 230), 3)

    for c in scene["fixed"]:
        k = c["kind"]
        if k in ("zone", "drape", "light"):
            continue
        z = OVERRIDE.get(c["id"]) or HEIGHT.get(k)
        if not z:
            continue
        if "rect" in c:
            x, y, cw, cd = c["rect"]
            for e in box_edges(x, y, z[0], z[1], cw, cd):
                line(e[0], e[1], (200, 20, 20, 170), 2)
            if labels:
                p = cam.project(x + cw / 2, y + cd / 2, z[1])
                if p:
                    dr.text(p[:2], c["id"], fill=(150, 0, 0, 255), font=font(22))

    # 门窗开口
    for c in scene["fixed"]:
        if c["kind"] in ("door", "window") and isinstance(c.get("at"), (int, float)):
            z = HEIGHT[c["kind"]]
            a, b = c["at"] - c["width"] / 2, c["at"] + c["width"] / 2
            if c["wall"] == "S":
                pts = [(a, 0, z[0]), (b, 0, z[0]), (b, 0, z[1]), (a, 0, z[1]), (a, 0, z[0])]
            elif c["wall"] == "N":
                pts = [(a, d, z[0]), (b, d, z[0]), (b, d, z[1]), (a, d, z[1]), (a, d, z[0])]
            elif c["wall"] == "E":
                pts = [(w, a, z[0]), (w, b, z[0]), (w, b, z[1]), (w, a, z[1]), (w, a, z[0])]
            else:
                pts = [(0, a, z[0]), (0, b, z[0]), (0, b, z[1]), (0, a, z[1]), (0, a, z[0])]
            for i in range(len(pts) - 1):
                line(pts[i], pts[i + 1], (0, 120, 255, 230), 3)

    # 地平线
    hz = cam.project(cam.cx + math.sin(cam.yaw) * 60, cam.cy + math.cos(cam.yaw) * 60, cam.eye)
    if hz:
        dr.line([(0, hz[1]), (W, hz[1])], fill=(0, 160, 90, 120), width=2)

    # 人物：竖直杆 + 肩宽 + 头
    for p in people:
        x, y, hh = p["x"], p["y"], p.get("h", 1.75)
        half = p.get("w", 0.24)
        foot = cam.project(x, y, 0)
        head = cam.project(x, y, hh)
        if not (foot and head):
            continue
        col = (0, 90, 255, 255) if foot[2] < 6 else (0, 90, 255, 210)
        # 左右肩（垂直于视线方向）
        s, c = math.sin(cam.yaw), math.cos(cam.yaw)
        lx, ly = x + c * half, y - s * half
        rx, ry = x - c * half, y + s * half
        for zz in (0.0, hh * 0.98):
            pl, pr = cam.project(lx, ly, zz), cam.project(rx, ry, zz)
            if pl and pr:
                dr.line([pl[:2], pr[:2]], fill=col, width=3)
        dr.line([foot[:2], head[:2]], fill=col, width=4)
        dr.ellipse([head[0] - 8, head[1] - 8, head[0] + 8, head[1] + 8], outline=col, width=3)
        if labels:
            dr.text((foot[0] + 8, foot[1] - 10), p["name"], fill=col, font=font(24))

    base.save(path)


# ---------- 落点表 ----------

def analyse(scene, cam, people):
    rows = []
    for p in people:
        f = cam.project(p["x"], p["y"], 0)
        hd = cam.project(p["x"], p["y"], p.get("h", 1.75))
        if not (f and hd):
            continue
        rows.append({
            "name": p["name"], "x": p["x"], "y": p["y"],
            "dist": round(f[2], 2),
            "u": round(f[0] / W, 3), "v_foot": round(f[1] / H, 3),
            "v_head": round(hd[1] / H, 3),
            "hf": round((f[1] - hd[1]) / H, 3),
            "face": p.get("face", 0),
        })
    # 两人之间的空档（占画面宽的百分比）：换画幅后这一步最容易失真
    for i, a in enumerate(rows):
        for b in rows[i+1:]:
            bw_a = cam.f * 0.5 / a["dist"] / cam.CW
            bw_b = cam.f * 0.5 / b["dist"] / cam.CW
            gap = abs(a["u"] - b["u"]) - (bw_a + bw_b) / 2
            a.setdefault("gaps", []).append((b["name"], round(gap, 3)))
    # 谁挡谁
    occ = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            near, far = (a, b) if a["dist"] < b["dist"] else (b, a)
            if abs(near["u"] - far["u"]) < 0.5 * (near["hf"] + far["hf"]) * 0.9:
                occ.append((near["name"], far["name"], round(far["dist"] - near["dist"], 2)))
    return rows, occ


def quadrant(u, v):
    hx = "左" if u < 0.34 else ("中" if u < 0.67 else "右")
    hy = "上" if v < 0.34 else ("中" if v < 0.67 else "下")
    return f"{hy}{hx}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--scene", required=True)
    ap.add_argument("--shift", required=True)
    ap.add_argument("--cam", required=True, help="cx,cy,lookx,looky,hfov")
    ap.add_argument("--ratio", default="16:9", choices=list(RATIOS))
    ap.add_argument("--plate-ratio", default="16:9", choices=list(RATIOS),
                    help="参考图1（场景空景）的画幅；跟 --ratio 不同时按 --crop-x 取条")
    ap.add_argument("--crop-x", type=float, default=0.5,
                    help="竖幅取条的左边位置，0–1；0.5 居中，越大越偏画面右")
    ap.add_argument("--auto-x0", action="store_true",
                    help="按人物在底图里的位置自动取条（人物重心落在画面中线）")
    ap.add_argument("--focal-k", type=float, default=None,
                    help="镜头焦距＝k×画幅高度（跨画幅换算法：16:9 里 hfov 55° 约等于 k 1.71）")
    ap.add_argument("--eye", type=float, default=1.55)
    ap.add_argument("--pitch", type=float, default=0.0)
    ap.add_argument("--tag", default="cam")
    ap.add_argument("--out", default=None)
    ap.add_argument("--overlay", default=None)
    ap.add_argument("--crop-out", default=None, help="把取好的竖条存成 PNG，当 9:16 空景用")
    a = ap.parse_args()

    global W, H
    W, H = RATIOS[a.plate_ratio]          # 先按底图画幅投影

    scene = load_scene(a.project, a.scene)
    shift = json.load(open(a.shift, encoding="utf-8"))
    people = shift["people"]
    parts = [float(x) for x in a.cam.split(",")]
    cx, cy, lx, ly = parts[:4]
    hf = parts[4] if len(parts) > 4 else None
    if parts[4:] == [] and not a.focal_k:
        raise SystemExit("--cam 要给第 5 位 hfov，或者改用 --focal-k")
    if a.focal_k:
        cam = Cam(cx, cy, lx, ly, focal=a.focal_k * H, eye=a.eye, pitch=a.pitch)
    else:
        cam = Cam(cx, cy, lx, ly, hfov=hf, eye=a.eye, pitch=a.pitch)

    # 竖屏口径：底图 16:9、成片 9:16 时，从底图里取一竖条，坐标映射跟着这条走
    if a.ratio != a.plate_ratio:
        cw, ch = RATIOS[a.ratio]
        x0 = a.crop_x
        if a.auto_x0:
            us = [cam.project(p["x"], p["y"], p.get("h", 1.75) * 0.5, raw=True)[0] / cam.PW
                  for p in people if cam.project(p["x"], p["y"], 1.0, raw=True)]
            wf = (cw / ch) / (cam.PW / cam.PH)
            if us:
                x0 = max(0.0, min(1.0 - wf, sum(us) / len(us) - 0.5 * wf))
                print(f"自动取条 x0={x0:.2f}（人物重心在底图 u={sum(us)/len(us):.2f}）")
        cam.set_canvas(cw, ch, x0)
        W, H = cw, ch
    fk = cam.f / cam.PH

    out = a.out or os.path.join(a.project, "_jobs", "几何", a.tag)
    os.makedirs(out, exist_ok=True)

    title = f'{a.scene}  {shift.get("code","")}  →  {a.tag}'
    draw_plan(scene, cam, people, os.path.join(out, "plan.png"), title)
    draw_wire(scene, cam, people, os.path.join(out, "wire.png"), labels=True)
    if a.overlay:
        draw_wire(scene, cam, people, os.path.join(out, "overlay.png"), overlay=a.overlay)
    if a.crop_out and a.overlay:
        im = Image.open(a.overlay).convert("RGB")
        im = _fit(im, cam.crop_x0 if a.ratio != a.plate_ratio else 0.5)
        im.save(a.crop_out)
        print(f"竖条 → {a.crop_out}")

    rows, occ = analyse(scene, cam, people)
    lines = [f"# {title}", "",
             f"机位 ({cx}, {cy}) 看向 ({lx}, {ly})，{a.ratio} 画幅（底图 {a.plate_ratio}"
             + (f"，取条 x0={cam.crop_x0:.2f}" if a.ratio != a.plate_ratio else "") + "），"
             f"水平视角 {math.degrees(cam.hfov):.1f}°、垂直 {math.degrees(cam.vfov):.1f}°，"
             f"焦距 k={fk:.2f}（f/画幅高），视轴方位 {cam.bearing(lx,ly):.1f}°",
             "",
             "| 人 | 世界坐标 | 距机位 m | 画面 u | 脚 v | 头顶 v | 占画面高 | 九宫格 |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f'| {r["name"]} | ({r["x"]}, {r["y"]}) | {r["dist"]} | {r["u"]:.2f} | '
                     f'{r["v_foot"]:.2f} | {r["v_head"]:.2f} | {r["hf"]:.0%} | '
                     f'{quadrant(r["u"], r["v_foot"])} |')
    for r in rows:
        for nm, g in r.get("gaps", []):
            flag = "（超过四分之一画面宽，读起来会像隔开一站）" if g > 0.25 else ""
            lines.append(f'- {r["name"]} 与 {nm} 之间的空档：{g:.0%} 画面宽{flag}')
    if occ:
        lines += ["", "遮挡关系（近 → 远）："]
        for n, f, gap in occ:
            lines.append(f"- {n} 挡 {f}（纵深差 {gap} m）")
    md = os.path.join(out, "layout.md")
    open(md, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\n→ {out}")


if __name__ == "__main__":
    main()
