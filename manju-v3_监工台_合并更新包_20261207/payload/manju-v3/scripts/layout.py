#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画布分区布局（manju-layout/v1，2026-11-26 用户定）。

横屏画布，分区从左上角向右排开，各区互不重叠：

    ┌────────┬──────┬──────────────┬────────────┬────────┬──────────────┐
    │ 角色区 │道具区│   场景区     │  视频节点区 │ 成片区 │  额外生成区  │
    └────────┴──────┴──────────────┴────────────┴────────┴──────────────┘

- 区的位置和宽度记在 _jobs/_layout.json，一旦定下不再移动（已建节点不会跑位）。
- 内容超出预留宽度：后面还没建过节点的区整体右移；已经建过的区不动，打警告。
- 重出、补做、镜像、轴测这类临时节点一律进「额外生成区」，不挤在素材列里。
- 尾段、成片回传进「成片区」。

用法：
  python -I layout.py --project "$P"            # 打印分区与占位
  python -I layout.py --project "$P" --check    # 校验不重叠、不越界（exit 1 表示有问题）
"""
import argparse
import io
import json
import glob
import math
import os
import sys

_s = sys.stdout
try:
    _s.reconfigure(encoding="utf-8")
except Exception:
    pass

SCHEMA = "manju-layout/v1"

# 与 build_jobs.py 的素材尺寸保持一致
W, H = 622, 350
GAP_IN, GAP_STATE, GAP_ROW = 48, 96, 176
CELL = 2 * W + GAP_IN          # 一个状态＝设计稿列 + 终稿列
STRIDE = CELL + GAP_STATE      # 相邻状态的间距
ROW_H = H + GAP_ROW
VIEW_STRIDE = W + GAP_IN        # 场景各视角一列的宽度
SCENE_VIEWS = 5                 # 拼版/斜俯 + 反面/左侧/右侧/细节

# 视频节点（与 build_video_nodes.py 一致）
V_COLS, V_DX, V_DY = 8, 720, 640
EP_GAP = 240

GUTTER = 600                    # 区与区之间的空档
# 顺序＝画布从左到右的顺序（2026-11-27 用户反馈「成片离素材太远」后调）：
# 角色→道具→视频节点→成片→额外生成→场景。场景区最宽（多视角），放最后，
# 这样成片落在素材右侧约 2 万像素内，而不是被场景区推到四五万之外。
ZONES = ("char", "prop", "video", "final", "extra", "scene")
BASE_W = {"char": 6800, "prop": 5200, "scene": 17000, "video": 8000,
          "final": 4600, "extra": 12000}
CN = {"char": "角色区", "prop": "道具区", "scene": "场景区",
      "video": "视频节点区", "final": "成片区", "extra": "额外生成区"}

PER_ROW = 6                    # 一个资产块内每行放几个状态（2026-11-27 用户要求：别再拉成几万像素的长条）
BAND_GAP = 560                 # 资产块之间的纵向空带，看得出一个角色到哪儿结束
REDO_ROW = H + GAP_ROW         # 每个块下方预留一行，放重出/补做，审核时就近对比

SLOT_W, SLOT_H = 760, 440       # 额外生成区/成片区的一个格子
SLOT_ROWS = 4                   # 每列 4 个，往下排满再开下一列


def _path(P):
    return os.path.join(P, "_jobs", "_layout.json")


def load(P):
    f = _path(P)
    if os.path.isfile(f):
        try:
            with io.open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict) and d.get("schema") == SCHEMA:
                return d
        except Exception:
            pass
    return {"schema": SCHEMA, "zones": {}, "items": {}}


def save(P, d):
    f = _path(P)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    tmp = f + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, f)


def _start_x(P):
    """第一次建分区时，把所有新分区放到已有作业坐标的右侧，不压老节点。"""
    right = 0
    jd = os.path.join(P, "_jobs")
    if not os.path.isdir(jd):
        return 0
    for f in glob.glob(os.path.join(jd, "*.json")):
        if os.path.basename(f) == "_layout.json":
            continue
        try:
            with io.open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        for j in d.get("jobs") or []:
            if isinstance(j.get("x"), (int, float)):
                right = max(right, j["x"] + 1800)
    # 旧版视频节点固定放在 y=3800、8 列 720 宽，最右约 5800
    if any(os.path.isfile(os.path.join(jd, f)) for f in ("ep01_video.json", "ep1_video.json")):
        right = max(right, 7600)
    return int(right + (1200 if right else 0))


def ensure_zones(P, need=None):
    """按需扩宽分区。只右移「还没建过节点」的后继区；会挪动已有节点区的扩宽一律拒绝。"""
    d = load(P)
    need = need or {}
    if "_start" not in d:
        d["_start"] = _start_x(P)
    old = {z: dict(d["zones"].get(z) or {}) for z in ZONES}
    widths = {}
    for z in ZONES:
        widths[z] = max(BASE_W[z], int(need.get(z, 0)) + 200, old[z].get("w", 0))

    xs = {}
    for _ in range(len(ZONES) + 1):
        x = d["_start"]
        for z in ZONES:
            xs[z] = x
            x += widths[z] + GUTTER
        moved = [z for z in ZONES
                 if old[z].get("x") is not None and xs[z] != old[z]["x"] and _has_items(d, z)]
        if not moved:
            break
        first = min(ZONES.index(m) for m in moved)
        reverted = False
        for z in ZONES[:first]:
            prev = old[z].get("w", 0)
            if widths[z] > prev >= BASE_W[z]:
                widths[z] = prev
                reverted = True
                print(f"⚠ {CN[z]} 不扩宽（宽 {prev}）：再宽会挪动已建节点的{CN[moved[0]]}", file=sys.stderr)
        if not reverted:
            break

    for z in ZONES:
        d["zones"][z] = {"x": xs[z], "w": widths[z]}
    save(P, d)
    return d


def zone(P, name):
    d = ensure_zones(P)
    z = d["zones"][name]
    return z["x"], z["w"]


def _has_items(d, z):
    return any(v.get("zone") == z for v in d["items"].values())


def _need(assets):
    """各区按"块内每行 PER_ROW 个状态"算宽度，不再按某资产的状态总数拉长。"""
    need = {}
    for t, zname in (("char", "char"), ("prop", "prop"), ("scene", "scene"), ("other", "prop")):
        group = [a for a in assets if a["type"] == t]
        if not group:
            continue
        widest = max(min(len(a["states"]), PER_ROW) for a in group)
        w = widest * STRIDE
        if t == "char":
            # 2026-12-01：首状态右侧多三列 —— p3a 面部 / p3a 三视图 / 资产合图。
            # p3a 走批量作业后这三张要有固定位置，否则只能手工摆；非首状态不占这三列。
            w += 3 * STRIDE
        if t == "scene":
            w += widest * SCENE_VIEWS * VIEW_STRIDE + 6 * VIEW_STRIDE
        need[zname] = max(need.get(zname, 0), w + 200)
    return need


def reflow(P, assets):
    """按当前 ZONES 顺序重排分区（2026-11-27）。

    规则：
    - 区内已有建好的节点 → 位置和宽度都不动（坐标改不了，动了就错位）；
    - 区内没有节点 → 按顺序紧贴上一个区往右排，能收回过宽的空区；
    - 场景区放最后（多视角最宽），这样视频节点区和成片区落在素材右侧最近的位置。
    """
    need = _need(assets)
    d = load(P)
    if "_start" not in d:
        d["_start"] = _start_x(P)
    coords = []
    for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
        if os.path.basename(f) == "_layout.json":
            continue
        try:
            with io.open(f, encoding="utf-8") as fh:
                jd = json.load(fh)
        except Exception:
            continue
        for j in (jd.get("jobs") or []):
            if not j.get("node_id"):
                continue
            if isinstance(j.get("x"), (int, float)) and isinstance(j.get("y"), (int, float)):
                coords.append((j["x"], j["y"]))

    old = {z: dict(d["zones"].get(z) or {}) for z in ZONES}
    new_z, cursor, kept = {}, d["_start"], []
    for z in ZONES:
        ox, ow = old[z].get("x"), old[z].get("w") or 0
        has = ox is not None and any(ox <= cx < ox + ow for cx, _ in coords)
        if has:
            new_z[z] = {"x": ox, "w": ow}
            cursor = max(cursor, ox + ow + GUTTER)
            kept.append(z)
            continue
        w = max(BASE_W.get(z, 0), need.get(z, 0) + 200)
        new_z[z] = {"x": cursor, "w": w}
        cursor += w + GUTTER
    d["zones"] = new_z
    d["blocks"] = {}
    save(P, d)
    if kept:
        print("保持原位（区内已有节点）：" + "、".join(CN[z] for z in kept))
    return d


def _block_rows(n):
    return max(1, int(math.ceil(n / float(PER_ROW))))


def _has_built(P):
    """画布里是否已经有建好的素材节点（坐标创建时定死，改不了）。"""
    jd = os.path.join(P, "_jobs")
    for f in glob.glob(os.path.join(jd, "*.json")):
        if os.path.basename(f) == "_layout.json":
            continue
        try:
            with io.open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        for j in (d.get("jobs") or []):
            if isinstance(j, dict) and j.get("node_id") and j.get("type") in ("char", "prop", "scene"):
                return True
    return False


def layout_mode(P):
    """blocks＝块状紧凑排布（新项目默认）；rows＝一资产一行（已有节点的项目沿用，避免新旧错位）。"""
    d = load(P)
    m = d.get("mode")
    if m in ("blocks", "rows"):
        return m
    m = "rows" if _has_built(P) else "blocks"
    d["mode"] = m
    save(P, d)
    return m


def asset_pos(P, assets):
    """{(sid, slot): (x, y, group)}；slot 0=设计稿，1=终稿，'view:xx'=场景各视角。

    每个资产一块（2026-11-27 改）：块内状态每行最多 PER_ROW 个，超出换行；块与块之间留 BAND_GAP；
    每块底部预留一行，放这个资产的重出/补做，不再丢到几万像素外的额外生成区。
    块的坐标记进 _layout.json 的 blocks，供 redo_pos / map 用。
    """
    if layout_mode(P) == "rows":
        return _asset_pos_rows(P, assets)

    need = _need(assets)
    d = ensure_zones(P, need)

    pos, blocks = {}, {}
    for t in ("char", "scene", "prop", "other"):
        group = [a for a in assets if a["type"] == t]
        if not group:
            continue
        zx = d["zones"]["scene" if t == "scene" else ("char" if t == "char" else "prop")]["x"]
        cur_y = 0
        for a in group:
            gname = f"{a['id']} {a['name']}" if t == "char" else {"scene": "场景区", "prop": "道具区",
                                                                  "other": "道具区"}[t]
            n = len(a["states"])
            rows = _block_rows(n)
            top = cur_y
            for col, st in enumerate(a["states"]):
                r, c = divmod(col, PER_ROW)
                x = zx + c * STRIDE
                yy = top + r * ROW_H
                pos[(st["sid"], 0)] = (x, yy, gname)
                pos[(st["sid"], 1)] = (x + W + GAP_IN, yy, gname)
            if t == "char":
                # 首状态右侧三列：p3a 面部 / p3a 三视图 / 资产合图（2026-12-01）。
                # 视频节点只挂最后那张；另两张是它的中间产物，留在画布上便于审图与补拼。
                x0 = zx + min(n, PER_ROW) * STRIDE
                first = a["states"][0]
                for i, v in enumerate(("face", "body", "merge")):
                    pos[(first["sid"], "view:" + v)] = (x0 + i * VIEW_STRIDE, top, gname)
            if t == "scene":
                x0 = zx + min(n, PER_ROW) * STRIDE
                for col, st in enumerate(a["states"]):
                    r, c = divmod(col, PER_ROW)
                    for i, v in enumerate(("sheet", "back", "left", "right", "detail")):
                        pos[(st["sid"], "view:" + v)] = (
                            x0 + (r * SCENE_VIEWS + i) * VIEW_STRIDE,
                            top + r * ROW_H, gname)
                    # 斜俯（2026-11-28）借用拼版的槽位：p3e 已停用、两者不会同时存在，
                    # 这样不用给场景区再加一列（用户对画布宽度敏感）
                    pos[(st["sid"], "view:oblique")] = pos[(st["sid"], "view:sheet")]
            blocks[a["id"]] = {"x": zx, "y": top, "rows": rows,
                               "redo_y": top + rows * ROW_H, "zone":
                               "scene" if t == "scene" else ("char" if t == "char" else "prop")}
            cur_y = top + rows * ROW_H + REDO_ROW + BAND_GAP
    d = load(P)
    d["blocks"] = blocks
    save(P, d)
    return pos


def blocks_of(P):
    return (load(P).get("blocks") or {})


def redo_pos(P, sid, k=0):
    """重出/补做节点：放在所属资产块底部预留的那一行里，和原图同一屏。"""
    bl = blocks_of(P)
    aid = sid.rsplit("-", 1)[0]
    b = bl.get(aid)
    if not b:
        return extra_slot(P, sid)
    x = b["x"] + (k % PER_ROW) * STRIDE
    y = b["redo_y"] + (k // PER_ROW) * ROW_H
    return x, y


def _rows(n):
    return max(1, int(math.ceil(n / float(V_COLS))))


def video_slot(P, ep, i, nblocks):
    """视频节点坐标：每集一块，块内 8 列、按组数算行；集与集往下排，不预留空行。"""
    zx, _ = zone(P, "video")
    off = 0
    for e in range(1, ep):
        f = os.path.join(P, "_jobs", "ep%02d_video.json" % e)
        n = 0
        if os.path.isfile(f):
            try:
                with io.open(f, encoding="utf-8") as fh:
                    n = len(json.load(fh).get("jobs") or [])
            except Exception:
                n = 0
        off += _rows(n or 24) * V_DY + EP_GAP
    return zx + (i % V_COLS) * V_DX, off + (i // V_COLS) * V_DY


def _slot(P, key, zname):
    d = load(P)
    it = d["items"].get(key)
    if it:
        return it["x"], it["y"]
    zx, _ = zone(P, zname)
    n = sum(1 for k, v in d["items"].items() if v.get("zone") == zname)
    x = zx + (n // SLOT_ROWS) * SLOT_W
    y = (n % SLOT_ROWS) * SLOT_H
    d = load(P)
    d["items"][key] = {"x": x, "y": y, "zone": zname}
    save(P, d)
    return x, y


def extra_slot(P, key):
    """重出/补做/镜像/轴测等临时节点的固定位置。"""
    return _slot(P, "extra:" + key, "extra")


def final_slot(P, key):
    """尾段与成片回传的固定位置。"""
    return _slot(P, "final:" + key, "final")


def report(P):
    d = ensure_zones(P)
    print("画布分区（x, 宽）：")
    for z in ZONES:
        v = d["zones"][z]
        print(f"  {CN[z]:<8} x={v['x']:>7}  宽={v['w']:>6}  右边界={v['x'] + v['w']:>7}")
    if d["items"]:
        print("临时占位：")
        for k, v in sorted(d["items"].items()):
            print(f"  {k:<46} ({v['x']},{v['y']})  {CN.get(v['zone'], v['zone'])}")


def check(P):
    d = ensure_zones(P)
    ok = True
    prev = None
    for z in ZONES:
        v = d["zones"][z]
        if prev is not None and v["x"] < prev:
            print(f"✗ {CN[z]} 与前一区重叠（x={v['x']} < {prev}）")
            ok = False
        prev = v["x"] + v["w"]
    for k, v in d["items"].items():
        z = d["zones"].get(v.get("zone"))
        if not z:
            print(f"✗ {k} 记在未知分区 {v.get('zone')}")
            ok = False
            continue
        if not (z["x"] <= v["x"] < z["x"] + z["w"]):
            print(f"✗ {k} 的 x={v['x']} 超出{CN[v['zone']]} [{z['x']}, {z['x'] + z['w']}]")
            ok = False
    print("分区校验通过：各区不重叠，临时占位都在自己区内" if ok else "分区校验有问题")
    return 0 if ok else 1


def _asset_pos_rows(P, assets):
    """旧排布（一资产一行、状态往右）：已建节点的项目沿用，保证新状态接着老图排，不乱跳。"""
    need = {}
    for t, zname in (("char", "char"), ("prop", "prop"), ("scene", "scene"), ("other", "prop")):
        group = [a for a in assets if a["type"] == t]
        if not group:
            continue
        w = 0
        for a in group:
            n = len(a["states"])
            if t == "scene":
                w = max(w, n * STRIDE + n * SCENE_VIEWS * VIEW_STRIDE + 6 * VIEW_STRIDE)
            elif t == "char":
                # 2026-12-01：首状态右侧三列（p3a 面部 / p3a 三视图 / 资产合图）
                w = max(w, n * STRIDE + W + GAP_IN + 3 * VIEW_STRIDE)
            else:
                w = max(w, n * STRIDE)
        need[zname] = max(need.get(zname, 0), w + 200)
    d = ensure_zones(P, need)
    pos = {}
    for t in ("char", "scene", "prop", "other"):
        group = [a for a in assets if a["type"] == t]
        if not group:
            continue
        zx = d["zones"]["scene" if t == "scene" else ("char" if t == "char" else "prop")]["x"]
        for row, a in enumerate(group):
            gname = f"{a['id']} {a['name']}" if t == "char" else {"scene": "场景区", "prop": "道具区",
                                                                  "other": "道具区"}[t]
            yy = row * ROW_H
            for col, st in enumerate(a["states"]):
                x = zx + col * STRIDE
                pos[(st["sid"], 0)] = (x, yy, gname)
                pos[(st["sid"], 1)] = (x + W + GAP_IN, yy, gname)
                if t == "scene":
                    pos[(st["sid"], "view:axon")] = (x + 2 * (W + GAP_IN), yy, gname)
            if t == "char" and a["states"]:
                # 首状态右侧三列：p3a 面部 / p3a 三视图 / 资产合图（2026-12-01）
                x0 = zx + len(a["states"]) * STRIDE
                first = a["states"][0]
                for i, v in enumerate(("face", "body", "merge")):
                    pos[(first["sid"], "view:" + v)] = (x0 + i * VIEW_STRIDE, yy, gname)
            if t == "scene":
                x0 = zx + len(a["states"]) * STRIDE
                for n, st in enumerate(a["states"]):
                    for i, v in enumerate(("sheet", "back", "left", "right", "detail")):
                        pos[(st["sid"], "view:" + v)] = (x0 + (n * SCENE_VIEWS + i) * VIEW_STRIDE, yy, gname)
                    # 斜俯借用拼版槽位，理由同上
                    pos[(st["sid"], "view:oblique")] = pos[(st["sid"], "view:sheet")]
    d["blocks"] = {}
    save(P, d)
    return pos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--reflow", action="store_true",
                    help="按块状排布重算各区坐标；已建节点越界的区保持原宽")
    ap.add_argument("--map", action="store_true", help="打印每个资产块的坐标，方便按坐标找图")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    if a.reflow:
        import json as _json
        with io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8") as fh:
            assets = _json.load(fh)["assets"]
        reflow(P, assets)
        asset_pos(P, assets)      # 重算块坐标
        print("已按块状排布重排分区（已建节点越界的区保持原宽）")
    report(P)
    if a.map:
        blocks = blocks_of(P)
        print("\n资产块（x, y, 行数, 重出行 y）：")
        for aid in sorted(blocks):
            b = blocks[aid]
            print(f"  {aid:<6} x={b['x']:>6} y={b['y']:>6} 行={b['rows']} 重出 y={b['redo_y']:>6}")
    if a.check:
        return check(P)
    return 0


if __name__ == "__main__":
    sys.exit(main())



