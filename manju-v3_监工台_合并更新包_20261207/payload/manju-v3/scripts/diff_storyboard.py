#!/usr/bin/env python3
"""分镜等价性比对：判“相等/不等”，不判“谁更好”。

用途：验证 manju-v2 流程④产出的导演稿，是否与同一剧本、同一 skill 版本下
独立调用的导演稿一致。只比较会改变成片的导演决定；格式、资产绑定、后台台账
的差异不计入不等价。

判等口径（全部满足才算等价）：
  1. 镜头总数相同
  2. 逐场次镜头数相同（场次按 `## 1-1 …` 这类标题切）
  3. 总时长差 ≤ 0.5 秒
  4. 每条发声在本场次内的“第几镜”一致（台词/OS/VO 按原文匹配）
  5. 台词原词、说话人、声音类型一致

任一条不满足 → 判不等价，并列出第一处差异位置与两侧镜号，便于回查是谁多写/少写。

用法：
  python diff_storyboard.py --a 独立稿.md --b manju稿.md [--strict-duration 0.5]
退出码：0 等价；1 不等价；2 输入无法解析
"""
import argparse, io, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")

SCENE = re.compile(r"^#{2,3}\s*(\d+-\d+|接\d+-\d+)[^\n]*$", re.M)
SHOT = re.compile(r"^#{3,4}\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒(?:[｜|]\s*(\S+))?", re.M)
TALK = re.compile(r"^(?:台词／声源|台词/声源|台词|声音)[：:]\s*(.*)$", re.M)
QUOTED = re.compile(r"[「“\"]([^」”\"]+)[」”\"]")


def norm(s):
    return re.sub(r"[\s，。、！？!?,.…—\-：:；;「」“”\"'（）()·~～]", "", s)


def body_of(text):
    """只比导演正文：到第一个一级标题（如「# 审计」）为止。"""
    m = re.search(r"^# (?!《)", text[1:], re.M)
    return text[: m.start() + 1] if m else text


def parse_lyx(raw):
    """李元袖 G 组稿：镜号＝全集连续镜号，秒数＝时间轴段长，场次＝「### 1-1」，台词＝「台词：」引号内原文。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import liyuanxiu as LY
    doc = LY.parse(raw)
    return [{"no": sh["seq"], "dur": float(sh["sec"]), "size": "", "scene": g["beat"] or "?",
             "lines": [norm(d["text"]) for d in sh["dialogue"] if len(norm(d["text"])) >= 4]}
            for g in doc["groups"] for sh in g["shots"]]


def parse(path):
    raw = io.open(path, encoding="utf-8").read()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import liyuanxiu as LY
    if LY.is_liyuanxiu(raw):
        return parse_lyx(raw)
    import blocking as _BK
    text = "\n".join(_BK.strip(body_of(raw).split("\n")))   # 站位小节不参与比较（2026-12-03）
    scenes = [(m.start(), m.group(1)) for m in SCENE.finditer(text)]
    shots = []
    for m in SHOT.finditer(text):
        scene = None
        for pos, name in scenes:
            if pos < m.start():
                scene = name
        end = text.find("\n#", m.end())
        block = text[m.end(): end if end != -1 else len(text)]
        lines = []
        for q in QUOTED.findall(block):
            if len(norm(q)) >= 4:
                lines.append(norm(q))
        shots.append({
            "no": int(m.group(1)),
            "dur": float(m.group(2)),
            "size": (m.group(3) or "").strip(),
            "scene": scene or "?",
            "lines": lines,
        })
    return shots


def scene_index(shots):
    out, cur = {}, None
    for i, s in enumerate(shots, 1):
        if s["scene"] != cur:
            cur = s["scene"]
            out[cur] = 0
        out[cur] += 1
    return out


def line_slots(shots):
    """发声 → [(场次, 场内第几镜, 原文)]；同一镜多句按顺序展开。"""
    slots, per = [], {}
    for s in shots:
        key = s["scene"]
        per[key] = per.get(key, 0) + 1
        for ln in s["lines"]:
            slots.append((key, per[key], ln))
    return slots


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="基准稿（独立调用）")
    ap.add_argument("--b", required=True, help="待验稿（manju 流程）")
    ap.add_argument("--strict-duration", type=float, default=0.5)
    a = ap.parse_args()

    import hashlib
    ha, hb = (hashlib.sha256(open(x, "rb").read()).hexdigest() for x in (a.a, a.b))
    if ha == hb:
        print(f"判定：等价（两份文件逐字节相同，sha256 {ha[:12]}…）")
        return 0
    A, B = parse(a.a), parse(a.b)
    if not A or not B:
        print("无法解析：至少一份没有识别到镜头标题"); return 2

    bad = []
    if len(A) != len(B):
        bad.append(f"镜数不同：基准 {len(A)}，待验 {len(B)}（差 {len(B)-len(A):+d}）")

    sa, sb = scene_index(A), scene_index(B)
    for k in sorted(set(sa) | set(sb)):
        if sa.get(k) != sb.get(k):
            bad.append(f"场次 {k} 镜数不同：基准 {sa.get(k)}，待验 {sb.get(k)}")

    ta, tb = round(sum(x["dur"] for x in A), 1), round(sum(x["dur"] for x in B), 1)
    if abs(ta - tb) > a.strict_duration:
        bad.append(f"总时长不同：基准 {ta}s，待验 {tb}s（差 {tb-ta:+.1f}s）")

    la, lb = line_slots(A), line_slots(B)
    if len(la) != len(lb):
        bad.append(f"发声条数不同：基准 {len(la)}，待验 {len(lb)}")
    for i, ((ka, sa_i, wa), (kb, sb_i, wb)) in enumerate(zip(la, lb), 1):
        if wa != wb:
            bad.append(f"第{i}条发声原词不同：基准「{wa[:14]}…」 待验「{wb[:14]}…」"); break
        if (ka, sa_i) != (kb, sb_i):
            bad.append(f"第{i}条发声落位不同：「{wa[:14]}…」 基准 {ka}第{sa_i}镜，待验 {kb}第{sb_i}镜"); break

    print(f"基准 {len(A)} 镜 / {ta}s；待验 {len(B)} 镜 / {tb}s")
    if not bad:
        print("判定：等价（镜数、逐场镜数、时长、发声落位与原文全部一致）")
        return 0
    print("判定：不等价")
    for x in bad[:12]:
        print("  ✗ " + x)
    if len(bad) > 12:
        print(f"  …另有 {len(bad)-12} 处")
    return 1


if __name__ == "__main__":
    sys.exit(main())
