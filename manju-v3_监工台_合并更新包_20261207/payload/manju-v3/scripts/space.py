#!/usr/bin/env python3
"""场景空间档案：同一场景的所有戏份共用一份档案，平面图和站位图都由它渲染。

档案位置：$P/01_总表/空间档案/<场景ID>.json（一个场景一份，覆盖它的全部状态）
格式与派工要求见 references/06_场景空间档案.md。

本脚本做这几件事，都不花积分：
  list    列出每个场景的全部集-幕、有没有档案；--text 打印该场景全部戏份的剧本原文
  check   档案门禁（出处、几何、状态、光位、视角、按段站位）
  coverage  分境后的场景覆盖门禁：scene_coverage.json 与 EPxx.groups.json 的组参考对账（旧稿读段头【参考】），
          每个机位验证站在房间内、2.5 米内不被挡、点名构件在画框里
  render  渲染无字平面图（每个状态一张）和按段站位图；带文字的图例另存，只给人看
  upload  把无字平面图上传到画布「上传素材区」，记下节点 key（--dry 只打印命令）

两条边界：
  - 本脚本不写提示词措辞。02 场景提示词由子任务读档案写；p3d 多角度/细节的措辞只在
    references/07_场景多角度提示词.md，view_facts() 只算几何事实（机位、转向、入画与身后构件）
    交给 build_jobs.py 填槽。导演稿与视频节点文字，本脚本一律不碰。
  - 场景平面图＝黑白线稿（2026-11-25 用户定）：一个字都不画，不填色、不画光位。
    按段站位图给人看，人物仍用彩色圆点区分；颜色与人物的对应关系只在图例里，图例不上传。

光（v2，2026-11-12 用户定）：每个状态的 light 是光影一致性的唯一来源。
  light.line（光感一行）原样进 02 场景提示词「光感：」、分镜段头【光感】、07 各节；
  light.sources（光位）不画进平面图，只按机位算出画左/画右/身后，以文字进 07 的 {light}。

用法：
  python -I space.py list   --project "$P" [--scene S002 --text]
  python -I space.py check  --project "$P" [--scene S002]
  python -I space.py coverage --project "$P"
  python -I space.py render --project "$P" --scene S002|all
  python -I space.py render --project "$P" --ep 1 [--only G03]
  python -I space.py upload --project "$P" [--scene S002] [--ep 1] [--dry]
退出码：0 通过；1 有不合格或有疑似不一致；2 文件缺失
"""
import argparse, fnmatch, glob, hashlib, io, json, math, os, re, subprocess, sys, time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SCHEMA = "manju-space/v2"
SUB = os.path.join("01_总表", "空间档案")
GROUP = "上传素材区"
UP_X0, UP_Y0, UP_DX = 0, -1400, 760          # 上传素材区落在资产区上方

# 固定结构的种类 → 需要的几何字段
GEOM = {"door": "wall", "window": "wall", "screen": "line", "drape": "line",
        "column": "at", "light": "at", "platform": "rect", "table": "rect",
        "pool": "rect", "block": "rect", "zone": "rect"}
SOLID = ("table", "column", "pool", "block")
# 平面图＝黑白线稿（2026-11-25 用户定，画法同 scene-floorplan/references/03_制图规范.md）：
# 只有黑、深灰、中灰三种线色，不填色、不画光位；光位只走文字（{light}）。
INK, INK2, GREY = "#141414", "#2B2B2B", "#9A9A9A"
WALL = INK
WALL_T = 0.24                                   # 双线墙厚（米）
LW_PX = {"struct": 4.0, "main": 2.6, "fine": 1.5, "hair": 1.0}   # 线宽（成图像素，乘 SS）
PROP, CROWD = "#7A0C0C", "#9A9A9A"
PALETTE = {"红": "#E02020", "蓝": "#1F5AE8", "黄": "#F2C011", "绿": "#22A04B",
           "紫": "#8A3FD1", "青": "#12A5B5", "粉": "#F06CA8"}
KIND_LABEL = [("door", "墙线缺口加门扇和开启弧"), ("window", "墙线缺口里三条平行细线"),
              ("platform", "粗线框（外侧一排细横线是台阶，一条线一级）"), ("screen", "单根粗实线"),
              ("table", "双线框"), ("column", "小方框加叉"), ("light", "小圆圈"),
              ("drape", "黑虚线"), ("pool", "外框加内圈虚线"), ("block", "方框加一条斜线"),
              ("zone", "灰色细虚线框")]
DIRS = {"北": 0, "东": 90, "南": 180, "西": 270}
# 光位（v2）
ROLE = {"key": "主光", "fill": "辅光", "rim": "轮廓光"}
TEMP = {"warm": "暖", "cold": "冷", "neutral": "中性"}
LIGHT_FROM = ("light", "door", "window", "zone")
LINE_MIN, LINE_MAX = 8, 40
CN_NUM = {c: i for i, c in enumerate("零一二三四五六七八九十")}
CN_NUM["两"] = 2
SS, MARGIN = 2, 1.6
FONTS = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
         "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]


# ---------- 基础 ----------

def jload(f):
    return json.load(io.open(f, encoding="utf-8"))


def jsave(f, d):
    os.makedirs(os.path.dirname(f), exist_ok=True)
    io.open(f, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=1))


def scenes(P):
    f = os.path.join(P, "01_总表", "assets.json")
    if not os.path.isfile(f):
        sys.exit(f"缺 {f}：先做完流程①-3（合并、统一编号）")
    return [a for a in jload(f)["assets"] if a["type"] == "scene"]


def arch_path(P, sid):
    return os.path.join(P, SUB, f"{sid}.json")


def archives(P, only=None):
    out = []
    for a in scenes(P):
        if only and only not in ("all", a["id"]):
            continue
        f = arch_path(P, a["id"])
        if os.path.isfile(f):
            out.append((a, jload(f)))
    return out


def angle(v):
    """朝向 → 罗盘角（北 0、东 90、南 180、西 270）。接受数字、「南」「东北」「南偏西」。"""
    if isinstance(v, (int, float)):
        return float(v) % 360
    s = str(v).strip().replace("面朝", "").replace("朝", "")
    m = re.fullmatch(r"([东南西北])偏([东南西北])", s)
    if m:
        a, b = DIRS[m.group(1)], DIRS[m.group(2)]
        d = ((b - a + 540) % 360) - 180
        if abs(d) == 90:
            return (a + (22.5 if d > 0 else -22.5)) % 360
    if len(s) == 2 and all(c in DIRS for c in s):
        a, b = DIRS[s[0]], DIRS[s[1]]
        d = ((b - a + 540) % 360) - 180
        if abs(d) == 90:
            return (a + d / 2) % 360
    if s in DIRS:
        return float(DIRS[s])
    raise ValueError(f"朝向写法认不出：{v}（用 北/东北/南偏西 或 0–360 的罗盘角）")


def adiff(a, b):
    return abs(((a - b + 540) % 360) - 180)


def heading(cam):
    (x, y), (lx, ly) = cam["at"], cam["look"]
    return math.degrees(math.atan2(lx - x, ly - y)) % 360


def apply_state(d, sid):
    """固定结构 + 该状态的 diff → 该状态下的结构清单。"""
    items = [dict(i) for i in d.get("fixed", [])]
    for op in (d.get("states", {}).get(sid, {}) or {}).get("diff", []) or []:
        k = op.get("op")
        if k == "remove":
            items = [i for i in items if i.get("id") != op.get("id")]
        elif k == "add":
            items.append(dict(op["item"]))
        elif k == "replace":
            for i in items:
                if i.get("id") == op.get("id"):
                    i.update(op.get("set") or {})
    return items


def walls_of(d):
    """哪几面有墙。室内四面都有，不用写；长街、宫道这类只写有墙的面，如 ["E", "W"]。"""
    w = d.get("walls")
    return list(w) if isinstance(w, list) else ["N", "S", "E", "W"]


def plan_node(P, sid):
    """该状态的无字平面图在画布上的节点 key；还没上传返回 None。"""
    f = os.path.join(P, "_jobs", "space_nodes.json")
    if not os.path.isfile(f):
        return None
    return (jload(f).get(f"{sid}_平面图") or {}).get("node")


def state_light(d, sid):
    """该状态的光：自己写了 light 就用自己的；same_light 取它前面最近一个写了 light 的状态。"""
    prev = None
    for k, v in (d.get("states") or {}).items():
        v = v or {}
        if v.get("light"):
            prev = v["light"]
        if k == sid:
            return v.get("light") or (prev if v.get("same_light") else None)
    return None


def light_line(d, sid):
    return ((state_light(d, sid) or {}).get("line") or "").strip()


def _match(items, f):
    out = []
    for pat in (f if isinstance(f, list) else [f]):
        out += [it for it in items if fnmatch.fnmatchcase(str(it.get("id", "")), str(pat))]
    return list({id(i): i for i in out}.values())


def light_sources(d, sid, items):
    """[(source, [命中的构件])]，按 主光、轮廓光、辅光 排。"""
    L = state_light(d, sid) or {}
    order = {"key": 0, "rim": 1, "fill": 2}
    srcs = sorted(L.get("sources") or [], key=lambda s: order.get(s.get("role"), 9))
    return [(s, [i for i in _match(items, s.get("from")) if i.get("kind") in LIGHT_FROM]) for s in srcs]


def _src_name(its):
    names = list(dict.fromkeys(i["name"] for i in its))
    tail = "外" if all(i.get("kind") in ("door", "window") for i in its) else ""
    return "、".join(names) + tail


def _src_props(s):
    p = [TEMP.get(s.get("temp"), "")]
    if s.get("hard") is True:
        p.append("硬")
    elif s.get("hard") is False:
        p.append("软")
    if s.get("note"):
        p.append(s["note"])
    return "，".join(x for x in p if x)


def structure_sha(d, sid):
    s = json.dumps([d.get("size"), walls_of(d), apply_state(d, sid), state_light(d, sid)],
                   ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


VIEW_ORDER = ("front", "back", "left", "right", "detail")
VIEW_CN = {"front": "正面", "back": "反面", "left": "左侧", "right": "右侧", "detail": "细节",
           "sheet": "拼版", "axon": "轴测", "oblique": "斜俯",
           # 2026-12-01：角色两段式的三列（p3a 面部 / p3a 三视图 / 资产合图），
           # 视频节点只该挂「资产合图」，另两张是它的中间产物。
           "face": "面部", "body": "三视图", "merge": "资产合图",
           "state_face": "状态面部", "state_merge": "状态合图"}
TIER_VIEWS = {"frequent": VIEW_ORDER, "one_off": ("front", "back", "detail")}
TIER_CN = {"frequent": "常用场景（5 张）", "one_off": "次抛场景（3 张）"}


def tier_of(P, scene, d=None):
    """常用 frequent：出现在 ≥2 集；次抛 one_off：只在 1 集。档案 tier > _config.scene_tier > 自动判定。"""
    if d and d.get("tier") in TIER_VIEWS:
        return d["tier"], "档案指定"
    cf = os.path.join(P, "_config.json")
    if os.path.isfile(cf):
        t = (jload(cf).get("scene_tier") or {}).get(scene["id"])
        if t in TIER_VIEWS:
            return t, "配置指定"
    eps = {b.split("-")[0] for s in scene["states"] for b in s["beats"]}
    return ("frequent" if len(eps) >= 2 else "one_off"), f"自动：出现在 {len(eps)} 集"


def views_of(d):
    """五个视角；left/right 没写时按房间自动取：中线上从西（东）墙往里走，取第一个不被幔、屏、案挡住的点。"""
    v = dict(d.get("views") or {})
    W, D = d["size"]["w"], d["size"]["d"]
    items = d.get("fixed") or []
    for k, x0, step, lx in (("left", 0.8, 0.2, W - 0.8), ("right", W - 0.8, -0.2, 0.8)):
        if k in v:
            continue
        x, pick = x0, x0
        while abs(x - x0) < W / 2 - 1:
            if not blocked(d, items, {"at": [x, D / 2], "look": [lx, D / 2]}):
                pick = x
                break
            x += step
        v[k] = {"at": [round(pick, 1), D / 2], "look": [lx, D / 2], "auto": True}
    return v


def light_on_floor(it):
    m = it.get("mount")
    return m == "floor" if m else "落地" in str(it.get("name") or "")


def blocked(d, items, cam, near=2.5):
    """机位前方 near 米内挡镜头的构件名：机位在实体里、视线穿过幔或屏、贴着柱或灯。"""
    (x, y), a = cam["at"], math.radians(heading(cam))
    ray = [(x + math.sin(a) * t, y + math.cos(a) * t) for t in [i * 0.1 for i in range(int(near * 10) + 1)]]
    out = []
    for it in items:
        k = it.get("kind")
        if k in SOLID and k != "column" and "rect" in it:
            rx, ry, rw, rh = it["rect"]
            if any(rx <= px <= rx + rw and ry <= py <= ry + rh for px, py in ray):
                out.append(it["name"])
        elif k in ("drape", "screen") and "line" in it:
            (x1, y1), (x2, y2) = it["line"]
            ex, ey = ray[-1]
            den = (ex - x) * (y2 - y1) - (ey - y) * (x2 - x1)
            if den:
                t = ((x1 - x) * (y2 - y1) - (y1 - y) * (x2 - x1)) / den
                u = ((x1 - x) * (ey - y) - (y1 - y) * (ex - x)) / den
                if 0 <= t <= 1 and 0 <= u <= 1:
                    out.append(it["name"])
        elif k in ("column", "light") and "at" in it:
            # 吸顶灯/壁灯在视线以上，不挡镜头；只有落地灯算（mount: "floor"，或名字带「落地」）
            if k == "light" and not light_on_floor(it):
                continue
            if any(math.hypot(px - it["at"][0], py - it["at"][1]) < 0.5 for px, py in ray):
                out.append(it["name"])
    return list(dict.fromkeys(out))


def plan_nodes(P):
    """状态号 → 已上传的无字平面图节点 key（_jobs/space_nodes.json）。"""
    f = os.path.join(P, "_jobs", "space_nodes.json")
    out = {}
    if os.path.isfile(f):
        for base, n in jload(f).items():
            if base.endswith("_平面图"):
                out[base[:-4]] = n["node"]
    return out


# ---------- 机位 → 画面里有什么（给 07_场景多角度提示词.md 的槽位填几何事实，不产生措辞） ----------

QUANT = {"column": "根", "table": "张", "light": "座", "drape": "道", "screen": "座", "platform": "座",
         "door": "道", "window": "扇", "pool": "处", "block": "处", "zone": "处"}
COMPASS8 = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
HALF_FOV, SIDE_DEG = 50, 12
BANDS_MAX = 4


def _cn(n):
    return "零一两三四五六七八九十"[n] if n <= 10 else str(n)


def _pts(it, d):
    W, D = d["size"]["w"], d["size"]["d"]
    k = it.get("kind")
    if k in ("door", "window"):
        t = it["at"]
        return [{"S": (t, 0), "N": (t, D), "W": (0, t), "E": (W, t)}[it["wall"]]]
    if "at" in it:
        return [tuple(it["at"])]
    if "rect" in it:
        x, y, w, h = it["rect"]
        return [(x + w / 2, y + h / 2)]
    if "line" in it:
        return [tuple(p) for p in it["line"]]
    return []


def _local(cam, p):
    """点在机位坐标系里：(前向距离, 水平角，负为画左)。"""
    h = math.radians(heading(cam))
    vx, vy = p[0] - cam["at"][0], p[1] - cam["at"][1]
    f = vx * math.sin(h) + vy * math.cos(h)
    l = vx * math.cos(h) - vy * math.sin(h)
    return f, math.degrees(math.atan2(l, f))


def _side(ang):
    return "画左" if ang < -SIDE_DEG else ("画右" if ang > SIDE_DEG else "居中")


def compass(deg):
    return COMPASS8[int(((deg % 360) + 22.5) // 45) % 8]


def _at_room(d, pts):
    """一组点在房间里的方位词：西侧的 / 东侧的 / 南端的 / 北端的 / 中部的。"""
    W, D = d["size"]["w"], d["size"]["d"]
    x = sum(p[0] for p in pts) / len(pts)
    y = sum(p[1] for p in pts) / len(pts)
    if x < W / 3:
        return "西侧的"
    if x > W * 2 / 3:
        return "东侧的"
    return "南端的" if y < D / 3 else ("北端的" if y > D * 2 / 3 else "中部的")


def where(d, items, cam, near=True):
    """机位在平面图上的位置，如「南端中轴上，靠近正门（双扇，南）」。near=False 不写「靠近某构件」
    （多角度用：点名机位旁的构件会把它画进画面，而它多半在身后）。"""
    W, D = d["size"]["w"], d["size"]["d"]
    x, y = cam["at"]
    ns = "南端" if y < D / 4 else ("北端" if y > D * 3 / 4 else ("中段" if D / 3 <= y <= D * 2 / 3 else
                                                                 ("南段" if y < D / 2 else "北段")))
    ew = "西侧" if x < W / 3 else ("东侧" if x > W * 2 / 3 else "中轴上")
    tail = ""
    for it in items:
        if it.get("kind") != "platform":
            continue
        rx, ry, rw, rh = it["rect"]
        n, side, t = int(it.get("steps") or 0), it.get("steps_side", "S"), 0.32
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            tail = f"，站在{it['name']}上"
        elif n:
            sx, sy, sw, sh = {"S": (rx, ry - n * t, rw, n * t), "N": (rx, ry + rh, rw, n * t),
                              "W": (rx - n * t, ry, n * t, rh), "E": (rx + rw, ry, n * t, rh)}[side]
            if sx <= x <= sx + sw and sy <= y <= sy + sh:
                tail = f"，站在{it['name']}的台阶上"
    if not tail and near:
        near = min(((math.hypot(p[0] - x, p[1] - y), it["name"]) for it in items for p in _pts(it, d)),
                   default=None)
        if near and near[0] <= 2.0:
            tail = f"，靠近{near[1]}"
    return f"{ns}{ew}{tail}，视线朝{compass(heading(cam))}"


def view_facts(d, sid, view, vertical=False):
    """档案 + 状态 + 视角 → 提示词槽位需要的几何事实。只算方位、数量、前后，不读不写任何提示词。"""
    items = apply_state(d, sid)
    vs = views_of(d)
    if view == "sheet":
        return sheet_facts(d, sid, items, vs, vertical)
    if view == "axon":
        return axon_facts(d, sid, items, vs)
    out = {"legend": legend_text(items),
           "light_line": light_line(d, sid)}
    if view == "detail":
        ids = (vs.get("detail") or {}).get("focus") or []
        by = {i["id"]: i["name"] for i in items}
        names = [by[i] for i in ids if i in by]
        out.update(focus="、".join(names), n=_cn(len(names)))
        return out
    if view == "oblique":
        # 斜俯：高位俯看能看到大半个房间，按墙全列，不用平视的画框裁。
        # 用平视 FOV 去裁会把俯视真正看得到的东西判成「不入画」，而提示词又写着
        # 「没写到的墙面是素墙」，模型就会把那些构件删掉——2026-11-28 实测踩到。
        W, D = d["size"]["w"], d["size"]["d"]
        cam, front = vs.get("oblique") or {}, vs.get("front") or vs.get("oblique") or {}
        return {"legend": legend_text(items),
                "light_line": light_line(d, sid),
                "w": f"{W:g}", "d": f"{D:g}",
                "cam": where(d, items, cam, near=False),
                "front_cam": where(d, items, front, near=False),
                "oblique_items": axon_items_text(d, items),
                "light": light_plain(d, sid, items, cam),
                "anchor": "、".join(anchors(d, items, cam, front))}
    cam, front = vs[view], vs["front"]
    W, D = d["size"]["w"], d["size"]["d"]
    depth = max(_local(cam, c)[0] for c in ((0, 0), (W, 0), (0, D), (W, D))) or 1
    band = lambda f: 0 if f < depth / 3 else (1 if f < depth * 2 / 3 else 2)
    BAND = ("近景", "中景", "远景")
    rows, behind = {0: [], 1: [], 2: []}, []

    def put(f, txt, prio=1):
        # prio=0 让横贯整个画面的构件在截断时优先保留
        rows[band(f)].append((prio, f, txt))

    # 同名构件按档案几何聚成「列」：同一 x（南北向一列）或同一 y（东西向一排），剩下的单件
    single, runs = [], []
    by = {}
    for it in items:
        if it.get("kind") in ("door", "window") or len(_pts(it, d)) != 1:
            single.append(it)
        else:
            by.setdefault(it["name"], []).append(it)
    for name, its in by.items():
        left = list(its)
        for axis in (0, 1):
            buckets = {}
            for it in left:
                buckets.setdefault(round(_pts(it, d)[0][axis] * 2) / 2, []).append(it)
            for grp in buckets.values():
                if len(grp) >= 2:
                    runs.append(grp)
                    left = [i for i in left if i not in grp]
        single += left
    for it in single:
        locs = [_local(cam, p) for p in _pts(it, d)]
        if all(f <= 0.5 for f, _ in locs):
            behind.append(_at_room(d, _pts(it, d)) + it["name"])
            continue
        locs = [(f, a) for f, a in locs if f > 0.5]
        sides = {_side(a) for _, a in locs}
        if len(locs) > 1 and "画左" in sides and "画右" in sides:
            put(min(f for f, _ in locs), f"横贯画面的{it['name']}", prio=0)
            continue
        f0, a0 = min(locs)
        if abs(a0) <= HALF_FOV:
            put(f0, f"{_side(a0)}{it['name']}")
    for grp in runs:
        it0 = grp[0]
        locs = [_local(cam, _pts(i, d)[0]) for i in grp]
        if all(f <= 0.5 for f, _ in locs):
            behind.append(_at_room(d, [_pts(i, d)[0] for i in grp]) + it0["name"])
            continue
        seen = sorted((f, a) for f, a in locs if f > 0.5 and abs(a) <= HALF_FOV + 10)
        if not seen:
            continue
        n, q = len(seen), QUANT.get(it0.get("kind"), "处")
        fs, angs = [f for f, _ in seen], [a for _, a in seen]
        num = f"{_cn(n)}{q}" if n > 1 else ""
        if n > 1 and (max(fs) - min(fs)) >= (max(angs) - min(angs)) / 90 * depth:
            # 顺着视线的一列
            txt = f"{_side(sum(angs) / n)}一列{it0['name']}{num}"
            if band(fs[-1]) != band(fs[0]):
                txt += f"，由{BAND[band(fs[0])]}排到{BAND[band(fs[-1])]}"
        elif n > 1:
            a0, a1 = _side(min(angs)), _side(max(angs))
            txt = f"{it0['name']}{num}横排一列" + (f"，从{a0}排到{a1}" if a0 != a1 else f"，在{a0}")
        else:
            txt = f"{_side(angs[0])}{it0['name']}"
        near = [_pts(i, d)[0] for i, (f, _) in zip(grp, locs) if f <= 0.5]
        if near:
            behind.append(_at_room(d, near) + it0["name"])
        put(fs[0], txt)
    # 只写 BANDS_MAX 项（11-11 用户定：有正面图和平面图兜底，四项够用）。
    # 先按 prio 收横贯画面的构件，再各景别轮流取、景别内由近到远，保证近景、中景、远景都有代表。
    queues = {k: sorted(v) for k, v in rows.items() if v}
    keep = {k: [] for k in queues}
    while sum(map(len, keep.values())) < BANDS_MAX and any(queues.values()):
        for k in sorted(queues):
            if queues[k] and sum(map(len, keep.values())) < BANDS_MAX:
                keep[k].append(queues[k].pop(0))
    if view != "front":
        # v2.2：多角度只写画框里的东西，按墙说方位；身后的不列，机位不写「靠近某构件」
        out["walls"] = walls_text(d, items, cam)
        out["anchor"] = "、".join(anchors(d, items, cam, front))
        out["legend_plain"] = legend_plain(d, sid, items)
        out["light"] = light_plain(d, sid, items, cam)
        out["w"], out["d"] = f"{W:g}", f"{D:g}"
    out["bands"] = "。".join(f"{BAND[k]}——" + "；".join(t for *_, t in v) for k, v in sorted(keep.items()) if v)
    out["behind"] = "、".join(dict.fromkeys(behind))
    out["cam"] = where(d, items, cam, near=view == "front")
    out["front_cam"] = where(d, items, front, near=False)
    out.setdefault("light", light_facts(d, sid, items, cam))
    t = ((heading(cam) - heading(front) + 540) % 360) - 180
    out["turn"] = ("与参考图1的视线方向相反，转身约180°" if abs(t) >= 150 else
                   f"相对参考图1的视线向{'右' if t > 0 else '左'}转约{round(abs(t))}°")
    return out


# ---------- 拼版 / 轴测（v3，2026-11-24）：锁组内多机位的空间关系 ----------

def _pos3(ang):
    """角度 → 画面横向位置的三分描述（拼版算锚物在哪一格用）。"""
    if ang < -HALF_FOV * 0.6:
        return "画左三分之一"
    if ang < -SIDE_DEG:
        return "画面中间偏左"
    if ang <= SIDE_DEG:
        return "画面中间"
    if ang <= HALF_FOV * 0.6:
        return "画面中间偏右"
    return "画右三分之一"


def _one_line(t):
    return "；".join(x.strip() for x in str(t or "").splitlines() if x.strip())


def _brief_walls(t):
    """拼版三格共处一张图，每格只留关键构件：素墙行去掉，贴着镜头的构件也去掉
    （「离镜头约0.9米」这类写进去，模型会画成糊满画面的大前景）。
    walls_text 的一行可能是「地面上：A；B；C」，所以按「；」逐项过滤，不能整行丢。"""
    parts = []
    for line in str(t or "").splitlines():
        line = line.strip().rstrip("。")
        if not line or "素墙" in line:
            continue
        head, sep, body = line.partition("：")
        if not sep:
            parts.append(line)
            continue
        kept = []
        for seg in body.split("；"):
            m = re.search(r"离镜头约([\d.]+)米", seg)
            if m and float(m.group(1)) < 1.5:
                continue
            kept.append(seg)
        if kept:
            parts.append(head + "：" + "；".join(kept))
    return "；".join(parts) if parts else "四面素墙"


def axon_light(d, sid, items):
    """轴测用的光位：点名是哪件构件、什么冷暖软硬，不写画左画右（俯视没有画左）。"""
    out = []
    for s, its in light_sources(d, sid, items):
        if not its:
            continue
        role = {"key": "主光", "fill": "辅光", "rim": "轮廓光"}.get(s.get("role"), "光")
        props = _src_props(s)
        out.append(f"{role}——{_src_name(its)}" + (f"（{props}）" if props else ""))
    return "；".join(out)


def sheet_facts(d, sid, items, vs, vertical=False):
    """拼版三格：每格的机位与入画构件、跨格锚物在各格的位置、各格光位。

    vertical=True 表示成片是 16:9——拼版改用竖画布、三格竖排，每格才是横幅 16:9。
    成片 9:16 时反之：横画布、三格横排、每格竖幅。两个方向每格面积相同（画布三分之一）。
    """
    cfg = vs.get("sheet") or {}
    cells = cfg.get("cells") or ["front", "left", "right"]
    W, D = d["size"]["w"], d["size"]["d"]
    out = {"legend_plain": legend_plain(d, sid, items),
           "light_line": light_line(d, sid),
           "w": f"{W:g}", "d": f"{D:g}",
           "layout": ("本张是竖版画面，等分成三格横幅，从上到下" if vertical
                      else "本张是横版画面，等分成三格竖幅，从左到右"),
           "front_cam": where(d, items, vs["front"], near=False)}
    lines, lights, miss = [], [], []
    for n, key in enumerate(cells, 1):
        cam = vs.get(key)
        if not cam:
            miss.append(f"缺视角 {key}")
            continue
        cn = VIEW_CN.get(key, key)
        lines.append(f"第{n}格·{cn}：机位在{where(d, items, cam, near=False)}；"
                     f"画框里——{_brief_walls(walls_text(d, items, cam))}")
        lights.append(f"第{n}格（{cn}）{_one_line(light_plain(d, sid, items, cam))}")
    out["cells"] = "\n".join(lines)
    out["light_each"] = _one_line("；".join(lights))
    aids = cfg.get("anchor")
    aids = [aids] if isinstance(aids, str) else list(aids or [])
    if not aids:
        miss.append("缺 sheet.anchor")
    else:
        seen = {}
        for n, key in enumerate(cells, 1):
            cam = vs.get(key)
            if not cam:
                continue
            for aid in aids:
                it = next((i for i in items if i.get("id") == aid), None)
                if not it:
                    if f"anchor {aid} 不在 fixed 里" not in miss:
                        miss.append(f"anchor {aid} 不在 fixed 里")
                    continue
                r = in_frame(cam, _corners(it, d))
                if r:
                    seen.setdefault(n, []).append((it["name"], _pos3((r[0] + r[1]) / 2)))
        for aid in aids:
            it = next((i for i in items if i.get("id") == aid), None)
            if not it:
                continue
            k = sum(1 for n in seen if any(nm == it["name"] for nm, _ in seen[n]))
            if k < 2:
                miss.append(f"{it['name']} 只在 {k} 格可见")
        for n in range(1, len(cells)):
            a = {nm for nm, _ in seen.get(n, [])}
            b = {nm for nm, _ in seen.get(n + 1, [])}
            if not (a & b):
                miss.append(f"第{n}格与第{n + 1}格没有共同锚物")
        out["anchor_all"] = "；".join(
            f"第{n}格——" + "、".join(f"{nm}在{pos}" for nm, pos in v) for n, v in sorted(seen.items()))
    if miss:
        out["_warn"] = "、".join(miss)
    return out


def axon_items_text(d, items):
    """轴测用：整个空间的固定构件按墙全列，不按入画裁。"""
    rows = {k: [] for k in ("N", "S", "E", "W")}
    floor = []
    for it in items:
        w, gap = _wall_of(it, d)
        if it.get("kind") in ("door", "window") or gap <= ON_WALL:
            rows.setdefault(w, []).append(it["name"])
        else:
            floor.append(f"{it['name']}（{_at_room(d, _pts(it, d)).rstrip('的')}）")
    out = []
    for w in ("N", "E", "S", "W"):
        if w in walls_of(d) and rows.get(w):
            out.append(f"{WALL_CN[w]}——" + "、".join(rows[w]))
    if floor:
        out.append("房间中部和地面上——" + "、".join(floor))
    return "；".join(out)


def axon_facts(d, sid, items, vs):
    """轴测：俯看方向、俯角、整个空间的构件清单、尺度参照、光位。"""
    cfg = vs.get("axon") or {}
    src = cfg.get("from") or "front"
    cam = vs.get(src) or vs.get("front")
    W, D = d["size"]["w"], d["size"]["d"]
    x, y = cam["at"]
    ns = "南" if y < D / 2 else "北"
    name = {"front": "主入口", "back": "主位", "left": "西墙", "right": "东墙"}.get(src, src)
    return {"legend_plain": legend_plain(d, sid, items),
            "light_line": light_line(d, sid),
            "w": f"{W:g}", "d": f"{D:g}",
            "axon_from": f"{name}一侧（{ns}）",
            "elev": str(cfg.get("elev") or 45),
            "scale_ref": cfg.get("scale_ref") or "人形剪影",
            "axon_items": axon_items_text(d, items),
            "light": axon_light(d, sid, items)}


# ---------- 多角度（v2.2，2026-11-12）：按墙说方位、按角点判入画、只写画框里的东西 ----------

WALL_CN = {"N": "北墙", "S": "南墙", "E": "东墙", "W": "西墙"}
WALL_DIR = {"N": 0, "E": 90, "S": 180, "W": 270}
REL_ORDER = ("正对的墙", "左手墙", "右手墙")
ANCHOR_KINDS = ("block", "table", "platform", "screen", "pool", "door", "window", "drape")
NEAR_CUT = 0.3          # 机位前 0.3 米以内算出画（贴着镜头的东西不写）
ON_WALL, BY_WALL = 0.25, 1.2


def _corners(it, d):
    """判入画用的点：门窗取两边沿，矩形取四角加中心，线取两端加中点。"""
    W, D = d["size"]["w"], d["size"]["d"]
    k = it.get("kind")
    if k in ("door", "window"):
        t, h = it["at"], float(it.get("width") or 1.0) / 2
        return [{"S": (x, 0), "N": (x, D), "W": (0, x), "E": (W, x)}[it["wall"]] for x in (t - h, t, t + h)]
    if "rect" in it:
        x, y, w, h = it["rect"]
        return [(x, y), (x + w, y), (x, y + h), (x + w, y + h), (x + w / 2, y + h / 2)]
    if "line" in it:
        (x1, y1), (x2, y2) = it["line"]
        return [(x1, y1), ((x1 + x2) / 2, (y1 + y2) / 2), (x2, y2)]
    if "at" in it:
        return [tuple(it["at"])]
    return []


def in_frame(cam, pts, half=None):
    """→ None（不入画）或 (最左角, 最右角, 最近距离, 是否一部分出画)。

    half 可覆盖半视场角：墙面构件归集时用更宽的值（广角全景能看到侧墙上的窗，
    50 度会把侧墙的窗判成画外，导致提示词里写成「素墙」）。
    """
    H = half or HALF_FOV
    locs = [_local(cam, p) for p in pts]
    ins = [(f, a) for f, a in locs if f > NEAR_CUT and abs(a) <= H]
    fwd = [(f, a) for f, a in locs if f > NEAR_CUT]
    spans = any(a < -H for _, a in fwd) and any(a > H for _, a in fwd)
    if not ins and not spans:
        return None
    angs = [a for _, a in ins] or [0.0]
    if spans:
        angs += [-H, H]
    f0 = min(f for f, _ in (ins or fwd))
    return min(angs), max(angs), f0, len(ins) < len(locs)


def _wall_of(it, d):
    """构件靠哪面墙、离墙多远。门窗就在墙上。"""
    if it.get("kind") in ("door", "window"):
        return it["wall"], 0.0
    W, D = d["size"]["w"], d["size"]["d"]
    xs, ys = zip(*_corners(it, d))
    gaps = {"W": min(xs), "E": W - max(xs), "S": min(ys), "N": D - max(ys)}
    gaps = {k: v for k, v in gaps.items() if k in walls_of(d)} or gaps
    w = min(gaps, key=gaps.get)
    return w, max(0.0, gaps[w])


def rel_wall(cam, w):
    """墙相对机位：正对的墙 / 左手墙 / 右手墙 / None（身后）。"""
    r = ((WALL_DIR[w] - heading(cam) + 540) % 360) - 180
    if abs(r) < 45:
        return "正对的墙"
    if abs(r) > 135:
        return None
    return "右手墙" if r > 0 else "左手墙"


def _span(a0, a1, cut):
    s0, s1 = _side(a0), _side(a1)
    t = f"在{s0}" if s0 == s1 else f"从{s0}延伸到{s1}"
    if cut:
        t += "，一部分出画"
    return t


def visible(d, items, cam, half=None):
    """画框里的构件：[(item, a0, a1, f0, cut)]。"""
    out = []
    for it in items:
        r = in_frame(cam, _corners(it, d), half)
        if r:
            out.append((it,) + r)
    return out


def walls_text(d, items, cam):
    """按墙列出画框里的构件，墙上从左到右；地面上的另起一行。只写看得见的。"""
    rows, floor = {k: [] for k in REL_ORDER}, []
    W, D = d["size"]["w"], d["size"]["d"]
    for it, a0, a1, f0, cut in visible(d, items, cam, half=68):
        if occluded(d, items, cam, it):     # 在画框方向上但整件被隔墙/屏/关着的门挡住：不写，写了模型就会画
            continue
        w, gap = _wall_of(it, d)
        rel = rel_wall(cam, w)
        k = it.get("kind")
        if k == "light" and rel and gap <= ON_WALL and w in walls_of(d):
            # 壁灯装在墙上：要列进墙面，否则这面墙会被写成「素墙，墙上没有构件」，
            # 和光位行里点名的壁灯打架（长夜 S002-1 反面实测）
            rows[rel].append(((a0 + a1) / 2, f"{it['name']}，装在墙上，{_span(a0, a1, cut)}"))
            continue
        if k in ("light", "pool"):      # 吊灯等是光位；池子/水面没法判遮挡，别列进画面构件
            continue
        # 只有门窗、以及真正贴在墙面上的挂件才算「在墙上」；
        # 浴缸（pool）和隔断（screen）虽然常常贴着墙，但是落地/独立构件，
        # 写成「贴墙立着」会让模型把浴缸挂到墙上去（S001 反面实测）。
        # 床、桌（table）同理：床头抵墙也是放在地上的，写「贴墙立着」会被画成竖在墙上
        if rel and (k in ("door", "window") or (gap <= ON_WALL and k not in ("pool", "screen", "table", "zone"))):
            how = "，" if k in ("door", "window") else "贴墙立着，"
            rows[rel].append(((a0 + a1) / 2, f"{it['name']}{how}{_span(a0, a1, cut)}"))
        else:
            if rel and gap <= BY_WALL:
                by = f"靠{rel}（{WALL_CN[w]}）"
            elif rel and gap < min(W, D) / 4:
                # 离墙一两米的构件写「在房间中部」会被画到正中（长夜 S002 前台离东墙 2.2 米）
                by = f"离{rel}（{WALL_CN[w]}）约{gap:.1f}米"
            else:
                by = "在房间中部"
            part = part_occluded(d, items, cam, it)
            seen = f"，隔着{'、'.join(part)}的缺口只露出一部分" if part else ""
            floor.append((f0, f"{it['name']}，{by}，离镜头约{f0:.1f}米，{_span(a0, a1, cut)}{seen}"))
    out = []
    for rel in REL_ORDER:
        ws = [w for w in WALL_DIR if w in walls_of(d) and rel_wall(cam, w) == rel]
        if not ws:
            continue
        name = f"{rel}（{'、'.join(WALL_CN[w] for w in ws)}）"
        got = [t for _, t in sorted(rows[rel])]
        out.append(f"{name}" + ("上，从左到右：" + "；".join(got) if got else "：素墙，墙上没有构件") + "。")
    # 室外（档案只列了部分墙面）：画框里没有墙的方向要明说开敞，
    # 否则模板里「没写到的墙面是素墙」会让模型补出围墙（长夜 S001 院落反面）
    if isinstance(d.get("walls"), list):
        opens = [rel for rel in REL_ORDER
                 if not any(w in walls_of(d) and rel_wall(cam, w) == rel for w in WALL_DIR)]
        if opens:
            dirs = "、".join(f"{rel.replace('墙', '方向')}（{WALL_CN[w][0]}）" for rel in opens
                             for w in WALL_DIR if rel_wall(cam, w) == rel)
            out.append(f"{dirs}没有墙，是开敞的室外空间，不画围墙、院墙、栏杆或建筑。")
    if floor:
        out.append("地面上：" + "；".join(t for _, t in sorted(floor)) + "。")
    return "\n".join(out)


def anchors(d, items, cam, front):
    """本张和正面图都清楚可见的大件（家具、门窗、帘幔）。v2.2 起反、左、右各至少要有一件。"""
    fv = {id(x[0]) for x in visible(d, items, front) if not x[4] or x[2] - x[1] > 15}
    return [x[0]["name"] for x in visible(d, items, cam)
            if id(x[0]) in fv and x[0].get("kind") in ANCHOR_KINDS
            and not occluded(d, items, cam, x[0]) and not occluded(d, items, front, x[0])]


def light_plain(d, sid, items, cam):
    """多角度用的光位：画框里的光源点名；画框外和身后的不点名、不带备注，只说光从哪边来。"""
    out = []
    for s, its in light_sources(d, sid, items):
        if not its:
            continue
        inside = [it for it in its if in_frame(cam, _corners(it, d))]
        role = ROLE.get(s.get("role"), "光")
        temp = "，".join(x for x in (TEMP.get(s.get("temp"), ""),
                                     {True: "硬", False: "软"}.get(s.get("hard"), "")) if x)
        if inside:
            sides = sorted({_side(sum(_local(cam, p)[1] for p in _corners(it, d)) / len(_corners(it, d)))
                            for it in inside})
            out.append(f"{role}——{_src_name(inside)}（{temp}），在" + "、".join(sides))
            continue
        dirs = set()
        for it in its:
            for p in _corners(it, d):
                f, a = _local(cam, p)
                dirs.add("镜头后方" if f <= NEAR_CUT else ("画框外左侧" if a < 0 else "画框外右侧"))
        if len(dirs) > 1:
            dirs.discard("镜头后方")
        out.append(f"{role}（{temp}）从{'、'.join(sorted(dirs))}照进画面，光源本身不入画")
    return "；".join(out)


def legend_plain(d, sid, items):
    """平面图读法，只讲线型代表哪类东西，不点名（点名的构件会被画进画面）。平面图不画光位。"""
    kinds = {i.get("kind") for i in items}
    what = {"door": "门", "window": "窗", "platform": "台", "screen": "屏风", "table": "桌案",
            "column": "柱", "light": "灯", "drape": "帘幔", "pool": "水面", "block": "家具或实体",
            "zone": "地面分区"}
    parts = ["黑色双线＝墙"] + [f"{how.split('（')[0]}＝{what[k]}" for k, how in KIND_LABEL if k in kinds]
    return "；".join(dict.fromkeys(parts))


def light_facts(d, sid, items, cam):
    """每个光位在这个机位里的方位：「主光——高脚烛台（暖，硬），在画左、画右两侧」。"""
    out = []
    for s, its in light_sources(d, sid, items):
        if not its:
            continue
        pos = set()
        for it in its:
            for p in _pts(it, d):
                f, a = _local(cam, p)
                if f <= 0.5:
                    pos.add("机位身后")
                elif abs(a) > HALF_FOV:
                    pos.add("画框外左侧" if a < 0 else "画框外右侧")
                elif abs(a) <= SIDE_DEG:
                    pos.add("纵深处，迎着镜头" if s.get("role") == "rim" else "画面居中")
                else:
                    pos.add(_side(a))
        if {"画左", "画右"} <= pos:
            out_both = {"画框外左侧", "画框外右侧"} & pos
            pos -= {"画左", "画右", "画面居中", "画框外左侧", "画框外右侧"}
            pos.add("画左、画右两侧" + ("，一直排到画框外" if out_both else ""))
        if len(pos) > 1:
            pos.discard("机位身后")
        props = _src_props(s)
        order = ["画左", "画面居中", "画右", "纵深处，迎着镜头", "画框外左侧", "画框外右侧", "机位身后"]
        out.append(f"{ROLE.get(s.get('role'), '光')}——{_src_name(its)}" + (f"（{props}）" if props else "")
                   + "，在" + "、".join(sorted(pos, key=lambda p: order.index(p) if p in order else -1)))
    return "；".join(out)


def legend_text(items):
    """构件清单。只报「类别：名字」，不报线型和色块的画法。

    2026-11-25 去噪：原来写「粗黑线＝墙；墙线缺口加短线＝门；橙色粗圈＝主光」这类符号说明，
    对模型是噪声——它靠视觉读图，不靠文字转译；更坏的是「橙色粗圈＝主光」会让它在画面里真画一个橙圈。
    构件名（带方位的，如「落地窗（东）」）才是有用信息，保留。
    """
    parts = []
    for k, _how in KIND_LABEL:
        names = list(dict.fromkeys(i["name"] for i in items if i.get("kind") == k))
        if names:
            parts.append('、'.join(names))
    return "；".join(parts)


def beat_text(P, beats):
    """剧本里这些集-幕的原文。场次行形如「1-2 夜 内 迟府大殿」。"""
    out, on = [], False
    for ln in io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read().split("\n"):
        m = re.match(r"^[\s\u3000]*(\d+-\d+)[\s\u3000]", ln)
        if m:
            on = m.group(1) in beats
        if on:
            out.append(ln.rstrip())
    return "\n".join(out)


# ---------- list ----------

def cmd_list(P, a):
    for s in scenes(P):
        if a.scene and a.scene not in ("all", s["id"]):
            continue
        beats = sorted({b for st in s["states"] for b in st["beats"]},
                       key=lambda b: [int(x) for x in b.split("-")])
        f = arch_path(P, s["id"])
        d = jload(f) if os.path.isfile(f) else None
        t, why = tier_of(P, s, d)
        has = "有档案" if d else "没有档案"
        print(f"{s['id']} {s['name']}｜{has}｜{TIER_CN[t]}（{why}）｜集-幕：{'、'.join(beats)}")
        for st in s["states"]:
            ll = light_line(d, st["sid"]) if d else ""
            print(f"    {st['sid']} {st['label']}｜{'、'.join(st['beats'])}" + (f"｜光感：{ll}" if ll else ""))
        if a.text:
            print("—— 剧本原文 ——")
            print(beat_text(P, set(beats)))
            print()
    return 0


# ---------- check ----------

def _geom_err(it, W, D):
    k = it.get("kind")
    if k not in GEOM:
        return f"kind 只能是 {'/'.join(GEOM)}"
    need = GEOM[k]
    if need == "wall":
        if it.get("wall") not in ("N", "S", "E", "W"):
            return "门窗要写 wall（N/S/E/W）"
        if not isinstance(it.get("at"), (int, float)) or not isinstance(it.get("width"), (int, float)):
            return "门窗要写 at（沿墙的位置，米）和 width"
        lim = W if it["wall"] in "NS" else D
        if it["at"] - it["width"] / 2 < 0 or it["at"] + it["width"] / 2 > lim:
            return "门窗超出墙长"
        return ""
    if need == "rect":
        r = it.get("rect")
        if not (isinstance(r, list) and len(r) == 4):
            return "要写 rect=[x, y, 宽, 深]（x、y 是西南角）"
        if r[0] < 0 or r[1] < 0 or r[0] + r[2] > W or r[1] + r[3] > D or r[2] <= 0 or r[3] <= 0:
            return "rect 超出房间"
        return ""
    if need == "at":
        p = it.get("at")
        if not (isinstance(p, list) and len(p) == 2):
            return "要写 at=[x, y]"
        if not (0 <= p[0] <= W and 0 <= p[1] <= D):
            return "at 超出房间"
        return ""
    ln = it.get("line")
    if not (isinstance(ln, list) and len(ln) == 2 and all(isinstance(p, list) and len(p) == 2 for p in ln)):
        return "要写 line=[[x1,y1],[x2,y2]]"
    if any(not (0 <= p[0] <= W and 0 <= p[1] <= D) for p in ln):
        return "line 超出房间"
    return ""


def _box(it):
    if "rect" in it:
        x, y, w, h = it["rect"]
        return x, y, x + w, y + h
    x, y = it["at"]
    s = it.get("size", 0.6) / 2
    return x - s, y - s, x + s, y + s


def check_one(P, a, d, script, sids_all):
    errs, warns = [], []
    E = lambda s: errs.append(f"{a['id']} {s}")
    Wn = lambda s: warns.append(f"{a['id']} {s}")
    import check_prompts as CP
    if d.get("schema") != SCHEMA:
        E(f"schema 应为 {SCHEMA}")
    if d.get("id") != a["id"] or d.get("name") != a["name"]:
        E(f"id/name 应与总表一致：{a['id']} {a['name']}")
    want = sorted({b for s in a["states"] for b in s["beats"]})
    if sorted(d.get("beats") or []) != want:
        E(f"beats 应是该场景的全部集-幕：{want}")
    size = d.get("size") or {}
    W, D = size.get("w"), size.get("d")
    if not (isinstance(W, (int, float)) and isinstance(D, (int, float)) and W > 0 and D > 0):
        E("size 要写 w（东西宽）和 d（南北深），单位米")
        return errs, warns
    walls = d.get("walls", ["N", "S", "E", "W"])
    if not (isinstance(walls, list) and all(w in ("N", "S", "E", "W") for w in walls)):
        E("walls 只能是 N/S/E/W 组成的列表（哪几面有墙；室内四面都有就不用写）")
        walls = ["N", "S", "E", "W"]
    srcs = d.get("sources") or []
    if not srcs:
        E("sources 至少一条（剧本原句，或按「[推断] 结论 ｜依据：「原句」 ｜推理：……」写）")
    for s in srcs:
        for e in CP.check_source(s, script):
            E("出处：" + e)

    ids = {}
    for it in d.get("fixed") or []:
        i = it.get("id")
        if not i or i in ids:
            E(f"fixed 里 id 为空或重复：{i}")
            continue
        ids[i] = it
        if not it.get("name"):
            E(f"{i} 缺 name")
        g = _geom_err(it, W, D)
        if g:
            E(f"{i}：{g}")
        elif it.get("kind") in ("door", "window") and it.get("wall") not in walls:
            E(f"{i}：门窗开在 {it.get('wall')} 面，但 walls 里没有这一面")
    if len(set(walls)) == 4 and not any(it.get("kind") == "door" for it in ids.values()):
        E("四面有墙的室内场景，fixed 里至少要有一扇门（主入口）")
    solid = [it for it in ids.values() if it.get("kind") in SOLID and not _geom_err(it, W, D)]
    for n, p in enumerate(solid):
        for q in solid[n + 1:]:
            ax0, ay0, ax1, ay1 = _box(p)
            bx0, by0, bx1, by1 = _box(q)
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                Wn(f"{p['id']} 与 {q['id']} 位置重叠，确认是不是写错了坐标")

    st = d.get("states") or {}
    all_ids = set(ids)
    for n, s in enumerate(a["states"]):
        e = st.get(s["sid"])
        if not isinstance(e, dict):
            E(f"states 缺 {s['sid']}（{s['label']}）")
            continue
        diff = e.get("diff") or []
        if n > 0 and not diff and not e.get("same_structure"):
            E(f"{s['sid']} 是后续状态：写 diff（相对首状态的结构变化），结构确实没变就写 same_structure=true")
        for op in diff:
            k = op.get("op")
            if k == "add":
                it = op.get("item") or {}
                g = "缺 id 或 name" if not (it.get("id") and it.get("name")) else _geom_err(it, W, D)
                if g:
                    E(f"{s['sid']} diff add {it.get('id')}：{g}")
                else:
                    all_ids.add(it["id"])
            elif k in ("remove", "replace"):
                if op.get("id") not in ids:
                    E(f"{s['sid']} diff {k} 的 id 不在 fixed 里：{op.get('id')}")
            else:
                E(f"{s['sid']} diff 的 op 只能是 add/remove/replace")
    for n, s in enumerate(a["states"]):
        e = st.get(s["sid"])
        if not isinstance(e, dict):
            continue
        L = e.get("light")
        if not L:
            if n == 0:
                E(f"{s['sid']} 是首状态：要写 light（光感一行 line + 光位 sources）")
            elif not e.get("same_light"):
                E(f"{s['sid']} 是后续状态：光变了写 light，光没变写 same_light=true")
            continue
        ln = L.get("line")
        if not isinstance(ln, str) or not (LINE_MIN <= len(ln.strip()) <= LINE_MAX) or "\n" in ln:
            E(f"{s['sid']} light.line 要一行 {LINE_MIN}–{LINE_MAX} 字（调色＋主光冷暖与方向＋有无直射光＋空气）")
        srcs = L.get("sources") or []
        if not srcs:
            E(f"{s['sid']} light.sources 至少一条")
        if srcs and not any(x.get("role") == "key" for x in srcs):
            E(f"{s['sid']} light.sources 里要有一条 role=key（主光）")
        items = apply_state(d, s["sid"]) if not errs else []
        for x in srcs:
            if x.get("role") not in ROLE:
                E(f"{s['sid']} 光位 role 只能是 {'/'.join(ROLE)}：{x.get('role')}")
            if x.get("temp") not in TEMP:
                E(f"{s['sid']} 光位 temp 只能是 {'/'.join(TEMP)}：{x.get('temp')}")
            if "hard" in x and not isinstance(x["hard"], bool):
                E(f"{s['sid']} 光位 hard 只能是 true/false")
            if items:
                hit = _match(items, x.get("from"))
                if not hit:
                    E(f"{s['sid']} 光位 from={x.get('from')} 在本状态的构件里找不到")
                elif any(i.get("kind") not in LIGHT_FROM for i in hit):
                    E(f"{s['sid']} 光位 from={x.get('from')} 只能指向 light/door/window/zone 构件")
    for k in st:
        if k not in {s["sid"] for s in a["states"]}:
            E(f"states 里的 {k} 不是该场景的状态号")

    if d.get("tier") is not None and d["tier"] not in TIER_VIEWS:
        E("tier 只能是 frequent 或 one_off（仅作复用频次标记）")
    # 2026-11-25 起出图机位全部取 scene_coverage.json（space.py coverage 门禁）。
    # 档案里的 views 只剩 axon 诊断有用；其余是旧数据，只提醒、不拦，免得老档案全部过不了门禁。
    raw = d.get("views") or {}
    old = [k for k in raw if k != "axon"]
    if old:
        Wn(f"views.{'/'.join(old)} 是旧机位，出图不再读它（机位以 scene_coverage.json 为准），可删")
    v = views_of(d)

    ax = v.get("axon")
    if ax is not None and ax.get("enabled", False):
        if not ax.get("why"):
            E("启用轴测诊断时必须写 why，说明待检查的具体空间问题")
        try:
            e = float(ax.get("elev") or 45)
        except Exception:
            e = 0.0
        if not (30 <= e <= 60):
            E(f"views.axon.elev 要在 30–60 之间（现在是 {ax.get('elev')}）")
        if (ax.get("from") or "front") not in v:
            E("views.axon.from 指向的视角没定义机位")
        if not ax.get("why"):
            E("启用轴测诊断时必须写 why，说明待检查的具体空间问题")

    for key, b in (d.get("blocking") or {}).items():
        if not re.fullmatch(r"EP\d{2}-G\d{2}", key):
            E(f"blocking 的键应形如 EP01-G03：{key}")
            continue
        if b.get("beat") not in (d.get("beats") or []):
            E(f"{key} 的 beat 不在本场景的集-幕里：{b.get('beat')}")
        if b.get("state") not in st:
            E(f"{key} 的 state 不是本场景的状态号：{b.get('state')}")
        used = {}
        for p in b.get("people") or []:
            who = p.get("who") or "?"
            if p.get("crowd"):
                for pt in p.get("points") or []:
                    try:
                        if not (0 <= pt[0] <= W and 0 <= pt[1] <= D):
                            E(f"{key} {who} 有点位超出房间：{pt}")
                        angle(pt[2])
                    except Exception as ex:
                        E(f"{key} {who} 点位写法不对（[x, y, 朝向]）：{pt} {ex}")
                continue
            if p.get("sid") and p["sid"] not in sids_all:
                E(f"{key} {who} 的 sid 不在总表里：{p['sid']}")
            at = p.get("at")
            if not (isinstance(at, list) and len(at) == 2 and 0 <= at[0] <= W and 0 <= at[1] <= D):
                E(f"{key} {who} 缺 at 或超出房间")
            try:
                angle(p.get("face"))
            except Exception as ex:
                E(f"{key} {who}：{ex}")
            c = p.get("color")
            if c not in PALETTE:
                E(f"{key} {who} 的 color 只能是 {'/'.join(PALETTE)}")
            elif c in used:
                E(f"{key} {who} 与 {used[c]} 用了同一个颜色")
            else:
                used[c] = who
        cam = b.get("camera")
        if not cam:
            Wn(f"{key} 没写 camera：站位图不画机位，画左/画右按「机位在南朝北」核对")
        elif not (isinstance(cam.get("at"), list) and isinstance(cam.get("look"), list)) or cam["at"] == cam["look"]:
            E(f"{key} camera 要写 at 和 look")
        for pr in b.get("props") or []:
            at = pr.get("at")
            if not (pr.get("name") and isinstance(at, list) and 0 <= at[0] <= W and 0 <= at[1] <= D):
                E(f"{key} props 每项要有 name 和房间内的 at")

    lock = os.path.join(P, SUB, "_lock.json")
    if os.path.isfile(lock):
        lk = jload(lock)
        for s in a["states"]:
            if lk.get(s["sid"]) and s["sid"] in st and lk[s["sid"]] != structure_sha(d, s["sid"]):
                Wn(f"{s['sid']} 的固定结构在平面图上传之后改过：重新 render + upload（不花积分）；"
                   f"已出的场景图可能对不上，只记录，重出由用户点名")
    return errs, warns


def check_scenes(P, only=None):
    """only 为 None 查全部场景，否则只查这些场景 ID。返回 (不合格, 提醒, 查了几份)。"""
    import check_prompts as CP
    script = CP.norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    assets = jload(os.path.join(P, "01_总表", "assets.json"))["assets"]
    sids_all = {s["sid"] for x in assets for s in x["states"]}
    errs, warns, n = [], [], 0
    for s in scenes(P):
        if only is not None and s["id"] not in only:
            continue
        f = arch_path(P, s["id"])
        if not os.path.isfile(f):
            errs.append(f"{s['id']} {s['name']} 没有空间档案（{f}）")
            continue
        try:
            d = jload(f)
        except Exception as ex:
            errs.append(f"{s['id']} 档案不是合法 JSON：{ex}")
            continue
        e, w = check_one(P, s, d, script, sids_all)
        errs += e
        warns += w
        n += 1
    return errs, warns, n


# ---------- scene_coverage.json（分境完成后的场景出图调度清单） ----------

COV_SCHEMA = "manju-coverage/v1"
COV_FILE = os.path.join(SUB, "scene_coverage.json")
COV_VIEWS = ("front", "back", "left", "right", "detail", "oblique")
GID = re.compile(r"EP\d{2,}-G\d{2}")


def storyboard_refs(P):
    """场景状态 → {EPxx-Gyy…}。
    v2.2 起导演稿没有段头【参考】，组与参考在 _jobs/storyboard/EPxx.groups.json（④a 产出），优先读它；
    某集没有 groups.json 时才退回读该集原版分镜段头【参考】（v2.2 之前的旧稿，段号即组号）。"""
    out = {}
    done = set()
    for gj in sorted(glob.glob(os.path.join(P, "_jobs", "storyboard", "EP*.groups.json"))):
        m = re.fullmatch(r"EP(\d+)\.groups\.json", os.path.basename(gj))
        if not m:
            continue
        ep = int(m.group(1))
        try:
            groups = jload(gj).get("groups") or []
        except Exception:
            continue        # 坏文件不算已覆盖，交给下面退回读导演稿；仍没有就由对账报缺
        done.add(ep)
        for g in groups:
            gid = re.fullmatch(r"G(\d+)", str(g.get("g", "")))
            if not gid:
                continue
            for sid in g.get("refs") or []:
                if re.fullmatch(r"S\d{3}[A-Z]?-\d+", str(sid)):
                    out.setdefault(sid, set()).add(f"EP{ep:02d}-G{int(gid.group(1)):02d}")
    for f in sorted(glob.glob(os.path.join(P, "06_分镜", "EP*.md"))):
        m = re.fullmatch(r"EP(\d+)\.md", os.path.basename(f))
        if not m or int(m.group(1)) in done:
            continue        # 只认 EP<数字>.md；有 groups.json 的集以它为准
        ep, seg = int(m.group(1)), None
        for ln in io.open(f, encoding="utf-8").read().split("\n"):
            s = ln.strip()
            g = re.match(r"^##\s*段(\d+)", s)
            if g:
                seg = int(g.group(1))
                continue
            if seg and s.startswith("【参考】"):
                for sid in re.findall(r"S\d{3}[A-Z]?-\d+", s):
                    out.setdefault(sid, set()).add(f"EP{ep:02d}-G{seg:02d}")
                seg = None
    return out


def _seg_cross(p1, p2, q1, q2):
    """两条线段是否相交（含端点擦边不算）。"""
    def cr(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1, d2 = cr(q1, q2, p1), cr(q1, q2, p2)
    d3, d4 = cr(p1, p2, q1), cr(p1, p2, q2)
    return d1 * d2 < -1e-9 and d3 * d4 < -1e-9


def occluded(d, items, cam, it):
    """构件的每个判定点都被隔墙/屏/幔挡住 → 返回挡住它的构件名列表；看得到返回 []。"""
    hit, free = _occ_split(d, items, cam, it)
    return [] if free else hit


def part_occluded(d, items, cam, it):
    """只有一部分判定点被挡（比如隔着隔墙的门洞看过去）→ 挡住的构件名；全露或全挡返回 []。"""
    hit, free = _occ_split(d, items, cam, it)
    return hit if hit and free else []


def _occ_split(d, items, cam, it):
    segs = []
    for w in items:
        if w is it:
            continue
        if w.get("kind") in ("screen", "drape") and "line" in w:
            segs.append((w["name"], tuple(w["line"][0]), tuple(w["line"][1])))
        elif w.get("occludes") and "rect" in w:     # 关着的门、到顶的柜：在档案里标 occludes: true
            x, y, ww, hh = w["rect"]
            c = [(x, y), (x + ww, y), (x + ww, y + hh), (x, y + hh)]
            segs += [(w["name"], c[k], c[(k + 1) % 4]) for k in range(4)]
    by, free = [], 0
    for p in _corners(it, d):
        hit = [n for n, a, b in segs if _seg_cross(cam["at"], p, a, b)]
        if hit:
            by += hit
        else:
            free += 1
    return list(dict.fromkeys(by)), free


def _cam_errs(d, items, cam, need, tag):
    """机位门禁：站在房间内、看向点不同、2.5 米内不被挡、点名构件都在画框里。"""
    errs = []
    W, D = d["size"]["w"], d["size"]["d"]
    at, look = cam.get("at"), cam.get("look")
    if not (isinstance(at, list) and isinstance(look, list) and len(at) == 2 and len(look) == 2) or at == look:
        return [f"{tag} 要写 at 和 look（[x, y]，米）"]
    if not (0 < at[0] < W and 0 < at[1] < D):
        errs.append(f"{tag} 机位 {at} 不在房间内（0–{W:g} × 0–{D:g}）")
    if not str(cam.get("why") or "").strip():
        errs.append(f"{tag} 缺 why：写出它覆盖的是哪几组的什么动作/墙面")
    if errs:
        return errs
    # 要拍的构件本身不算遮挡；射线只查到看向点为止（小房间里看向点常在 2.5 米内）
    reach = min(2.5, math.hypot(look[0] - at[0], look[1] - at[1]))
    hit = blocked(d, [i for i in items if i.get("id") not in set(need or [])], cam, near=reach)
    if hit:
        errs.append(f"{tag} 机位前 2.5 米被挡：{'、'.join(hit)}")
    by = {i.get("id"): i for i in items}
    seen = {it.get("id") for it, *_ in visible(d, items, cam)}
    for i in need or []:
        if i not in by:
            errs.append(f"{tag} 点名的构件 {i} 不在该状态的结构里")
        elif i not in seen:
            errs.append(f"{tag} 画框里看不到 {by[i]['name']}（{i}）：换机位，或把它挪到补充视角")
        else:
            wall = occluded(d, items, cam, by[i])
            if wall:
                errs.append(f"{tag} {by[i]['name']}（{i}）在画框方向上，但被 {'、'.join(wall)} 挡住")
    return errs


def _oblique_errs(d, items, sv, tag):
    """斜俯机位的可行性。它是本空间的一台真实高机位（不是轴测，不剖墙、不穿模），
    所以只判三件物理上说得通的事：机位落在房间内、高度在人与天花之间、写清用途。
    遮挡和画框覆盖不在这里判：平面几何算不出高位越过矮家具的那部分，
    硬判会把合理机位拦掉，反而逼着人去改坐标迁就脚本。"""
    errs, warns = [], []
    W, D = d["size"]["w"], d["size"]["d"]
    at, look = sv.get("at"), sv.get("look")
    if not (isinstance(at, list) and isinstance(look, list) and len(at) == 2 and len(look) == 2) or at == look:
        return [f"{tag} 要写 at 和 look（[x, y]，米）"], warns
    if not (0 < at[0] < W and 0 < at[1] < D):
        errs.append(f"{tag} 机位 {at} 不在房间内（0–{W:g} × 0–{D:g}）")
    if not str(sv.get("why") or "").strip():
        errs.append(f"{tag} 缺 why：写清哪几组的哪几个镜头要这个高位总览")
    eye = sv.get("eye")
    if not isinstance(eye, (int, float)):
        errs.append(f"{tag} 缺 eye：高位机位必须写离地高度（米）")
    elif not (1.6 <= eye <= 6.0):
        errs.append(f"{tag} eye {eye} 米超出 1.6–6.0：低了不如用单机位补视角，高了室内架不起来")
    else:
        h = (d.get("size") or {}).get("h")
        if isinstance(h, (int, float)):
            if eye > h - 0.3:
                errs.append(f"{tag} eye {eye} 米贴到或超过净高 {h} 米：机位要在天花以下，"
                            f"减到 {max(h - 0.3, 1.6):g} 米以内")
        else:
            if eye >= 2.8:
                warns.append(f"{tag} 档案 size 没写 h（净高）：eye {eye:g} 米接近普通天花，"
                             "确认它比天花低 0.3 米以上，或给 size 补 h")
        span = math.hypot(look[0] - at[0], look[1] - at[1]) or 1.0
        pitch = math.degrees(math.atan(max(eye - 1.6, 0) / span))
        if pitch < 15:
            warns.append(f"{tag} 这个机位只出得来 {pitch:.0f}° 俯角（离地 {eye:g} 米、看 {span:.1f} 米远）："
                         "和一张平视补视角差别不大，这处值不值得单独出一张，再确认")
    ids = {it.get("id") for it in items}
    for i in sv.get("must_see") or []:
        if i not in ids:
            errs.append(f"{tag} 点名的构件 {i} 不在该状态的结构里")
    return errs, warns


def check_coverage(P):
    """→ (errs, warns, 记录数)。文件缺失算一条 err。"""
    f = os.path.join(P, COV_FILE)
    if not os.path.isfile(f):
        return [f"缺 {COV_FILE}：全剧分境通过 check_storyboard.py 后再汇总"], [], 0
    try:
        cov = jload(f)
    except Exception as ex:
        return [f"{COV_FILE} 不是合法 JSON：{ex}"], [], 0
    errs, warns = [], []
    if cov.get("schema") != COV_SCHEMA:
        errs.append(f"schema 应为 {COV_SCHEMA}")
    sc = {a["id"]: a for a in scenes(P)}
    refs = storyboard_refs(P)
    if not refs:
        # 场景资产后置在分境之后：没有原版分镜（或段头【参考】里一个场景状态都没有）就没东西可对账
        errs.append("没有任何场景参考：_jobs/storyboard 下没有 EPxx.groups.json（旧稿则 06_分镜 没有段头【参考】）。先走完流程④ 封存 + ④a group_storyboard.py，再汇总 coverage")
    listed, n = set(), 0
    for rec in cov.get("scenes") or []:
        sid = rec.get("sid")
        if sid not in sc:
            errs.append(f"scenes 里的 {sid} 不是总表里的场景")
            continue
        fa = arch_path(P, sid)
        if not os.path.isfile(fa):
            errs.append(f"{sid} 没有空间档案，coverage 无从核对")
            continue
        d = jload(fa)
        own = {s["sid"] for s in sc[sid]["states"]}
        for st in rec.get("states") or []:
            n += 1
            k = st.get("state")
            tag = f"{k}"
            if k not in own:
                errs.append(f"{sid} 的 states 里 {k} 不是该场景的状态号")
                continue
            listed.add(k)
            items = apply_state(d, k)
            ub = set(st.get("used_by") or [])
            bad = [g for g in ub if not GID.fullmatch(g)]
            if bad:
                errs.append(f"{tag} used_by 写法应为 EP01-G03：{bad}")
            # provisional（2026-11-25）：分镜还没写到这些集时，允许先按档案预置覆盖并出图。
            # 该状态不对账分镜组号；分镜写完后必须删掉 provisional 回填 used_by，届时规则自动恢复严格。
            prov = bool(st.get("provisional"))
            if prov:
                if refs.get(k):
                    errs.append(f"{tag} 标了 provisional，但分镜 {sorted(refs[k])} 已经引用了它：删掉 provisional 并按实填 used_by")
                elif ub:
                    errs.append(f"{tag} 标了 provisional，used_by 要留空（还没有分镜组号可对）")
                else:
                    warns.append(f"{tag} 是 provisional（分镜未覆盖），出图后写分镜时必须回填 used_by")
            else:
                extra = ub - refs.get(k, set())
                if refs and extra:
                    errs.append(f"{tag} used_by 里 {sorted(extra)} 的段头【参考】没有 {k}")
                lack = refs.get(k, set()) - ub
                if lack:
                    errs.append(f"{tag} 这些组段头引用了它但 used_by 没列：{sorted(lack)}")
            unr = st.get("unresolved") or []
            if not isinstance(unr, list):
                errs.append(f"{tag} unresolved 必须是列表")
            elif unr:
                warns.append(f"{tag} 有 {len(unr)} 条 unresolved，出图会被拦：{'；'.join(map(str, unr))}")
                continue        # 待定的状态不查机位
            pv = st.get("primary_view")
            if not isinstance(pv, dict):
                errs.append(f"{tag} 缺 primary_view")
            else:
                if pv.get("view") not in COV_VIEWS[:4]:
                    errs.append(f"{tag} primary_view.view 只能是 front/back/left/right")
                errs += _cam_errs(d, items, pv, pv.get("must_see") or st.get("required_fixed_items"),
                                  f"{tag} primary_view")
            for i, sv in enumerate(st.get("supplemental_views") or []):
                t2 = f"{tag} supplemental_views[{i}]"
                if not isinstance(sv, dict) or sv.get("view") not in COV_VIEWS[1:]:
                    errs.append(f"{t2}.view 只能是 back/left/right/detail/oblique")
                    continue
                su = set(sv.get("used_by") or [])
                if not su:
                    if prov:
                        warns.append(f"{t2} 是 provisional，没写 used_by（分镜回填后补上）")
                    else:
                        errs.append(f"{t2} 缺 used_by：补充视角必须点名是哪几组要用")
                elif su - ub:
                    errs.append(f"{t2} used_by {sorted(su - ub)} 不在本状态的 used_by 里")
                if sv["view"] == "detail":
                    ids = {it.get("id") for it in items}
                    foc = sv.get("focus") or []
                    if not foc or any(x not in ids for x in foc):
                        errs.append(f"{t2} detail 要写 focus（该状态结构里的构件 id）")
                    if not str(sv.get("why") or "").strip():
                        errs.append(f"{t2} 缺 why")
                    continue
                if sv["view"] == "oblique":
                    e, w = _oblique_errs(d, items, sv, t2)
                    errs += e
                    warns += w
                    continue
                errs += _cam_errs(d, items, sv, sv.get("must_see"), t2)
            ax = st.get("axon_diagnostic")
            if ax and not (isinstance(ax, str) and len(ax.strip()) >= 12):
                errs.append(f"{tag} axon_diagnostic 要么 false，要么写出具体要诊断的空间问题（≥12 字）")
    for k in sorted(set(refs) - listed):
        errs.append(f"{k} 被 {sorted(refs[k])} 的段头【参考】引用，但 coverage 没有记录（视频节点会跳过它）")
    return errs, warns, n


def cmd_coverage(P, a):
    errs, warns, n = check_coverage(P)
    for w in warns:
        print("⚠ " + w)
    for e in errs:
        print("✗ " + e)
    print(f"场景覆盖门禁：检查 {n} 个状态，{len(errs)} 条不合格，{len(warns)} 条提醒")
    return 1 if errs else 0


def cmd_check(P, a):
    errs, warns, n = check_scenes(P, None if not a.scene or a.scene == "all" else {a.scene})
    for w in warns:
        print("⚠ " + w)
    for e in errs:
        print("✗ " + e)
    print(f"空间档案门禁：检查 {n} 份，{len(errs)} 条不合格，{len(warns)} 条提醒")
    return 1 if errs else 0


# ---------- render ----------

def _canvas(d):
    from PIL import Image, ImageDraw
    W, D = d["size"]["w"], d["size"]["d"]
    sc = min(1760 / (W + 2 * MARGIN), 1760 / (D + 2 * MARGIN)) * SS
    img = Image.new("RGB", (int((W + 2 * MARGIN) * sc), int((D + 2 * MARGIN) * sc)), "white")
    T = lambda x, y: ((x + MARGIN) * sc, (D + MARGIN - y) * sc)
    return img, ImageDraw.Draw(img), T, sc


def _dashed(dr, p0, p1, fill, width, dash):
    (x0, y0), (x1, y1) = p0, p1
    L = math.hypot(x1 - x0, y1 - y0)
    if L == 0:
        return
    n = int(L // dash)
    for i in range(0, n + 1, 2):
        a, b = i * dash / L, min((i + 1) * dash / L, 1)
        dr.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                fill=fill, width=width)


def _draw_fixed(dr, T, sc, d, items, sid=None):
    """黑白线稿（2026-11-25 用户定）：双线墙、门＝缺口+门扇+开启弧、窗＝三线，构件只画轮廓线，
    不填色、不画地面底色、不画光位。档案里构件自带的 color 字段一律不用。sid 参数保留兼容，不再画光。"""
    W, D = d["size"]["w"], d["size"]["d"]
    LW = {k: max(1, int(v * SS)) for k, v in LW_PX.items()}
    walls = walls_of(d)
    by = lambda k: [i for i in items if i.get("kind") == k]

    def box(x, y, w, h, color=INK, width=None, inset=0.0):
        x, y, w, h = x + inset, y + inset, w - 2 * inset, h - 2 * inset
        (x0, y0), (x1, y1) = T(x, y + h), T(x + w, y)
        dr.rectangle([x0, y0, x1, y1], outline=color, width=width or LW["main"])

    def dbox(x, y, w, h, color, width, dash):
        for p0, p1 in [((x, y), (x + w, y)), ((x + w, y), (x + w, y + h)),
                       ((x + w, y + h), (x, y + h)), ((x, y + h), (x, y))]:
            _dashed(dr, T(*p0), T(*p1), color, width, dash)

    # 没声明为墙的边：浅灰虚线，示意场地范围
    if len(walls) < 4:
        for p0, p1 in [((0, 0), (W, 0)), ((W, 0), (W, D)), ((W, D), (0, D)), ((0, D), (0, 0))]:
            _dashed(dr, T(*p0), T(*p1), "#C9C9C9", LW["hair"], 0.4 * sc)
    for it in by("zone"):
        dbox(*it["rect"], GREY, LW["hair"], 0.32 * sc)
    for it in by("platform"):
        x, y, w, h = it["rect"]
        n, side, st = int(it.get("steps") or 0), it.get("steps_side", "S"), 0.32
        if n:
            sx, sy, sw, sh = {"S": (x, y - n * st, w, n * st), "N": (x, y + h, w, n * st),
                              "W": (x - n * st, y, n * st, h), "E": (x + w, y, n * st, h)}[side]
            for k in range(n + 1):
                if side in "SN":
                    dr.line([T(sx, sy + k * st), T(sx + sw, sy + k * st)], fill=INK2, width=LW["fine"])
                else:
                    dr.line([T(sx + k * st, sy), T(sx + k * st, sy + sh)], fill=INK2, width=LW["fine"])
            if side in "SN":
                for xx in (sx, sx + sw):
                    dr.line([T(xx, sy), T(xx, sy + sh)], fill=INK2, width=LW["main"])
            else:
                for yy in (sy, sy + sh):
                    dr.line([T(sx, yy), T(sx + sw, yy)], fill=INK2, width=LW["main"])
        box(x, y, w, h, INK, LW["struct"])
    for it in by("pool"):
        x, y, w, h = it["rect"]
        box(x, y, w, h, INK, LW["main"])
        if min(w, h) > 0.55:
            i = min(w, h) * 0.18
            dbox(x + i, y + i, w - 2 * i, h - 2 * i, INK2, LW["fine"], 0.22 * sc)
    for it in by("table"):
        x, y, w, h = it["rect"]
        box(x, y, w, h, INK, LW["main"])
        box(x, y, w, h, INK2, LW["fine"], inset=min(w, h) * 0.12)
    for it in by("block"):
        x, y, w, h = it["rect"]
        box(x, y, w, h, INK, LW["main"])
        dr.line([T(x, y), T(x + w, y + h)], fill=INK2, width=LW["fine"])
    for it in by("column"):
        s, (cx, cy) = it.get("size", 0.6), it["at"]
        box(cx - s / 2, cy - s / 2, s, s, INK, LW["struct"])
        dr.line([T(cx - s / 2, cy - s / 2), T(cx + s / 2, cy + s / 2)], fill=INK2, width=LW["fine"])
        dr.line([T(cx - s / 2, cy + s / 2), T(cx + s / 2, cy - s / 2)], fill=INK2, width=LW["fine"])
    for it in by("screen"):
        dr.line([T(*it["line"][0]), T(*it["line"][1])], fill=INK, width=LW["struct"])
    for it in by("drape"):
        _dashed(dr, T(*it["line"][0]), T(*it["line"][1]), INK, LW["main"], 0.26 * sc)
    for it in by("light"):
        (cx, cy), r = T(*it["at"]), 0.2 * sc
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], outline=INK, width=LW["main"])
    # 墙 + 门窗：双线墙，门窗在两条线上都开缺口
    sides = {"S": ((0, 0), W, (0, 1)), "N": ((0, D), W, (0, -1)),
             "W": ((0, 0), D, (1, 0)), "E": ((W, 0), D, (-1, 0))}
    for k, (p0, length, nrm) in sides.items():
        if k not in walls:
            continue
        inner = (lambda t, k=k, p0=p0: (t, p0[1]) if k in "SN" else (p0[0], t))
        outer = (lambda t, inner=inner, nrm=nrm: (inner(t)[0] - nrm[0] * WALL_T, inner(t)[1] - nrm[1] * WALL_T))
        mid = (lambda t, inner=inner, nrm=nrm: (inner(t)[0] - nrm[0] * WALL_T / 2, inner(t)[1] - nrm[1] * WALL_T / 2))
        ops = sorted([(i["at"] - i["width"] / 2, i["at"] + i["width"] / 2, i)
                      for i in items if i.get("kind") in ("door", "window") and i.get("wall") == k],
                     key=lambda o: o[0])
        # 两端相邻的墙存在时，外墙线延长一个墙厚接成墙角；墙的自由端画封口
        adj = {"S": ("W", "E"), "N": ("W", "E"), "W": ("S", "N"), "E": ("S", "N")}[k]
        ext0 = WALL_T if adj[0] in walls else 0.0
        ext1 = WALL_T if adj[1] in walls else 0.0
        cur = 0.0
        for a, b, i in ops:
            if a > cur:
                dr.line([T(*inner(cur)), T(*inner(a))], fill=INK, width=LW["struct"])
                dr.line([T(*outer(cur - (ext0 if cur == 0 else 0))), T(*outer(a))], fill=INK, width=LW["struct"])
            if i["kind"] == "window":
                for pt in (inner, mid, outer):
                    dr.line([T(*pt(a)), T(*pt(b))], fill=INK, width=LW["fine"])
            else:
                _door(dr, T, inner, nrm, a, b, LW)
            cur = max(cur, b)
        if cur < length:
            dr.line([T(*inner(cur)), T(*inner(length))], fill=INK, width=LW["struct"])
            dr.line([T(*outer(cur - (ext0 if cur == 0 else 0))), T(*outer(length + ext1))], fill=INK, width=LW["struct"])
        for t0, ext in ((0.0, ext0), (length, ext1)):
            if not ext:
                dr.line([T(*inner(t0)), T(*outer(t0))], fill=INK, width=LW["struct"])


def _door(dr, T, inner, nrm, a, b, LW):
    """缺口 + 门扇 + 开启弧，弧扫向室内；宽于 1.2m 按双扇。弧用折线画（PIL 的弧角度是屏幕坐标，会画反）。"""
    w = b - a
    double = w > 1.2
    rad = w / 2 if double else w
    pa, pb = inner(a), inner(b)
    tang = ((pb[0] - pa[0]) / w, (pb[1] - pa[1]) / w)
    for hinge, sgn in ([(a, 1)] if not double else [(a, 1), (b, -1)]):
        hx, hy = inner(hinge)
        dr.line([T(hx, hy), T(hx + nrm[0] * rad, hy + nrm[1] * rad)], fill=INK, width=LW["main"])
        a0 = math.atan2(tang[1] * sgn, tang[0] * sgn)
        a1 = math.atan2(nrm[1], nrm[0])
        dd = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        pts = [T(hx + rad * math.cos(a0 + dd * j / 16), hy + rad * math.sin(a0 + dd * j / 16)) for j in range(17)]
        dr.line(pts, fill=GREY, width=LW["hair"])


def _light_rows(d, sid, items):
    rows = []
    for s, its in light_sources(d, sid, items):
        if its:
            props = _src_props(s)
            rows.append((None, None, f"{ROLE.get(s.get('role'), '光')}：{_src_name(its)}" + (f"（{props}）" if props else "")
                         + "（图上不画光位）"))
    ll = light_line(d, sid)
    if ll:
        rows.append((None, None, f"光感：{ll}"))
    return rows


def _person(dr, T, sc, x, y, ang, color, r=0.44, L=1.3):
    dx, dy = math.sin(math.radians(ang)), math.cos(math.radians(ang))
    x2, y2 = x + dx * L, y + dy * L
    dr.line([T(x, y), T(x2, y2)], fill=color, width=max(2, int(0.14 * sc)))
    h = r * 0.6
    dr.polygon([T(x2 + dx * h * 1.5, y2 + dy * h * 1.5), T(x2 - dy * h, y2 + dx * h), T(x2 + dy * h, y2 - dx * h)],
               fill=color)
    (cx, cy), rr = T(x, y), r * sc
    dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=color, outline="#222222", width=max(1, int(0.04 * sc)))


def _camera(dr, T, sc, cam, diag):
    x, y = cam["at"]
    a = math.radians(heading(cam))
    fov, L = math.radians(cam.get("fov", 60)), 0.42 * diag
    for s in (-1, 1):
        b = a + s * fov / 2
        _dashed(dr, T(x, y), T(x + math.sin(b) * L, y + math.cos(b) * L), "#222222",
                max(2, int(0.05 * sc)), 0.35 * sc)
    dx, dy, s = math.sin(a), math.cos(a), 0.8
    dr.polygon([T(x + dx * s, y + dy * s), T(x - dx * s * 0.5 - dy * s * 0.7, y - dy * s * 0.5 + dx * s * 0.7),
                T(x - dx * s * 0.5 + dy * s * 0.7, y - dy * s * 0.5 - dx * s * 0.7)], fill="black")


def _keep_old(path, data):
    """平面图 PNG 一律留存：内容变了才写新图，旧图挪进同目录 _旧版/，后续集数还要查。"""
    if os.path.isfile(path):
        if io.open(path, "rb").read() == data:
            return False
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(os.path.getmtime(path)))
        bak = os.path.join(os.path.dirname(path), "_旧版")
        os.makedirs(bak, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(path))
        os.replace(path, os.path.join(bak, f"{stem}_{stamp}{ext}"))
        print(f"    旧图留存 → _旧版/{stem}_{stamp}{ext}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "wb").write(data)
    return True


def _png(img):
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _save(img, path):
    from PIL import Image
    _keep_old(path, _png(img.resize((img.width // SS, img.height // SS), Image.LANCZOS)))


def _legend(path, title, rows):
    """带文字的图例：只给人看，不上传。rows = [(颜色, 形状, 文字)]，形状 dot/square/tri/dash。"""
    from PIL import Image, ImageDraw, ImageFont
    font = None
    for f in FONTS:
        if os.path.isfile(f):
            font = ImageFont.truetype(f, 26)
            break
    if font is None:
        print("  ⚠ 找不到中文字体，图例没画（平面图本身不受影响）")
        return
    lines = [(None, None, title)] + rows
    w = int(max(font.getlength(t) for _, _, t in lines)) + 120
    img = Image.new("RGB", (w, 56 * len(lines) + 40), "white")
    dr = ImageDraw.Draw(img)
    for n, (c, shape, t) in enumerate(lines):
        y = 30 + n * 56
        if shape == "dot":
            dr.ellipse([30, y, 62, y + 32], fill=c)
        elif shape == "square":
            dr.rectangle([30, y, 62, y + 32], fill=c)
        elif shape == "tri":
            dr.polygon([(46, y), (30, y + 32), (62, y + 32)], fill=c)
        elif shape == "dash":
            _dashed(dr, (26, y + 16), (66, y + 16), c, 6, 8)
        dr.text((90 if shape else 30, y - 2), t, fill="#222222", font=font)
    _keep_old(path, _png(img))


def _fixed_rows(items):
    rows = []
    for k, how in KIND_LABEL:
        names = list(dict.fromkeys(i["name"] for i in items if i.get("kind") == k))
        if names:
            rows.append((None, None, f"{how}＝{'、'.join(names)}"))
    return rows


def cmd_render(P, a):
    try:
        import PIL  # noqa: F401
    except ImportError:
        sys.exit("本机没有 Pillow：python -m pip install pillow")
    n = 0
    if a.scene:
        for s, d in archives(P, a.scene):
            for st in s["states"]:
                if st["sid"] not in (d.get("states") or {}):
                    continue
                items = apply_state(d, st["sid"])
                img, dr, T, sc = _canvas(d)
                _draw_fixed(dr, T, sc, d, items, st["sid"])
                out = os.path.join(P, SUB, f"{st['sid']}_平面图.png")
                _save(img, out)
                _legend(os.path.join(P, SUB, f"{st['sid']}_图例.png"),
                        f"{st['sid']} {s['name']}（{st['label']}）｜上北下南｜东西 {d['size']['w']}m × 南北 {d['size']['d']}m",
                        _fixed_rows(items) + _light_rows(d, st["sid"], items))
                print(f"  ✓ {out}")
                n += 1
    if a.ep:
        want = {x.strip().upper() for x in (a.only or "").replace(",", " ").split() if x.strip()}
        for s, d in archives(P):
            for key, b in sorted((d.get("blocking") or {}).items()):
                ep, g = key.split("-")
                if ep != f"EP{a.ep:02d}" or (want and g not in want):
                    continue
                items = apply_state(d, b["state"])
                img, dr, T, sc = _canvas(d)
                _draw_fixed(dr, T, sc, d, items, b["state"])
                rows = []
                for pr in b.get("props") or []:
                    # 道具常落在棕色案面上：白圈描边，避免和案面糊成一片
                    (cx, cy), r = T(*pr["at"]), 0.26 * sc
                    dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=PROP, outline="white",
                               width=max(2, int(0.08 * sc)))
                    rows.append((PROP, "dot", f"暗红小点＝{pr['name']}" + (f"（{pr['note']}）" if pr.get("note") else "")))
                people = []
                for p in b.get("people") or []:
                    if p.get("crowd"):
                        for x, y, f in p["points"]:
                            _person(dr, T, sc, x, y, angle(f), CROWD, r=0.3, L=0.5)
                        people.append((CROWD, "dot", f"灰＝{p['who']}" + (f"（{p['note']}）" if p.get("note") else "")))
                    else:
                        _person(dr, T, sc, p["at"][0], p["at"][1], angle(p["face"]), PALETTE[p["color"]])
                        note = p.get("note") or f"面朝{p['face']}"
                        people.append((PALETTE[p["color"]], "dot", f"{p['color']}＝{p['who']}（{note}）"))
                if b.get("camera"):
                    _camera(dr, T, sc, b["camera"], math.hypot(d["size"]["w"], d["size"]["d"]))
                    rows.append(("black", "tri", "黑三角加虚线＝机位与视野" +
                                 (f"（{b['camera']['note']}）" if b["camera"].get("note") else "")))
                base = os.path.join(P, "06_分镜", "平面图", f"{ep}_{g}")
                _save(img, base + "_站位图.png")
                _legend(base + "_站位图例.png", f"{key}｜{s['name']}（{b['state']}）｜上北下南，箭头是人物朝向",
                        people + rows + _fixed_rows(items) + _light_rows(d, b["state"], items))
                print(f"  ✓ {base}_站位图.png")
                n += 1
    print(f"渲染 {n} 张（无字图可上传；*图例.png 带文字，只给人看，不上传）")
    return 0 if n else 2


# ---------- upload ----------

def _find_key(o):
    if isinstance(o, dict):
        for k in ("newNodeKey", "nodeKey", "key", "id"):
            if isinstance(o.get(k), str) and len(o[k]) >= 8:
                return o[k]
        for v in o.values():
            k = _find_key(v)
            if k:
                return k
    if isinstance(o, list):
        for v in o:
            k = _find_key(v)
            if k:
                return k
    return ""


def cmd_upload(P, a):
    files = []
    if a.scene or not a.ep:
        for s, d in archives(P, a.scene or "all"):
            files += [(os.path.join(P, SUB, f"{st['sid']}_平面图.png"), st["sid"], d) for st in s["states"]]
    if a.ep:
        files += [(f, None, None) for f in sorted(glob.glob(
            os.path.join(P, "06_分镜", "平面图", f"EP{a.ep:02d}_G*_站位图.png")))]
    nf = os.path.join(P, "_jobs", "space_nodes.json")
    nodes = jload(nf) if os.path.isfile(nf) else {}
    lf = os.path.join(P, SUB, "_lock.json")
    lock = jload(lf) if os.path.isfile(lf) else {}
    run = lambda c: subprocess.run(c, cwd=P, capture_output=True, text=True, encoding="utf-8")
    cf = os.path.join(P, "_config.json")
    pid = (jload(cf).get("libtv_project") if os.path.isfile(cf) else None) or ""
    proj = ["-p", pid] if pid else []
    if not pid and not a.dry:
        sys.exit("_config.json 里还没有 libtv_project：先按「出图执行」第 1 步建好画布，再上传平面图")
    if not a.dry:
        r = run(["libtv", "group", "list"] + proj)
        try:
            names = {g.get("name") for g in json.loads(r.stdout).get("groups", [])}
        except Exception:
            sys.exit("libtv group list 读不出来：" + (r.stderr or r.stdout)[:300])
        if GROUP not in names:
            r = run(["libtv", "group", "create", GROUP] + proj)
            if r.returncode != 0:
                sys.exit(f"建分组「{GROUP}」失败：" + (r.stderr or r.stdout)[:300])
    bad, slot = 0, len(nodes)
    for f, sid, d in files:
        if not os.path.isfile(f):
            print(f"  ✗ 还没渲染：{f}（先跑 render）")
            bad += 1
            continue
        base = os.path.splitext(os.path.basename(f))[0]
        sha = hashlib.sha1(io.open(f, "rb").read()).hexdigest()[:12]
        old = nodes.get(base)
        if old and old.get("sha") == sha:
            print(f"  = {base} 已上传（{old['node']}）")
            continue
        ver = (old or {}).get("ver", 0) + 1
        name = base if ver == 1 else f"{base}·改{ver}"      # 画布不允许重名，旧图保留
        x = UP_X0 + slot * UP_DX
        slot += 1
        c = ["libtv", "upload", name, "-f", f, "-g", GROUP, "--x", str(x), "--y", str(UP_Y0)] + proj
        if a.dry:
            print("  [dry] " + " ".join(c))
            continue
        r = run(c)
        key = ""
        try:
            key = _find_key(json.loads(r.stdout))
        except Exception:
            pass
        if r.returncode != 0 or not key:
            print(f"  ✗ {name} 上传失败或没拿到节点 key：{(r.stderr or r.stdout)[:300]}")
            bad += 1
            continue
        nodes[base] = {"node": key, "name": name, "sha": sha, "ver": ver, "file": os.path.relpath(f, P)}
        if sid:
            lock[sid] = structure_sha(d, sid)
        jsave(nf, nodes)
        jsave(lf, lock)
        print(f"  ✓ {name} → {key}")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["list", "check", "coverage", "render", "upload"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--scene")
    ap.add_argument("--ep", type=int)
    ap.add_argument("--only")
    ap.add_argument("--text", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    if a.cmd == "render" and not (a.scene or a.ep):
        sys.exit("render 要带 --scene 或 --ep")
    sys.exit({"list": cmd_list, "check": cmd_check, "coverage": cmd_coverage, "render": cmd_render,
              "upload": cmd_upload}[a.cmd](P, a))


if __name__ == "__main__":
    main()
