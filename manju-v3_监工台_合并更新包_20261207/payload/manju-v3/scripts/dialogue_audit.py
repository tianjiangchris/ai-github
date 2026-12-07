# -*- coding: utf-8 -*-
"""④c 台词审核：漏词、错别字、错误台词的检测与最小修补。

李元袖 G 组稿（仿真人横屏）：镜号用全集顺序号，只改目标镜头那一行（「无台词。」换成
「台词（说话人）："…"」或在行尾补），组、镜号、时间轴变了就中止。

旧格式只动「声音／台词」行：
  - 漏词：把原句插进最接近的已存在镜头的声音行，不新增镜头、不改时长、不改画面。
  - 错字/错句：把引号里的错误片段替换成剧本原句，保留表演提示与其余内容。

用法：
  python dialogue_audit.py check  --project "<P>" --ep 5
  python dialogue_audit.py apply  --project "<P>" --ep 5
  python dialogue_audit.py verify --project "<P>" --ep 5
check 写 _jobs/storyboard/EP05.dialogue.json；apply 写 EP05.dialogue_audit.json。
"""
import argparse
import io
import json
import os
import re
import sys
from difflib import SequenceMatcher

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storyboard as SB  # noqa: E402
from check_prompts import norm  # noqa: E402

SHOT = re.compile(r"^###\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒", re.M)
VOICE = re.compile(r"^(声音|台词)[：:]\s*(.*)$")
CURLY = re.compile(r"“([^”]{2,})”")
CORNER = re.compile(r"「([^」]{2,})」")


def quotes(text):
    # 同一行里两个角色可能一个用「」一个用“”，按出现顺序成对扫，不能只取一种
    # 表演提示里的「」强调会先被括号剥掉（调用方负责），这里只处理台词引号
    t = NOPAREN.sub("", text or "")
    out, i = [], 0
    while i < len(t):
        c = t[i]
        if c in "“「\"":
            close = {"“": "”", "「": "」", "\"": "\""}[c]
            j = t.find(close, i + 1)
            if j < 0:
                break
            out.append(t[i + 1:j])
            i = j + 1
        else:
            i += 1
    # 表演提示常用「」强调本句里的某个词（「元阳」「露水」「七日」），这些不是台词。
    # 判定：同一行的引号若被另一条引号整条包含，就是强调词，剔掉；两条独立台词不会互相包含。
    # 2026-11-30 修：强调词混进台词流会打断拆句的连续性，让封存自检把拆句判成漏句。
    keep = []
    for q in out:
        nq = norm(NOPAREN.sub("", q))
        if not nq:
            continue
        if any(nq != norm(NOPAREN.sub("", o)) and nq in norm(NOPAREN.sub("", o)) for o in out):
            continue
        keep.append(q)
    return keep


def body_only(s):
    """导演稿正文：到片名标题之后的第一个一级标题（# 审计 / # 后台台账 …，skill 自定）为止。"""
    m = re.search(r"^# (?!《|第\s*[0-9一二三四五六七八九十百]+\s*集)", s[1:], re.M)
    return s[:m.start() + 1] if m else s
SPEAK = re.compile(r"^([^\s：:]{1,12})(?:（[^）]*）)?[：:](.+)$")
NOPAREN = re.compile(r"（[^）]*）|\([^)]*\)")
SOUND = ("音效", "环境", "字幕", "人名", "画面", "场景", "人物", "旁白提示")


def jload(p):
    return json.load(io.open(p, encoding="utf-8"))


def jsave(p, d):
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def chars(P):
    d = jload(os.path.join(P, "01_总表", "assets.json"))
    out = set()
    for a in d["assets"]:
        if a["type"] == "char":
            out.add(a["name"])
            out.update(a.get("aliases") or [])
    return out


def ep_lines(P, ep):
    lines = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read().split("\n")
    h = SB.ep_heading(lines, ep)
    if not h:
        return []
    start = next(i for i, x in enumerate(lines) if x.strip() == h)
    nxt = re.compile(r"^\s*第\s*[0-9一二三四五六七八九十百]+\s*集")
    for j in range(start + 1, len(lines)):
        if nxt.match(lines[j]):
            return lines[start:j]
    return lines[start:]


def speakers(P, ep):
    names = chars(P)
    out = []
    for raw in ep_lines(P, ep):
        s = raw.strip()
        if not s or s.startswith(("▲", "第", "【")):
            continue
        m = SPEAK.match(s)
        if not m:
            continue
        who = NOPAREN.sub("", m.group(1)).replace("VO", "").replace("OS", "").replace("同期", "").strip()
        if any(k in who for k in SOUND) or not who:
            continue
        q = NOPAREN.sub("", m.group(2)).strip()
        # 音效描述常写成「闷雷滚滚的轰鸣声。」，没有语气标点；不算台词
        if q.endswith("声。") and not any(k in q for k in "？！…”"):
            continue
        if len(norm(q)) >= 4:
            out.append({"speaker": who, "text": q, "raw": s,
                        "in_table": any(n and n in who for n in names)})
    return out


def parse_shots(md):
    s = io.open(md, encoding="utf-8").read()
    return s, list(SHOT.finditer(s))


def shot_blocks(s, ms):
    out = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(s)
        block = s[m.end():end]
        vm = None
        for lm in re.finditer(r"^(声音|台词)[：:].*$", block, re.M):
            vm = lm
        out.append({"no": int(m.group(1)), "dur": float(m.group(2)), "block": block,
                    "voice": vm.group(0) if vm else None, "start": m.end(), "end": end})
    return out


def _ly():
    import liyuanxiu as LY
    return LY


def _BK():
    import blocking as BK
    return BK


def g_blocks(s):
    """李元袖 G 组稿：一镜一块，no 用全集顺序号 seq。
    voice 由解析出的台词重组成「台词：“…”“…”」，quotes() 照常可用；who 是整行镜头文字（找说话人用）。"""
    LY = _ly()
    doc = LY.parse(s)
    out = []
    for g in doc["groups"]:
        for sh in g["shots"]:
            v = "台词：" + "".join("“%s”" % d["text"] for d in sh["dialogue"]) if sh["dialogue"] else None
            out.append({"no": sh["seq"], "dur": sh["sec"], "block": sh["text"], "voice": v,
                        "who": sh["text"], "line": sh["line"], "g": g["g"], "n": sh["n"]})
    return out


def blocks_of(s):
    """两种稿都返回 (正文, 逐镜块)。"""
    if _ly().is_liyuanxiu(s):
        return s, g_blocks(s)
    s = body_only(s)          # 审计表里的台词原句不算声音行
    # 站位小节不是台词也不是正文：剔掉再切块，免得站位里的引号被当成发声（2026-12-03）
    s = "\n".join(_BK().strip(s.split("\n")))
    return s, shot_blocks(s, list(SHOT.finditer(s)))


def g_timeline(s):
    LY = _ly()
    return [(g["g"], sh["n"], sh["start"], sh["end"]) for g in LY.parse(s)["groups"] for sh in g["shots"]]


def g_insert(line, speaker, text):
    """G 稿漏词：写进目标镜头那一行。原行写「无台词。」就换掉它，否则接在行尾。"""
    add = "台词（%s）：\"%s\"" % (speaker, text)
    if add in line:
        return line
    for mark in ("无台词。", "无台词"):
        if mark in line:
            return line.replace(mark, add + ("。" if mark.endswith("。") else ""), 1)
    return line.rstrip() + " " + add


def best_script_line(q, lines):
    nq = norm(NOPAREN.sub("", q))
    best, score = None, 0
    for x in lines:
        r = SequenceMatcher(None, nq, norm(x["text"])).ratio()
        if r > score:
            best, score = x, r
    return best, score


def check(P, ep):
    md = os.path.join(P, "06_分镜", "EP%02d.md" % ep)
    if not os.path.isfile(md):
        sys.exit("没有 " + md)
    s, blocks = blocks_of(io.open(md, encoding="utf-8").read())
    lines = speakers(P, ep)
    dn = norm(NOPAREN.sub("", s))
    # 一句台词可能被拆到两个镜头各说半句：把所有引号按顺序拼起来判覆盖，拆句不算漏
    allq = "".join(norm(NOPAREN.sub("", q)) for b in blocks for q in quotes(b["voice"] or ""))
    issues = []

    # 找每个剧本台词落在哪个镜头
    hit_shot = {}
    for i, x in enumerate(lines):
        for b in blocks:
            if norm(x["text"]) in norm(NOPAREN.sub("", b["block"])):
                hit_shot[i] = b["no"]
                break
    for i, x in enumerate(lines):
        if i in hit_shot or norm(x["text"]) in allq:
            continue
        # 先看同一个说话人后面是不是已经说了半句：有就补全，不在前段新插，避免同句说两遍
        cand = None
        nt = norm(x["text"])
        for b in blocks:
            if not b["voice"] or x["speaker"] not in (b.get("who") or b["voice"]):
                continue
            for q in quotes(b["voice"]):
                nq = norm(NOPAREN.sub("", q))
                if len(nq) >= 6 and (nt.startswith(nq) or SequenceMatcher(None, nq, nt).ratio() >= 0.75):
                    cand = (b["no"], q)
                    break
            if cand:
                break
        if cand:
            issues.append({"kind": "replace", "shot": cand[0], "old": cand[1],
                           "new": x["text"], "score": 1.0, "speaker": x["speaker"],
                           "note": "后段已有半句，补全"})
            continue
        prev = next((hit_shot[j] for j in range(i - 1, -1, -1) if j in hit_shot), None)
        nxt = next((hit_shot[j] for j in range(i + 1, len(lines)) if j in hit_shot), None)
        target = prev or nxt
        issues.append({"kind": "missing", "speaker": x["speaker"], "text": x["text"],
                       "target_shot": target, "prev": prev, "next": nxt})

    # 引号里与剧本对不上的，按最接近的原句提出替换
    for b in blocks:
        if not b["voice"]:
            continue
        for q in quotes(b["voice"]):
            if norm(NOPAREN.sub("", q)) in dn:
                continue
            best, score = best_script_line(q, lines)
            # 整句已被前后几条引号拼起来覆盖，说明这是拆句，不是错句
            if best and norm(NOPAREN.sub("", best["text"])) in allq:
                continue
            if best and score >= 0.55:
                issues.append({"kind": "replace", "shot": b["no"], "old": q,
                               "new": best["text"], "score": round(score, 2),
                               "speaker": best["speaker"]})
    d = {"ep": ep, "file": md.replace("\\", "/"), "issues": issues,
         "script_lines": len(lines), "shots": len(blocks)}
    out = os.path.join(P, "_jobs", "storyboard", "EP%02d.dialogue.json" % ep)
    jsave(out, d)
    print("EP%02d 剧本台词 %d 条，命中 %d，问题 %d（漏 %d / 替换 %d）→ %s" %
          (ep, len(lines), len(hit_shot), len(issues),
           sum(1 for x in issues if x["kind"] == "missing"),
           sum(1 for x in issues if x["kind"] == "replace"), out))
    for x in issues[:8]:
        print("  %s 镜%s %s“%s”" % (x["kind"], x.get("target_shot") or x.get("shot"),
                                    x.get("speaker", ""), (x.get("text") or x.get("new", ""))[:36]))


def insert_voice(line, speaker, text):
    add = "%s同期：“%s”" % (speaker, text)
    if add in line:
        return line
    for mark in ("同期声还有", "只保留同期", "只保留对白"):
        if mark in line:
            return line.replace(mark, add + mark, 1)
    if line.endswith("。"):
        return line[:-1] + add + "。"
    return line + add


def apply_g(P, ep, md, rep):
    """G 稿：只改目标镜头那一行（行号由解析给出），组、镜号、时间轴不许变。"""
    s = io.open(md, encoding="utf-8").read()
    before = g_timeline(s)
    log = []
    for it in rep["issues"]:
        blocks = {b["no"]: b for b in g_blocks(s)}
        lines = s.split("\n")
        if it["kind"] == "replace":
            b = blocks.get(it.get("shot"))
            if b and it["old"] in lines[b["line"] - 1]:
                lines[b["line"] - 1] = lines[b["line"] - 1].replace(it["old"], it["new"], 1)
                log.append({"kind": "replace", "shot": it["shot"], "group": b["g"], "before": it["old"],
                            "after": it["new"]})
        elif it["kind"] == "missing" and it.get("target_shot"):
            b = blocks.get(it["target_shot"])
            if not b:
                continue
            old = lines[b["line"] - 1]
            new = g_insert(old, it["speaker"], it["text"])
            if new == old:
                continue
            lines[b["line"] - 1] = new
            log.append({"kind": "insert", "shot": it["target_shot"], "group": b["g"], "before": old, "after": new})
        s = "\n".join(lines)
    if g_timeline(s) != before:
        sys.exit("⛔ 修补改变了组、镜号或时间轴，已中止。EP%02d.md 未写入" % ep)
    return s, log


def apply(P, ep):
    md = os.path.join(P, "06_分镜", "EP%02d.md" % ep)
    rep = jload(os.path.join(P, "_jobs", "storyboard", "EP%02d.dialogue.json" % ep))
    if _ly().is_liyuanxiu(io.open(md, encoding="utf-8").read()):
        s, log = apply_g(P, ep, md, rep)
        io.open(md, "w", encoding="utf-8", newline="\n").write(s)
        return _apply_done(P, ep, rep, log)
    s, ms = parse_shots(md)
    before = [(m.group(1), m.group(2)) for m in ms]
    log = []
    for it in rep["issues"]:
        if it["kind"] == "replace":
            old, new = it["old"], it["new"]
            ms0 = list(SHOT.finditer(s))
            seg0 = None
            for j, m0 in enumerate(ms0):
                if int(m0.group(1)) == it.get("shot"):
                    e0 = ms0[j + 1].start() if j + 1 < len(ms0) else len(s)
                    seg0 = (m0.end(), e0)
                    break
            if seg0 and old in s[seg0[0]:seg0[1]]:
                part = s[seg0[0]:seg0[1]].replace(old, new, 1)
                s = s[:seg0[0]] + part + s[seg0[1]:]
                log.append({"kind": "replace", "shot": it["shot"], "before": old, "after": new})
            elif old in s:
                s = s.replace(old, new, 1)
                log.append({"kind": "replace_global", "shot": it.get("shot"), "before": old, "after": new})
        elif it["kind"] == "missing" and it.get("target_shot"):
            # 在目标镜头的块里找声音行
            ms2 = list(SHOT.finditer(s))
            blk = None
            for i, m in enumerate(ms2):
                if int(m.group(1)) == it["target_shot"]:
                    end = ms2[i + 1].start() if i + 1 < len(ms2) else len(s)
                    blk = (m.end(), end)
                    break
            if not blk:
                continue
            seg = s[blk[0]:blk[1]]
            vm = list(re.finditer(r"^(声音|台词)[：:].*(?:\n|$)", seg, re.M))
            if vm:
                line = vm[-1].group(0).rstrip("\n")
                newline = insert_voice(line, it["speaker"], it["text"])
                if newline == line:
                    continue
                seg2 = seg.replace(line, newline, 1)
                s = s[:blk[0]] + seg2 + s[blk[1]:]
                log.append({"kind": "insert", "shot": it["target_shot"],
                            "before": line, "after": newline})
            else:
                # 没有声音行：在画面行后补一行，仍不新增镜头
                pm = re.search(r"^画面[：:].*$", seg, re.M)
                if pm:
                    pos = blk[0] + pm.end()
                    s = s[:pos] + "\n\n声音：" + it["speaker"] + "同期：“" + it["text"] + "”" + s[pos:]
                    log.append({"kind": "insert_line", "shot": it["target_shot"],
                                "before": "", "after": "声音：" + it["speaker"] + "同期：“" + it["text"] + "”"})
    after = [(m.group(1), m.group(2)) for m in SHOT.finditer(s)]
    if before != after:
        sys.exit("⛔ 修补改变了镜头号或时长，已中止。请回滚 EP%02d.md" % ep)
    io.open(md, "w", encoding="utf-8", newline="\n").write(s)
    return _apply_done(P, ep, rep, log)


def _apply_done(P, ep, rep, log):
    # 标记已处理，seal 会检查还有没有未解决的漏词
    for it in rep["issues"]:
        if it["kind"] == "missing" and it.get("target_shot"):
            it["resolved"] = True
        elif it["kind"] == "replace":
            it["resolved"] = True
    jsave(os.path.join(P, "_jobs", "storyboard", "EP%02d.dialogue.json" % ep), rep)
    # 追加而不是覆盖：重跑 apply 时不能把上一次的修改记录冲掉
    ap = os.path.join(P, "_jobs", "storyboard", "EP%02d.dialogue_audit.json" % ep)
    prev = []
    if os.path.isfile(ap):
        try:
            prev = jload(ap).get("edits") or []
        except Exception:
            prev = []
    jsave(ap, {"ep": ep, "edits": prev + log})
    print("EP%02d 已修 %d 处；镜头数/时长未变" % (ep, len(log)))
    for x in log:
        print("  %s 镜%s" % (x["kind"], x["shot"]))


def verify(P, ep):
    md = os.path.join(P, "06_分镜", "EP%02d.md" % ep)
    s, blocks = blocks_of(io.open(md, encoding="utf-8").read())
    lines = speakers(P, ep)
    allq = "".join(norm(NOPAREN.sub("", q)) for b in blocks for q in quotes(b["voice"] or ""))
    miss = [x["text"] for x in lines if norm(x["text"]) not in allq]
    print("EP%02d 镜 %d，剧本台词 %d，仍漏 %d" % (ep, len(blocks), len(lines), len(miss)))
    for x in miss[:5]:
        print("  ✗ " + x[:36])
    return 0 if not miss else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "apply", "verify"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", type=int, required=True)
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    return {"check": check, "apply": apply, "verify": verify}[a.cmd](P, a.ep)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
