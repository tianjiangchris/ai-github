#!/usr/bin/env python3
"""流程①总表工具。

  split    把 00_剧本.txt 按集切成每 N 集一段（默认 5）→ 00_剧本分段/EP01-05.txt …（给并发子任务用）
  merge    合并子任务产出的 01_总表/parts/*.json → assets.json（同名/别名归并、同名状态归并）
           并自动编号、渲染资产总表.md、输出 合并待审.md
  renumber 主会话手工合并后重新编号（02_提示词 里已有文件时拒绝，除非 --force）
  render   由 assets.json 渲染 资产总表.md
  check    总表门禁：剧本未被替换、编号、集-幕挂接、出处逐字在剧本中（推断须带原句依据+推理）、每幕有场景

用法：python table.py <子命令> --project <剧目录> [--per 5] [--force]
"""
import argparse, glob, io, json, os, re, sys
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_prompts import check_source, norm, script_lock_error  # noqa: E402
from state_reuse import image_states, is_reused, resolve_sid, state_index, validate_reuse  # noqa: E402

PREFIX = {"char": "C", "scene": "S", "prop": "P", "other": "O"}
TYPE_CN = {"char": "角色", "scene": "场景", "prop": "道具", "other": "其他"}
CN = {c: i for i, c in enumerate("零一二三四五六七八九")}
EP_RE = re.compile(r"^\s*(?:第\s*([0-9零一二三四五六七八九十百]+)\s*集|EP\s*0*(\d+)|Episode\s*(\d+))",
                   re.I | re.M)


def cn2int(s):
    if s.isdigit():
        return int(s)
    n, cur = 0, 0
    for ch in s:
        if ch == "百":
            n += (cur or 1) * 100; cur = 0
        elif ch == "十":
            n += (cur or 1) * 10; cur = 0
        else:
            cur = CN.get(ch, 0)
    return n + cur


def jload(p):
    return json.load(io.open(p, encoding="utf-8"))


def jsave(p, d):
    json.dump(d, io.open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def beat_key(b):
    m = re.match(r"(\d+)-(\d+)", str(b))
    return (int(m.group(1)), int(m.group(2))) if m else (9999, 9999)


def first_beat(s):
    return min((beat_key(b) for b in s.get("beats") or []), default=(9999, 9999))


# ---------- split ----------
def cmd_split(P, per):
    text = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read()
    hits = [(m.start(), cn2int(next(g for g in m.groups() if g))) for m in EP_RE.finditer(text)]
    seen, eps = set(), []
    for pos, n in hits:
        if n not in seen:
            seen.add(n); eps.append((pos, n))
    out = os.path.join(P, "00_剧本分段")
    os.makedirs(out, exist_ok=True)
    for f in glob.glob(os.path.join(out, "*.txt")):
        os.remove(f)
    if len(eps) < 2:
        size = 30000
        for i in range(0, len(text), size):
            name = f"段{i // size + 1:02d}.txt"
            io.open(os.path.join(out, name), "w", encoding="utf-8").write(text[i:i + size])
        print(f"⚠ 没识别出分集标题，按 {size} 字切段，共 {(len(text) - 1) // size + 1} 段")
        return 0
    eps.sort()
    bounds = [p for p, _ in eps] + [len(text)]
    head = text[:bounds[0]]
    for i in range(0, len(eps), per):
        grp = eps[i:i + per]
        a, b = grp[0][1], grp[-1][1]
        body = text[grp[0][0]:bounds[i + len(grp)]]
        name = f"EP{a:02d}-{b:02d}.txt"
        io.open(os.path.join(out, name), "w", encoding="utf-8").write((head if i == 0 else "") + body)
        print(f"{name}  {len(body)} 字")
    print(f"共识别 {len(eps)} 集（第{eps[0][1]}–{eps[-1][1]}集）")
    return 0


# ---------- merge / renumber / render ----------
def renumber(assets):
    grade = {"A": 0, "B": 1, "C": 2}
    for a in assets:
        a["states"].sort(key=first_beat)
    out, sid_map = [], {}
    for t, pf in PREFIX.items():
        group = [a for a in assets if a["type"] == t]
        group.sort(key=lambda a: ((grade.get(a.get("grade"), 1) if t == "char" else 0),
                                  first_beat(a["states"][0]) if a["states"] else (9999, 9999)))
        for i, a in enumerate(group, 1):
            old_sids = [s.get("sid") for s in a["states"]]
            a["id"] = f"{pf}{i:03d}"
            for k, s in enumerate(a["states"], 1):
                s["sid"] = f"{a['id']}-{k}"
                if old_sids[k - 1]:
                    sid_map[old_sids[k - 1]] = s["sid"]
            out.append(a)
    for a in out:
        for s in a["states"]:
            if s.get("reuse_of") in sid_map:
                s["reuse_of"] = sid_map[s["reuse_of"]]
    return out


def cmd_merge(P):
    parts = sorted(glob.glob(os.path.join(P, "01_总表", "parts", "*.json")))
    if not parts:
        sys.exit("01_总表/parts/ 下没有子任务产出")
    beats, assets, origin = {}, [], {}
    for f in parts:
        d = jload(f)
        tag = os.path.splitext(os.path.basename(f))[0]
        for b in d.get("beats", []):
            beats.setdefault(b["beat"], b)
        for a in d.get("assets", []):
            names = {a["name"], *a.get("aliases", [])}
            hit = next((x for x in assets if x["type"] == a["type"] and
                        names & ({x["name"], *x.get("aliases", [])})), None)
            if not hit:
                hit = {"type": a["type"], "name": a["name"], "grade": a.get("grade", "B"),
                       "aliases": [], "states": []}
                assets.append(hit)
            hit["aliases"] = sorted((set(hit["aliases"]) | names) - {hit["name"]})
            g = a.get("grade") or "C"
            if g < hit.get("grade", "C"):
                hit["grade"] = g
            for s in a.get("states", []):
                same = next((y for y in hit["states"] if y["label"] == s["label"]), None)
                if same:
                    same["beats"] = sorted(set(same["beats"]) | set(s.get("beats", [])), key=beat_key)
                    if s.get("reuse_of"):
                        same["reuse_of"] = s["reuse_of"]
                    if s.get("change") and not same.get("change"):
                        same["change"] = s["change"]
                else:
                    hit["states"].append({k: s[k] for k in ("label", "beats", "source", "change", "reuse_of",
                                                            "change_auto")
                                          if k in s})
                origin.setdefault(id(hit), set()).add(tag)
    assets = renumber(assets)
    # 跨段合并会把各段的首状态变成第二个状态，change 就空了。这里补一条可追溯的兜底，
    # 只写「相对首状态：<标签>」，不编剧情；提示词子任务仍要按剧本写清楚具体变化。
    auto = 0
    for a in assets:
        for i, st in enumerate(a["states"]):
            if i > 0 and not st.get("change"):
                st["change"] = "相对首状态：" + st["label"]
                st["change_auto"] = True
                auto += 1
    d = {"beats": sorted(beats.values(), key=lambda b: beat_key(b["beat"])), "assets": assets}
    jsave(os.path.join(P, "01_总表", "assets.json"), d)
    cmd_render(P)

    lines = ["# 合并待审（主会话逐条处理后运行 table.py renumber → check）", ""]
    lines.append("## 跨分段出现的资产：检查分段交界处是否把同一状态拆成了两个")
    for a in assets:
        if len(origin.get(id(a), ())) > 1:
            lines.append(f"- {a['id']} {a['name']}：来自 {', '.join(sorted(origin[id(a)]))}；状态 " +
                         " / ".join(s['label'] for s in a['states']))
    lines += ["", "## 名字互相包含的同类资产：可能是同一个人/地点/物件"]
    for i, a in enumerate(assets):
        for b in assets[i + 1:]:
            if a["type"] == b["type"] and (a["name"] in b["name"] or b["name"] in a["name"]):
                lines.append(f"- {a['id']} {a['name']}  ↔  {b['id']} {b['name']}")
    io.open(os.path.join(P, "01_总表", "合并待审.md"), "w", encoding="utf-8").write("\n".join(lines))
    print(f"合并 {len(parts)} 份 → {len(assets)} 个资产；见 01_总表/合并待审.md")
    if auto:
        print(f"  ⚠ {auto} 个状态跨段合并后缺 change，已兜底写「相对首状态：<标签>」（change_auto=true），提示词阶段要写实")
    return 0


def cmd_renumber(P, force):
    if glob.glob(os.path.join(P, "02_提示词", "*.md")) and not force:
        sys.exit("⛔ 02_提示词 下已有文件，重新编号会让文件名与编号错位。确需重编请加 --force 并清空提示词目录")
    f = os.path.join(P, "01_总表", "assets.json")
    d = jload(f)
    d["assets"] = renumber(d["assets"])
    jsave(f, d)
    cmd_render(P)
    print("已重新编号并渲染总表")
    return 0


def cmd_render(P):
    d = jload(os.path.join(P, "01_总表", "assets.json"))
    L = ["# 资产总表", ""]
    for t, cn in TYPE_CN.items():
        group = [a for a in d["assets"] if a["type"] == t]
        if not group:
            continue
        L += [f"## {cn}（{len(group)}）", "", "| 状态编号 | 名称 | 级别 | 状态 | 出现集-幕 | 原文出处 |",
              "|---|---|---|---|---|---|"]
        for a in group:
            for s in a["states"]:
                state_label = s['label'] + (f"（复用 {s['reuse_of']}）" if s.get('reuse_of') else "")
                L.append(f"| {s['sid']} | {a['name']}{'（' + '/'.join(a['aliases']) + '）' if a.get('aliases') else ''} "
                         f"| {a.get('grade', '') if t == 'char' else ''} | {state_label} | {', '.join(s['beats'])} "
                         f"| {s.get('source', '').replace('|', '｜')} |")
        L.append("")
    route = {}
    for a in d["assets"]:
        for s in a["states"]:
            for b in s["beats"]:
                mapped = f"（复用 {s['reuse_of']}）" if s.get("reuse_of") else ""
                route.setdefault(b, []).append(f"{s['sid']} {a['name']}·{s['label']}{mapped}")
    L += ["## 集-幕路由", "", "| 集-幕 | 地点 | 时间 | 资产状态 |", "|---|---|---|---|"]
    for b in sorted(d["beats"], key=lambda x: beat_key(x["beat"])):
        L.append(f"| {b['beat']} | {b.get('place', '')} | {b.get('time', '')} | "
                 f"{'<br>'.join(route.get(b['beat'], []))} |")
    io.open(os.path.join(P, "01_总表", "资产总表.md"), "w", encoding="utf-8").write("\n".join(L))
    return 0


def cmd_check_part(P, files):
    """单份 parts 自检：提取子任务写完就地跑，不要等合并后才发现。"""
    script = norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    errs, n = [], 0
    for f in files:
        tag = os.path.splitext(os.path.basename(f))[0]
        d = jload(f)
        if not d.get("beats"):
            errs.append(f"{tag}：beats 为空")
        for a in d.get("assets", []):
            n += 1
            if a.get("type") not in PREFIX:
                errs.append(f"{tag} {a.get('name')}：type 非法")
            if not a.get("states"):
                errs.append(f"{tag} {a.get('name')}：没有状态")
            for i, st in enumerate(a.get("states", [])):
                own = f"{tag} {a.get('name')}/{st.get('label')}"
                if not st.get("beats"):
                    errs.append(f"{own}：没挂集-幕")
                for e in check_source(st.get("source", ""), script):
                    errs.append(f"{own}：{e}")
                if i > 0 and not st.get("change"):
                    errs.append(f"{own}：缺 change（相对首状态变了什么）")
    for e in errs[:40]:
        print("  ✗ " + e)
    if len(errs) > 40:
        print(f"  … 还有 {len(errs) - 40} 条")
    print(f"parts 自检：{len(files)} 份 / {n} 个资产，{len(errs)} 条错误")
    return 1 if errs else 0


def cmd_check(P):
    lock = script_lock_error(P, jload(os.path.join(P, "_config.json")))
    if lock:
        print("  ✗ " + lock)
        return 1
    d = jload(os.path.join(P, "01_总表", "assets.json"))
    script = norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    errs, warns, seen, scene_beats = [], [], set(), set()
    scene_beat_owners = {}          # beat → [状态号（场景名）]，查同 beat 多场景声明
    beats = {b["beat"] for b in d.get("beats", [])}
    if not beats:
        errs.append("beats（集-幕索引）为空")
    for e in validate_reuse(d["assets"]):
        errs.append(e)
    for a in d["assets"]:
        pf = PREFIX.get(a.get("type"))
        if not pf:
            errs.append(f"{a.get('name')} type 非法")
            continue
        if not re.fullmatch(pf + r"\d{3}", a.get("id", "")):
            errs.append(f"{a.get('name')} 主编号 {a.get('id')} 应为 {pf}+三位数")
        if not a.get("states"):
            errs.append(f"{a['name']} 没有任何状态")
        for i, s in enumerate(a.get("states", [])):
            sid = s.get("sid", "")
            if sid != f"{a['id']}-{i + 1}":
                errs.append(f"{a['name']} 第{i + 1}个状态编号应为 {a['id']}-{i + 1}，实为 {sid}")
            if sid in seen:
                errs.append(f"编号重复 {sid}")
            seen.add(sid)
            if not s.get("beats"):
                errs.append(f"{sid} 没挂任何集-幕")
            for b in s.get("beats", []):
                if b not in beats:
                    errs.append(f"{sid} 挂的 {b} 不在 beats 索引里")
                if a["type"] == "scene":
                    scene_beats.add(b)
                    scene_beat_owners.setdefault(b, []).append(f"{sid}（{a['name']}）")
            for e in check_source(s.get("source", ""), script):
                errs.append(f"{sid} {e}")
            if i > 0 and not s.get("change"):
                errs.append(f"{sid} 缺 change（相对 -1 变了什么）")
            if s.get("reuse_of") and not s.get("change"):
                errs.append(f"{sid} 标记复用时仍须记录剧情状态变化 change")
    for b in sorted(beats - scene_beats, key=beat_key):
        errs.append(f"幕 {b} 没有挂场景资产")
    # 告警（不阻断）：同一 beat 被 ≥2 个场景状态声明覆盖 —— 总表层的「一场戏落在两个地点」
    # （闪回插叙、或状态挂错）。④a 分组会硬拒写并要求写 EPxx.scenes.json 的 rooms，
    # 这里提前把 beat 和涉及的状态号点出来，别等分镜写完、分组拒写才发现。
    conf = {b: v for b, v in scene_beat_owners.items() if len(v) >= 2}
    for b in sorted(conf, key=beat_key):
        warns.append(f"beat {b} 被 {len(conf[b])} 个场景状态同时覆盖：{'、'.join(conf[b])}"
                     f"——④a 分组会拒写，需在 _jobs/storyboard/EPxx.scenes.json 写 rooms 按镜指定")
    n = {k: sum(1 for a in d["assets"] if a["type"] == k) for k in PREFIX}
    multi = sum(1 for a in d["assets"] if len(a.get("states", [])) > 1)
    print(f"总表：角色{n['char']} 场景{n['scene']} 道具{n['prop']} 其他{n['other']}；"
          f"状态共 {len(seen)}，多状态资产 {multi}；幕 {len(beats)}")
    for e in errs:
        print("  ✗ " + e)
    for w in warns:
        print("  ⚠ " + w)
    if warns:
        print(f"  ⚠ 场景状态只声明整场；闪回/局部场景不写进 beats（共 {len(warns)} 条告警，不阻断）")
    print(f"总表检查：✗ {len(errs)} / ⚠ {len(warns)}；{'不通过' if errs else '通过'}")
    return 1 if errs else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["split", "merge", "renumber", "render", "check", "check-part"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--per", type=int, default=5)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--file", nargs="+")
    a = ap.parse_args()
    P = a.project
    return {"split": lambda: cmd_split(P, a.per), "merge": lambda: cmd_merge(P),
            "renumber": lambda: cmd_renumber(P, a.force), "render": lambda: cmd_render(P),
            "check": lambda: cmd_check(P),
            "check-part": lambda: cmd_check_part(
                P, a.file or sorted(glob.glob(os.path.join(P, "01_总表", "parts", "*.json"))))}[a.cmd]()


if __name__ == "__main__":
    sys.exit(main())