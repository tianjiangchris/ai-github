#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""李元袖分镜稿（liyuanxiu-storyboard 产出）的共享解析模块。只读，不改稿。

稿件结构（样本：《裁员裁到大动脉》第二集_分镜_v0.2.md）：
  **画幅**：9:16 竖屏。          **估时**：10 组，139.5 秒，……
  ## 五、分镜                      ← 只在这一节里切组；没有这一节就扫全文
  ### 2-1 场次名                   ← 场次（剧本场号 + 场景名）
  ### G1｜标题（约10秒，3镜）       ← 组；一组 = 一条 Seedance 生成 = 一个 video 节点
  **功能**：……
  ```txt
  【生成需求】…【参考】［陈雪］［场景·…］［站位图2-A］…【场景与站位】…【人物表演】…【口音】…
  镜头1（0–3.0秒）：…… 台词："……"
  ……
  【声音】…【末态】…
  ```
围栏里的正文就是抽卡提示词，下游原样使用：本模块只切、不洗、不改字。
group["block"] 与稿件里对应行逐字相同（只去掉行尾 \\r）。

用法：
  python -I liyuanxiu.py check <稿.md>          结构自检
  python -I liyuanxiu.py dump  <稿.md> [--full]  解析结果 JSON（--full 带围栏原文）
退出码：0 通过；1 有错误；2 文件缺失或不是李元袖格式
"""
import argparse
import io
import json
import re
import sys

GROUP_MAX_SEC = 28.0    # skill 硬规则：单条按 28 秒以内写
MODEL_MAX_SEC = 30.0    # Seedance 2.5 duration 上限
TOL = 0.05              # 秒数比较容差

SECTION = re.compile(r"^##\s+(.*?)\s*$")            # 「###」不会命中：## 后必须是空白
SCENE = re.compile(r"^###\s*(\d+-\d+)\s+(.+?)\s*$")
GROUP = re.compile(r"^###\s*G(\d+)\s*[｜|]\s*(.*?)\s*$")
GROUP_TAIL = re.compile(r"[（(]\s*约?\s*([\d.]+)\s*秒\s*(?:[，,、]\s*(\d+)\s*镜)?\s*[）)]\s*$")
FUNC = re.compile(r"^\*\*功能\*\*\s*[：:]\s*(.*)$")
FENCE = re.compile(r"^```")
FIELD = re.compile(r"^【([^】]+)】\s*(.*)$")
SHOT = re.compile(r"^镜头\s*(\d+)\s*[（(]\s*([\d.]+)\s*[–—\-~～至到]\s*([\d.]+)\s*秒?\s*[）)]\s*[：:]\s*(.*)$")
REF = re.compile(r"［([^］]+)］")
LINE_TAG = re.compile(r"台词\s*(?:[（(]([^）)]*)[）)])?\s*[：:]\s*")
QUOTE_CLOSE = {"\"": "\"", "“": "”", "「": "」", "『": "』"}
META_TITLE = re.compile(r"^#\s+(.+?)\s*$")
META_RATIO = re.compile(r"^\*\*画幅\*\*\s*[：:].*?(\d+)\s*[:：]\s*(\d+)")
META_EST = re.compile(r"^\*\*估时\*\*\s*[：:]\s*(?:(\d+)\s*组)?\D*?([\d.]+)\s*秒")

REQUIRED_FIELDS = ("生成需求", "参考", "末态")


def ref_kind(name):
    """［陈雪］→人物；［场景·…］→场景；［道具·…］→道具；［群演·…］→群演；［站位图2-A］→站位图。"""
    if name.startswith("站位图"):
        return "站位图"
    if "·" in name:
        return name.split("·", 1)[0]
    return "人物"


def dialogue(text):
    """从一段镜头正文里取台词：台词："…"／台词（她的画外）："…"。
    返回 [{"text", "note", "offscreen"}]，按出现顺序。承接行里引用别人的话（“算一个”）不算台词。"""
    out = []
    for m in LINE_TAG.finditer(text or ""):
        i = m.end()
        if i >= len(text) or text[i] not in QUOTE_CLOSE:
            continue
        j = text.find(QUOTE_CLOSE[text[i]], i + 1)
        if j < 0:
            continue
        note = (m.group(1) or "").strip()
        out.append({"text": text[i + 1:j], "note": note, "offscreen": "画外" in note})
    return out


def _scope(lines):
    """分镜正文的行号范围 [a, b)：「## …分镜」那一节；找不到就全文。"""
    a = None
    for i, ln in enumerate(lines):
        m = SECTION.match(ln)
        if not m:
            continue
        if a is None and "分镜" in m.group(1):
            a = i + 1
        elif a is not None:
            return a, i
    return (a, len(lines)) if a is not None else (0, len(lines))


BLOCK_HEAD = re.compile(r"^###\s*(\d+-[A-Za-z0-9]+)\s*[｜|]\s*(.*?)\s*$")
BLOCK_GROUPS = re.compile(r"[（(]\s*(G[\dG\s,，、–—\-~～至]+)\s*[）)]\s*$")


def parse_blocking(text):
    """「## …站位」一节 → {编号: {code, name, groups[G01…], text, line}}。
    ### 2-A｜办公区外走廊（G1–G3） 后面到下一个 ### / ## 之前的段落就是站位文字（原样，不洗）。"""
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    out, cur, inside = {}, None, False
    for i, ln in enumerate(lines):
        s = ln.strip()
        m = SECTION.match(s)
        if m:
            inside = "站位" in m.group(1)
            cur = None
            continue
        if not inside:
            continue
        m = BLOCK_HEAD.match(s)
        if m:
            rest = m.group(2)
            t = BLOCK_GROUPS.search(rest)
            gs = []
            if t:
                for x, y in re.findall(r"G(\d+)(?:\s*[–—\-~～至]\s*G?(\d+))?", t.group(1)):
                    a = int(x)
                    b = int(y) if y else a
                    gs += [f"G{k:02d}" for k in range(a, b + 1)]
            cur = {"code": m.group(1), "name": rest[:t.start()].strip() if t else rest,
                   "groups": gs, "text": [], "line": i + 1}
            out[cur["code"]] = cur
            continue
        if s.startswith("#"):
            cur = None
            continue
        if cur is not None and s != "---":
            cur["text"].append(ln)
    for v in out.values():
        v["text"] = "\n".join(v["text"]).strip()
    return out


def _parse_block(g, blines, first_no, problems):
    fields, shots, last = {}, [], None
    for k, ln in enumerate(blines):
        no = first_no + k
        s = ln.strip()
        if not s:
            continue
        m = SHOT.match(s)
        if m:
            shot = {"n": int(m.group(1)), "start": float(m.group(2)), "end": float(m.group(3)),
                    "text": m.group(4), "line": no}
            shots.append(shot)
            last = ("shot", shot)
            continue
        m = FIELD.match(s)
        if m:
            key = m.group(1).strip()
            if key in fields:
                problems.append(("err", f"{g['g']} 第{no}行 【{key}】重复出现"))
                fields[key] += "\n" + m.group(2)
            else:
                fields[key] = m.group(2)
            last = ("field", key)
            continue
        # 续行：接到上一个字段或镜头后面
        if last and last[0] == "shot":
            last[1]["text"] += "\n" + s
        elif last and last[0] == "field":
            fields[last[1]] += "\n" + s
        else:
            problems.append(("warn", f"{g['g']} 第{no}行 围栏开头的行既不是【字段】也不是镜头：{s[:30]}"))
    for sh in shots:
        sh["sec"] = round(sh["end"] - sh["start"], 3)
        sh["dialogue"] = dialogue(sh["text"])
    g["fields"] = fields
    g["shots"] = shots
    g["refs"] = [{"name": n, "kind": ref_kind(n)} for n in REF.findall(fields.get("参考", ""))]
    g["seconds"] = shots[-1]["end"] if shots else 0.0


def parse(text):
    """解析整份稿件。返回 dict：
      title, ratio, est_groups, est_seconds,
      scenes: [{beat, name, line}],
      groups: [{g, n, title, beat, scene, line, function, declared_seconds, declared_shots,
                block, block_lines(首末行号), fields{}, refs[{name,kind}], seconds,
                shots[{n, seq, start, end, sec, text, line, dialogue[]}]}],
      problems: [(级别, 说明)]   ← 解析阶段发现的问题；结构核对用 check()
    行号一律从 1 起，对应原文件。"""
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    doc = {"title": "", "ratio": "", "est_groups": None, "est_seconds": None,
           "scenes": [], "groups": [], "problems": []}
    for ln in lines:
        s = ln.strip()
        if not doc["title"]:
            m = META_TITLE.match(s)
            if m:
                doc["title"] = m.group(1)
        m = META_RATIO.match(s)
        if m and not doc["ratio"]:
            doc["ratio"] = f"{m.group(1)}:{m.group(2)}"
        m = META_EST.match(s)
        if m and doc["est_seconds"] is None:
            doc["est_groups"] = int(m.group(1)) if m.group(1) else None
            doc["est_seconds"] = float(m.group(2))

    a, b = _scope(lines)
    scene, g, fence = None, None, None
    for i in range(a, b):
        no, ln = i + 1, lines[i]
        s = ln.strip()
        if fence is not None:
            if FENCE.match(s):
                if g is None:
                    pass                                   # 组外的围栏：不是提示词，忽略
                elif g.get("block") is not None:
                    doc["problems"].append(("err", f"{g['g']} 有两个以上围栏（第{fence[0]}行起）：一组只能一条提示词"))
                else:
                    g["block"] = "\n".join(fence[1])
                    g["block_lines"] = [fence[0] + 1, no - 1]
                    _parse_block(g, fence[1], fence[0] + 1, doc["problems"])
                fence = None
            else:
                fence[1].append(ln)
            continue
        if FENCE.match(s):
            fence = (no, [])
            continue
        m = SCENE.match(s)
        if m:
            scene = {"beat": m.group(1), "name": m.group(2), "line": no}
            doc["scenes"].append(scene)
            continue
        m = GROUP.match(s)
        if m:
            rest = m.group(2)
            t = GROUP_TAIL.search(rest)
            g = {"g": f"G{int(m.group(1)):02d}", "n": int(m.group(1)),
                 "title": rest[:t.start()].strip() if t else rest,
                 "declared_seconds": float(t.group(1)) if t else None,
                 "declared_shots": int(t.group(2)) if t and t.group(2) else None,
                 "beat": scene["beat"] if scene else "", "scene": scene["name"] if scene else "",
                 "line": no, "function": "", "block": None, "block_lines": None,
                 "fields": {}, "refs": [], "shots": [], "seconds": 0.0}
            doc["groups"].append(g)
            continue
        m = FUNC.match(s)
        if m and g is not None and not g["function"]:
            g["function"] = m.group(1)
    if fence is not None:
        doc["problems"].append(("err", f"第{fence[0]}行开的围栏没有闭合"))

    seq = 0
    for g in doc["groups"]:
        for sh in g["shots"]:
            seq += 1
            sh["seq"] = seq
    doc["blocking"] = parse_blocking(text)
    return doc


def is_liyuanxiu(text):
    """有「### G数字｜」组头、且有【生成需求】围栏，才算李元袖格式。manju 旧稿（### 镜头NNN｜X秒）不算。"""
    return bool(re.search(r"^###\s*G\d+\s*[｜|]", text, re.M)) and "【生成需求】" in text


def check(doc):
    """结构核对，不看内容好坏。返回 [(级别 err/warn, 说明)]。"""
    out = list(doc["problems"])
    gs = doc["groups"]
    if not gs:
        return out + [("err", "切不出组：找不到「### G1｜标题（约N秒，M镜）」")]
    nums = [g["n"] for g in gs]
    if nums != list(range(1, len(gs) + 1)):
        out.append(("warn", f"组号不是从 G1 起连续递增：{nums}"))
    seen = set()
    for g in gs:
        k = g["g"]
        if k in seen:
            out.append(("err", f"{k} 组号重复（第{g['line']}行）"))
        seen.add(k)
        if g["block"] is None:
            out.append(("err", f"{k} 没有 ```txt 提示词围栏"))
            continue
        for f in REQUIRED_FIELDS:
            if f not in g["fields"]:
                out.append(("warn", f"{k} 缺【{f}】"))
        if not g["refs"]:
            out.append(("warn", f"{k} 【参考】里没有［…］资产名"))
        sh = g["shots"]
        if not sh:
            out.append(("err", f"{k} 围栏里切不出镜头：找不到「镜头N（a–b秒）：」"))
            continue
        if [x["n"] for x in sh] != list(range(1, len(sh) + 1)):
            out.append(("err", f"{k} 镜号不是从 1 起连续：{[x['n'] for x in sh]}"))
        if abs(sh[0]["start"]) > TOL:
            out.append(("err", f"{k} 镜头1 不从 0 秒开始（{sh[0]['start']}）"))
        for p, q in zip(sh, sh[1:]):
            if abs(p["end"] - q["start"]) > TOL:
                out.append(("err", f"{k} 镜头{p['n']} 止于 {p['end']}s，镜头{q['n']} 起于 {q['start']}s：时间轴不连续"))
        for x in sh:
            if x["sec"] <= 0:
                out.append(("err", f"{k} 镜头{x['n']} 时长 {x['sec']}s（第{x['line']}行）"))
        if g["declared_shots"] is not None and g["declared_shots"] != len(sh):
            out.append(("err", f"{k} 组头写 {g['declared_shots']} 镜，围栏里 {len(sh)} 镜"))
        if g["declared_seconds"] is not None and abs(g["declared_seconds"] - g["seconds"]) > TOL:
            out.append(("warn", f"{k} 组头写约 {g['declared_seconds']}s，时间轴到 {g['seconds']}s"))
        if g["seconds"] > MODEL_MAX_SEC + TOL:
            out.append(("err", f"{k} {g['seconds']}s 超过模型上限 {MODEL_MAX_SEC:g}s，须拆组"))
        elif g["seconds"] > GROUP_MAX_SEC + TOL:
            out.append(("warn", f"{k} {g['seconds']}s 超过 skill 约定的 {GROUP_MAX_SEC:g}s"))
    total = round(sum(g["seconds"] for g in gs), 3)
    bl = doc.get("blocking") or {}
    for g in gs:
        for r in g["refs"]:
            if r["kind"] != "站位图":
                continue
            code = re.sub(r"^站位图\s*", "", r["name"]).strip()
            if code not in bl:
                out.append(("warn", f"{g['g']} 引用［{r['name']}］，「## 三、站位」里没有 ### {code}｜… 这一小节，p4s 出不了这张图"))
            elif not bl[code]["text"]:
                out.append(("warn", f"站位 {code} 小节没有文字，p4s 出不了这张图"))
    if doc["est_groups"] is not None and doc["est_groups"] != len(gs):
        out.append(("warn", f"头部估时写 {doc['est_groups']} 组，实际 {len(gs)} 组"))
    if doc["est_seconds"] is not None and abs(doc["est_seconds"] - total) > TOL:
        out.append(("warn", f"头部估时写 {doc['est_seconds']}s，各组合计 {total}s"))
    return out


def all_dialogue(doc):
    """全集台词，按出现顺序：[{g, seq, n, line, text, note, offscreen}]。"""
    return [dict(d, g=g["g"], seq=sh["seq"], n=sh["n"], line=sh["line"])
            for g in doc["groups"] for sh in g["shots"] for d in sh["dialogue"]]


def load(path):
    return parse(io.open(path, encoding="utf-8").read())


def _summary(doc):
    shots = sum(len(g["shots"]) for g in doc["groups"])
    total = round(sum(g["seconds"] for g in doc["groups"]), 3)
    print(f"{doc['title']}\n画幅 {doc['ratio'] or '?'}；{len(doc['groups'])} 组 / {shots} 镜 / {total:g}s；"
          f"场次 {'、'.join(s['beat'] for s in doc['scenes']) or '无'}")
    for g in doc["groups"]:
        kinds = {}
        for r in g["refs"]:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        nd = sum(len(s["dialogue"]) for s in g["shots"])
        seq = f"{g['shots'][0]['seq']:03d}—{g['shots'][-1]['seq']:03d}" if g["shots"] else "—"
        print(f"  {g['g']}  {g['beat'] or '?':<5} {len(g['shots']):>2}镜 {g['seconds']:>5g}s  原镜 {seq}  "
              f"参考 {'/'.join(f'{k}{v}' for k, v in kinds.items()) or '无'}  台词 {nd}  {g['title']}")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("md")
    d = sub.add_parser("dump"); d.add_argument("md"); d.add_argument("--full", action="store_true")
    a = ap.parse_args()
    try:
        text = io.open(a.md, encoding="utf-8").read()
    except OSError as e:
        print(f"✗ 读不到 {a.md}：{e}")
        return 2
    if not is_liyuanxiu(text):
        print("✗ 不是李元袖分镜格式（没有「### G1｜」组头或【生成需求】围栏）")
        return 2
    doc = parse(text)
    if a.cmd == "dump":
        if not a.full:
            for g in doc["groups"]:
                g.pop("block", None)
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return 0
    _summary(doc)
    probs = check(doc)
    for lv, msg in probs:
        print(("  ✗ " if lv == "err" else "  ⚠ ") + msg)
    errs = sum(1 for lv, _ in probs if lv == "err")
    print(f"结构核对：{errs} 错 / {len(probs) - errs} 提示")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
