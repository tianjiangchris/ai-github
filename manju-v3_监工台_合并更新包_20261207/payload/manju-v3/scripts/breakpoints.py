#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""④ 分镜切组预判（只读）。

读 00_剧本.txt，对每条集间接缝判 A/B/C：
  A 场次不接：下一集第一场不是上一集最后一场的同场续写（同地点、同日夜内外、无字幕时间跳跃）
  B 时空重置：地点/内外变了，或日夜变了，或有字幕时间跳跃、闪回、插叙
  C 人物组合变了：开场主要人物集合 ≠ 上一集结尾主要人物集合（A/B 级角色，C 级群演不计）

判定（见 references/34_分镜切组.md）：
  A 或 B 不满足 → no（不可切）
  A+B 满足，C 满足 → safe（安全切，组头「上一集分镜：无」）
  A+B 满足，C 不满足或未知 → cut_with_prev（可切，组头填上一集路径）

两种切组口径：
  1. --fill（默认，2026-12-05 用户令）：16 路补齐。先按断点切；若「能同时起跑的组数」
     达不到目标组数（min(并发 16, 全剧集数 // 5)），用 DP 重切到目标组数，取总损伤最小。
     强制切点的组头一律写「无」，不等上一集，与其它组同时起跑；全部集跑完后按
     references/31 的「④d 强切点接戏回修」逐条补接戏。
  2. --no-fill（旧口径）：断点优先，组头带上一集路径，组间有等待；只作接戏优先
     或排查用，生产默认不用。

用法：
  python -I -X utf8 breakpoints.py --project "$P" [--min 5] [--max 8]
      [--concurrency 16] [--fill|--no-fill] [--json] [--write]
"""
import argparse
import io
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

EP_HEAD = re.compile(r"^\s*(?:第\s*([0-9零一二三四五六七八九十百]+)\s*集|EP\s*(\d+))", re.I)
SCENE = re.compile(r"^\s*(\d+-\d+)\s+(.+?)\s+(日|夜|晨|昏|傍晚|清晨|黄昏|凌晨|深夜|午后)\s+(内|外)")
CAST = re.compile(r"^\s*出场人物[：:]\s*(.+)$")
SUBTITLE = re.compile(r"^\s*【(?:字幕|闪回|插叙)[：:]?\s*(.*?)】")
TIME_WORDS = ("后", "年", "世", "日", "闪回", "插叙")
CN = {c: i for i, c in enumerate("零一二三四五六七八九")}

# 强制切点损伤权重（2026-12-05）：数字越小越先被选作强切点。
#   0 安全切、1 可切带上一集、3 同场换人（C✓）、4 C 未知、6 同场同人（C✗）。
# 只在「重切到目标组数」时用；A+B 不满足的接缝原本不可切，强切后由 ④d 回修。
DAMAGE_SAFE = 0
DAMAGE_CUT_PREV = 1
DAMAGE_C_TRUE = 3
DAMAGE_C_UNKNOWN = 4
DAMAGE_C_FALSE = 6


def cn2int(s):
    if s.isdigit():
        return int(s)
    n, cur = 0, 0
    for ch in s:
        if ch == "百":
            n += (cur or 1) * 100
            cur = 0
        elif ch == "十":
            n += (cur or 1) * 10
            cur = 0
        else:
            cur = CN.get(ch, 0)
    return n + cur


def norm(s):
    return re.sub(r"[\s，。、·\-—－_“”「」：:（）()]", "", s or "")


def read_text(path):
    with io.open(path, encoding="utf-8") as f:
        return f.read().lstrip("\ufeff")


def load_main_map(project):
    """→ (别名→角色id, id→角色名)；没有总表返回 (None, {})。

    同一个角色的不同叫法（小母狗/母狗/迦陵）必须归到同一个 id，否则 C 会把
    「换世改名」误判成「换了人」。
    """
    path = os.path.join(project, "01_总表", "assets.json")
    if not os.path.isfile(path):
        return None, {}
    try:
        doc = json.load(io.open(path, encoding="utf-8"))
    except Exception:
        return None, {}
    mapping, labels = {}, {}
    for a in doc.get("assets") or []:
        if a.get("type") != "char":
            continue
        cid = str(a.get("id") or "")
        if not cid:
            continue
        main = str(a.get("grade") or "").upper() in ("A", "B")
        labels[cid] = a.get("name") or cid
        for n in [a.get("name")] + list(a.get("aliases") or []):
            if not n:
                continue
            mapping[norm(n)] = cid if main else "C:" + cid
    return (mapping or None), labels


def split_episodes(text):
    lines = text.split("\n")
    eps = []
    cur = None
    for ln in lines:
        m = EP_HEAD.match(ln)
        if m:
            if cur:
                eps.append(cur)
            cur = {"no": cn2int(m.group(1) or m.group(2)), "lines": []}
            continue
        if cur is not None:
            cur["lines"].append(ln)
    if cur:
        eps.append(cur)
    return eps


def parse_scene_info(lines):
    """→ [(场号, 地点, 日夜, 内外, 出场人物[], 字幕[])]"""
    scenes = []
    cur = None
    for ln in lines:
        s = ln.strip()
        m = SCENE.match(s)
        if m:
            cur = {"beat": m.group(1), "place": m.group(2).strip(), "time": m.group(3),
                   "inout": m.group(4), "chars": [], "subtitles": []}
            scenes.append(cur)
            continue
        if cur is None:
            continue
        m = CAST.match(s)
        if m:
            cur["chars"] = [x.strip() for x in re.split(r"[、，,]", m.group(1)) if x.strip()]
            continue
        m = SUBTITLE.match(s)
        if m:
            cur["subtitles"].append(m.group(1))
    return scenes


def main_set(chars, mapping):
    """出场人物 → 主要角色 id 集合。没有总表时退回原名集合。"""
    got = {norm(c) for c in chars if c}
    if mapping is None:
        return got
    out = set()
    for c in got:
        cid = mapping.get(c)
        if cid and not cid.startswith("C:"):
            out.add(cid)
    return out


def judge(prev, nxt, mapping, labels):
    """→ (A, B, C|None, decision, notes[])"""
    notes = []
    same_place = norm(prev["place"]) == norm(nxt["place"]) and prev["inout"] == nxt["inout"]
    same_time = prev["time"] == nxt["time"]
    jump = any(any(w in (t or "") for w in TIME_WORDS) for t in nxt["subtitles"])
    a = not (same_place and same_time and not jump)
    b = (not same_place) or (not same_time) or jump
    pm = main_set(prev["chars"], mapping)
    nm = main_set(nxt["chars"], mapping)
    c = None
    if pm or nm:
        c = pm != nm
    if same_place and same_time and not jump:
        notes.append("同地点、同日夜内外、无字幕跳跃：按同场续写处理；需人工确认下一集首句/第一个动作是否直接接上一镜")
    if not prev["chars"] or not nxt["chars"]:
        notes.append("缺「出场人物」行，C 未知")
    if c is not None:
        p = "、".join(labels.get(x, x) for x in sorted(pm)) or "空"
        n = "、".join(labels.get(x, x) for x in sorted(nm)) or "空"
        notes.append(f"上一集结尾主要人物 {p} → 下一集开场 {n}")
    if not a or not b:
        decision = "no"
    elif c:
        decision = "safe"
    else:
        decision = "cut_with_prev"
    return a, b, c, decision, notes


def head_path(eps, boundaries, i):
    """组头要带的上一集路径；安全切或全剧第一组返回「无」。"""
    if i == 0:
        return "无"
    if boundaries[i - 1]["decision"] == "safe":
        return "无"
    return "06_分镜/EP%02d.md" % eps[i - 1]["no"]


def plan_groups(eps, boundaries, lo, hi):
    """断点优先口径（旧）：按 lo–hi 集窗口给组，组头带上一集；boundaries[i] 是 eps[i]→eps[i+1]。"""
    n = len(eps)
    if n <= hi:
        return [{"from": 1, "to": n, "head_prev": "无", "seam": "first",
                 "forced_cut": False, "forced": False, "note": ""}]
    groups = []
    i = 0
    while i < n:
        remain = n - i
        if remain <= hi:
            groups.append({"from": i + 1, "to": n, "head_prev": head_path(eps, boundaries, i),
                           "seam": boundaries[i - 1]["decision"] if i else "first",
                           "forced_cut": False,
                           "forced": False, "note": ""})
            break
        start = i + lo - 1          # 最少 lo 集时的最后一个位置（0-based 组尾）
        end = i + hi - 1            # 最多 hi 集时的最后一个位置
        cand = list(range(min(start, n - 2), min(end, n - 2) + 1))
        pick = next((k for k in cand if boundaries[k]["decision"] == "safe"), None)
        if pick is None:
            pick = next((k for k in cand if boundaries[k]["decision"] == "cut_with_prev"), None)
        if pick is None:
            pick = min(end, n - 2)
            note = "窗口内无 A+B 断点，按组上限切开（forced，不是安全断点）"
            forced = True
        else:
            note = ""
            forced = False
        groups.append({"from": i + 1, "to": pick + 1, "head_prev": head_path(eps, boundaries, i),
                       "seam": boundaries[i - 1]["decision"] if i else "first",
                       "forced_cut": False, "forced": forced, "note": note})
        i = pick + 1
    return groups


# ---------------------------------------------------------------------------
# 2026-12-05 用户令：常规切组做不到 16 路并发时，强行切一下；全部跑完统一回修。
# ---------------------------------------------------------------------------

def seam_damage(b):
    """强制切一条接缝的损伤权重（越小越好）。"""
    dec = b.get("decision")
    if dec == "safe":
        return DAMAGE_SAFE
    if dec == "cut_with_prev":
        return DAMAGE_CUT_PREV
    c = b.get("C")
    if c is True:
        return DAMAGE_C_TRUE
    if c is None:
        return DAMAGE_C_UNKNOWN
    return DAMAGE_C_FALSE


def fill_target(n, lo, hi, concurrency):
    """目标组数：min(并发上限, 集数//lo)，且至少 ceil(集数/hi)，不超过集数。"""
    if n <= 0:
        return 0
    target = min(concurrency, max(1, n // lo))
    target = max(target, (n + hi - 1) // hi)
    return max(1, min(target, n))


def plan_groups_fill(eps, boundaries, lo, hi, concurrency):
    """16 路补齐：DP 求「组数 = target、每组 lo–hi 集（末组 1–hi）」的最小损伤切法。

    所有组头写「无」——强制切点不等上一集，与其它组同时起跑；接戏由 ④d 回修。
    无解时返回 None，由调用方退回断点口径。
    """
    n = len(eps)
    if n <= hi:
        return [{"from": 1, "to": n, "head_prev": "无", "seam": "first",
                 "forced_cut": False, "forced": False, "note": ""}]
    target = fill_target(n, lo, hi, concurrency)
    INF = 10 ** 9
    dp = [[INF] * (target + 1) for _ in range(n + 1)]
    par = [[None] * (target + 1) for _ in range(n + 1)]
    dp[0][0] = 0
    for k in range(1, n + 1):
        lo_size = 1 if k == n else lo
        for g in range(1, target + 1):
            for size in range(lo_size, hi + 1):
                j = k - size
                if j < 0:
                    break
                if j > 0 and dp[j][g - 1] >= INF:
                    continue
                cost = dp[j][g - 1] + (seam_damage(boundaries[j - 1]) if j > 0 else 0)
                if k == n and size < lo:
                    cost += (lo - size)   # 末组尽量不缩成 1–2 集，损伤相同时取更整的尾巴
                if cost < dp[k][g]:
                    dp[k][g] = cost
                    par[k][g] = (j, size)
    if dp[n][target] >= INF:
        return None
    segs = []
    k, g = n, target
    while g > 0:
        j, size = par[k][g]
        segs.append((j + 1, k))
        k, g = j, g - 1
    segs.reverse()
    groups = []
    for idx, (f, t) in enumerate(segs):
        if idx == 0:
            groups.append({"from": f, "to": t, "head_prev": "无", "seam": "first",
                           "forced_cut": False, "forced": False, "note": ""})
        else:
            dec = boundaries[f - 2]["decision"]
            fc = dec != "safe"
            groups.append({
                "from": f, "to": t, "head_prev": "无", "seam": dec,
                "forced_cut": fc, "forced": dec == "no",
                "note": ("强制切点（%s，不等上一集，跑完按 ④d 回修）" % seam_label(dec)) if fc else "",
            })
    return groups


def seam_label(dec):
    return {"safe": "安全切", "cut_with_prev": "同地点可切", "no": "同场续写"}.get(dec, str(dec))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--script")
    ap.add_argument("--min", type=int, default=5)
    ap.add_argument("--max", type=int, default=8)
    ap.add_argument("--concurrency", type=int, default=16, help="分镜段并发，默认 16")
    ap.add_argument("--fill", action=argparse.BooleanOptionalAction, default=True,
                    help="16 路补齐（默认开）：组数不够时强切到目标组数，跑完统一回修；--no-fill 用旧断点口径")
    ap.add_argument("--write", action="store_true", help="写 _jobs/storyboard/组表.json 给监工台核")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    project = os.path.abspath(a.project)
    script = a.script or os.path.join(project, "00_剧本.txt")
    if not os.path.isfile(script):
        print("✗ 缺剧本：" + script)
        return 2
    eps = split_episodes(read_text(script))
    if len(eps) < 2:
        print("✗ 只识别到 %d 集，无法判接缝" % len(eps))
        return 2
    mains, labels = load_main_map(project)
    boundaries = []
    for i in range(len(eps) - 1):
        a_scenes = parse_scene_info(eps[i]["lines"])
        b_scenes = parse_scene_info(eps[i + 1]["lines"])
        if not a_scenes or not b_scenes:
            boundaries.append({"from": eps[i]["no"], "to": eps[i + 1]["no"],
                               "A": False, "B": False, "C": None, "decision": "no",
                               "notes": ["有集没有场头，判不了"]})
            continue
        A, B, C, decision, notes = judge(a_scenes[-1], b_scenes[0], mains, labels)
        boundaries.append({"from": eps[i]["no"], "to": eps[i + 1]["no"],
                           "A": A, "B": B, "C": C, "decision": decision, "notes": notes})
    natural = plan_groups(eps, boundaries, max(1, a.min), max(a.min, a.max))
    n = len(eps)
    target = fill_target(n, max(1, a.min), max(a.min, a.max), a.concurrency)
    groups = natural
    fill_used = False
    if a.fill:
        chains = sum(1 for g in natural if g["head_prev"] == "无")
        if chains >= target and len(natural) <= target and all(g["head_prev"] == "无" for g in natural):
            groups = natural
        else:
            filled = plan_groups_fill(eps, boundaries, max(1, a.min), max(a.min, a.max), a.concurrency)
            if filled:
                groups = filled
                fill_used = True
    doc = {"project": project, "script": script, "episodes": [e["no"] for e in eps],
           "min": a.min, "max": a.max, "concurrency": a.concurrency,
           "fill": bool(fill_used), "target": target,
           "forced_count": sum(1 for g in groups if g.get("forced_cut")),
           "boundaries": boundaries, "groups": groups}
    if a.write:
        out_dir = os.path.join(project, "_jobs", "storyboard")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "组表.json")
        table = {"episodes": doc["episodes"], "min": a.min, "max": a.max,
                 "concurrency": a.concurrency,
                 "fill": bool(fill_used), "target": target,
                 "forced_count": doc["forced_count"],
                 "groups": [{"from": g["from"], "to": g["to"], "head_prev": g["head_prev"],
                             "seam": g.get("seam"), "forced_cut": bool(g.get("forced_cut"))}
                            for g in groups],
                 "source": "breakpoints.py", "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        io.open(out, "w", encoding="utf-8", newline="\n").write(
            json.dumps(table, ensure_ascii=False, indent=1) + "\n")
        print("✓ 组表已写：" + out)
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    print("接缝判定（A 场次不接 / B 时空重置 / C 人物组合变）")
    for b in boundaries:
        flag = {"safe": "安全切", "cut_with_prev": "可切·带上一集", "no": "不可切"}[b["decision"]]
        print("  EP%02d→EP%02d  A=%s B=%s C=%s  %s" %
              (b["from"], b["to"], "✓" if b["A"] else "✗", "✓" if b["B"] else "✗",
               "?" if b["C"] is None else ("✓" if b["C"] else "✗"), flag))
        for nte in b["notes"]:
            print("      · " + nte)
    print("\n切组口径：%s（目标 %d 组，每组 %d–%d 集）" %
          ("16 路补齐（2026-12-05 用户令）" if fill_used else "断点优先（未补齐）", target, a.min, a.max))
    print("候选切组%s" % ("（★=强制切点，组头不等上一集，跑完统一回修）" if fill_used else ""))
    for g in groups:
        mark = "  ★强切" if g.get("forced_cut") else ""
        note = ("  " + g["note"]) if g.get("note") else ""
        print("  EP%02d—EP%02d  组头上一集：%s%s%s" % (g["from"], g["to"], g["head_prev"], mark, note))
    forced = [(g["from"] - 1, g["from"], g.get("seam")) for g in groups if g.get("forced_cut")]
    if forced:
        print("\n强制切点 %d 条：%s" % (
            len(forced), "、".join("EP%02d→EP%02d(%s)" % (x, y, seam_label(s)) for x, y, s in forced)))
        print("跑完后按 references/31_分镜成片段.md 的「④d 强切点接戏回修」逐条补接戏，再 seam_check → seal。")
    print("\n提醒：这是预判，最终切点由主会话结合剧本上下文确认；C 不满足不等于不能切，只表示组头要带上一集。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
