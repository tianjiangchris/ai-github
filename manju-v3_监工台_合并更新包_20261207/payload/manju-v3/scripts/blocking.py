# -*- coding: utf-8 -*-
"""一镜一段导演稿（1024 真人）的「站位」小节：解析与结构核对。

写法见 references/分镜规则_1024改/references/格式规范.md「站位」：

  ## 1-1 按摩店 日 内
  ### 站位1-1A｜按摩店前厅
  结构：…（场景有空间档案就照档案抄方位）
  - 林晚｜前台台面北侧、贴台沿半步｜面朝南（门口）｜隔前台约三米｜脚踩前厅地砖｜握着一支笔
  机位001：门内西侧、前台外半步，朝东北看两人，约 50°
  ### 镜头001｜0.9秒｜特写
  ……
  ### 站位1-1B｜按摩店里间门口          ← 场内人物大位置变了才新开
  ### 镜头009｜…
  ## （接1-1）日 内 按摩店
  ### 站位1-1A｜按摩店前厅              ← 同一个码、不写文字＝沿用前面那张站位图

一个站位管到下一个「### 站位」或下一场为止。
站位里只有舞台事实：锚点（哪件布景的哪一侧、几步）、朝向（厅的方位词）、脚、持物。
画面位置、景别、前后景这些是机位量，一律走「机位NNN：位置｜看向｜视角」单独一行。
李元袖 G 组稿的站位在 liyuanxiu.parse_blocking，不走这里。
"""
import re

HEAD = re.compile(r"^###\s*站位图?\s*(\d+-\d+[A-Za-z])\s*[｜|]\s*(.*?)\s*$")
LOOSE = re.compile(r"^###\s*站位")              # 写了站位标题，但码不合格式
SHOT = re.compile(r"^#{3,4}\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒")
SCENE = re.compile(r"^##\s+(.+?)\s*$")           # 「###」不会命中：## 后必须是空白
BEAT = re.compile(r"(\d+-\d+)")
CAM = re.compile(r"^机位\s*(\d+)\s*[：:]\s*(.+)$")
SHORT_RAW = 10.0                                  # 场内第二个起的站位，管的戏（分镜秒数）短于这个只提示
# 画面词：机位量，写在站位人物行里必然和换机位打架（2026-12-03 复盘）
SCREEN = re.compile(r"画面|镜头|前景|背景|近景|中景|全景|远景|特写|左|右")


def _code(raw):
    return raw[:-1] + raw[-1].upper()


def parse(text):
    """→ {defs: {码: {code, name, text, line, beat, scene}},
          shot: {镜号: 码}, segs: [逐次出现], orphan: [没站位的镜号], problems: [(err|warn, 说明)]}
    正文到「# 审计」这类一级标题为止（片名「# 《…》」和开头的「# 第1集」不算）。"""
    lines = text.replace("\r", "").split("\n")
    shot_of, segs, problems, orphan = {}, [], [], []
    started = False
    beat = scene = None
    sidx = 0
    active = None
    collecting = None
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if started and s.startswith("# ") and not s.startswith("# 《"):
            break
        if s.startswith("#"):
            collecting = None
        m = SCENE.match(s)
        if m and not s.startswith("###"):
            started = True
            scene = m.group(1)
            b = BEAT.search(scene)
            beat = b.group(1) if b else None
            sidx += 1
            active = None
            continue
        m = HEAD.match(s)
        if m:
            started = True
            use = {"code": _code(m.group(1)), "name": m.group(2).strip(), "line": i, "beat": beat,
                   "scene": scene, "sidx": sidx, "text": [], "shots": [], "cams": {}, "raw": 0.0}
            segs.append(use)
            collecting = use
            active = use
            continue
        if LOOSE.match(s):
            problems.append(("err", f"第{i}行「{s[:30]}」站位码写错：要写成「### 站位1-1A｜地点」"
                                    "（本场场号＋一个大写字母）"))
            continue
        m = SHOT.match(s)
        if m:
            started = True
            no = int(m.group(1))
            if active is not None:
                shot_of[no] = active["code"]
                active["shots"].append(no)
                active["raw"] += float(m.group(2))
            else:
                orphan.append(no)
            continue
        if collecting is not None and s and s != "---":
            mc = CAM.match(s)
            if mc:
                no = int(mc.group(1))
                if no in collecting["cams"]:
                    problems.append(("err", f"第{i}行 机位{no:03d} 重复写了：一镜一台机位"))
                collecting["cams"][no] = mc.group(2).strip()
                continue
            collecting["text"].append(s)

    defs = {}
    for u in segs:
        u["text"] = "\n".join(u["text"]).strip()
        u["raw"] = round(u["raw"], 1)
        d = defs.get(u["code"])
        if d is None:
            if not u["text"]:
                problems.append(("err", f"第{u['line']}行 站位{u['code']} 第一次出现没写站位文字"))
            defs[u["code"]] = {k: u[k] for k in ("code", "name", "text", "line", "beat", "scene", "cams")}
            _pp = people(u["text"])
            defs[u["code"]]["people"] = _pp
            defs[u["code"]]["structure"] = structure(u["text"])
            if u["text"] and not _pp:
                problems.append(("err", f"第{u['line']}行 站位{u['code']} 没有人物行：要写成 "
                                        "「- 人物｜锚点｜朝向｜距离｜脚｜持物」，一人一行"))
            for q in _pp:
                if not q["pos"]:
                    problems.append(("err", f"第{u['line']}行 站位{u['code']} 的「{q['name']}」没写锚点"
                                            "（贴哪件布景的哪一侧、几步）"))
                elif u["cams"]:
                    for fld, lab in (("pos", "锚点"), ("face", "朝向")):
                        hit = SCREEN.search(q[fld] or "")
                        if hit:
                            problems.append(("err", f"第{u['line']}行 站位{u['code']} 的「{q['name']}」"
                                                    f"{lab}里有画面词「{hit.group(0)}」：左/右/近景是机位量，"
                                                    "站位改用东西南北，方位写进机位行"))
                if not q["foot"]:
                    problems.append(("err", f"第{u['line']}行 站位{u['code']} 的「{q['name']}」没写脚踩在哪"
                                            "（地面／台面／第几级台阶）"))
                elif re.search(r"站在.{0,4}[沿边]$|站在.{0,6}(桌|盘|台)上", q["foot"]):
                    problems.append(("err", f"第{u['line']}行 站位{u['code']} 的「{q['name']}」脚写的是"
                                            f"「{q['foot']}」，会被画成站在物件上；写成踩在地面"))
                if not q["hold"]:
                    problems.append(("warn", f"第{u['line']}行 站位{u['code']} 的「{q['name']}」没写持物"
                                             "（没有就写「无持物」）"))
            if u["cams"]:
                for no, ct in sorted(u["cams"].items()):
                    if len(FIELD_SEP.split(ct)) < 2:
                        problems.append(("warn", f"第{u['line']}行 机位{no:03d} 只写了一句："
                                                "按「位置｜看向｜视角」写，三条都要有"))
                lack = [n for n in u["shots"] if n not in u["cams"]]
                if lack:
                    problems.append(("warn", f"第{u['line']}行 站位{u['code']} 这些镜头还没写机位："
                                            + "、".join(f"镜{n:03d}" for n in lack)
                                            + "。补齐之前，这几镜出图只能沿用第一台机位"))
            elif u["shots"]:
                problems.append(("warn", f"第{u['line']}行 站位{u['code']} 没写机位行：出图时模型会自己挑机位，"
                                        "换角度必漂。按「机位NNN：位置｜看向｜视角」补"))
            if u["beat"] and u["code"][:-1] != u["beat"]:
                problems.append(("warn", f"第{u['line']}行 站位{u['code']} 的场号和本场 {u['beat']} 对不上"))
        elif u["text"]:
            problems.append(("err", f"第{u['line']}行 站位{u['code']} 重复定义（第{d['line']}行已写过）："
                                    "沿用就只写标题、不写文字；位置变了就换新字母"))
        if not u["shots"]:
            problems.append(("err", f"第{u['line']}行 站位{u['code']} 下面没有镜头"))
    if defs and orphan:
        problems.append(("err", "这些镜头前面本场没有站位（每场第一镜之前要有「### 站位…」）：镜"
                                + "、".join(f"{n:03d}" for n in orphan[:12])
                                + ("…" if len(orphan) > 12 else "")))
    for u in segs:
        first_in_scene = next(x for x in segs if x["sidx"] == u["sidx"]) is u
        if u["shots"] and not first_in_scene and u["raw"] < SHORT_RAW:
            problems.append(("warn", f"第{u['line']}行 站位{u['code']} 只管 {u['raw']:g} 秒戏："
                                     "下游会在站位交界切开视频段，这么短的位置变化写进镜头画面就行"))
    return {"defs": defs, "shot": shot_of, "segs": segs, "orphan": orphan, "problems": problems}


PEOPLE = re.compile(r"^[-*]\s*(.+)$")
FIELD_SEP = re.compile(r"[｜|]")
STRUCT = re.compile(r"^(?:结构|场面)[：:]\s*(.+)$")


def people(text):
    """站位文字 → [{name, pos, face, dist, foot, hold, raw}]，按 `- 人物｜位置｜朝向｜距离｜脚｜持物`。
    字段不足 6 段的按空补齐，并在第 0 段之外原样留 raw，供打印核对。"""
    out = []
    for ln in (text or "").split("\n"):
        s = ln.strip()
        m = PEOPLE.match(s)
        if not m:
            continue
        parts = [x.strip() for x in FIELD_SEP.split(m.group(1))]
        if len(parts) < 2:
            continue
        parts += [""] * (6 - len(parts))
        out.append({"name": parts[0], "pos": parts[1], "face": parts[2], "dist": parts[3],
                    "foot": parts[4], "hold": parts[5], "raw": s})
    return out


def structure(text):
    """站位文字里的「结构：…」一行（场面构件与位置）。没有返回空串。"""
    for ln in (text or "").split("\n"):
        m = STRUCT.match(ln.strip())
        if m:
            return m.group(1).strip()
    return ""


def has_blocking(text):
    return any(HEAD.match(ln.strip()) for ln in text.split("\n"))


def strip(lines):
    """去掉站位小节（标题＋文字，到下一个 # 标题为止）。视频节点提示词只装镜头正文，站位交给站位图。"""
    out, skip = [], False
    for ln in lines:
        s = ln.strip()
        if HEAD.match(s) or LOOSE.match(s):
            skip = True
            continue
        if skip and s.startswith("#"):
            skip = False
        if not skip:
            out.append(ln)
    return out
