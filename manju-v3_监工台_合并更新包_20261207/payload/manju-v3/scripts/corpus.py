#!/usr/bin/env python3
"""语料库：条目化、可积累、带成败计数。

存储：references/corpus.jsonl（一行一条，追加式，不要手改 md）
渲染：references/24_语料库.md（由本脚本生成，供人读）

用法：
  python -I -X utf8 scripts/corpus.py list [--area 肤色] [--status stable]
  python -I -X utf8 scripts/corpus.py find <关键词>
  python -I -X utf8 scripts/corpus.py add --area <类> --title <标题> --trigger <什么情况用> --text <句式>
  python -I -X utf8 scripts/corpus.py record <id> --hit|--miss [--note <哪张图>]
  python -I -X utf8 scripts/corpus.py dedupe [--threshold 0.6]
  python -I -X utf8 scripts/corpus.py render
  python -I -X utf8 scripts/corpus.py audit

计数口径：`misses` 只计「用了这句仍然失败」。「当时没有这句所以失败」写进 evidence，前缀 `✗缺`，不计入 misses。

状态含义：
  draft   没出过图，只有推断
  testing 出过 1 次，方向对，样本不足
  stable  出过 ≥2 次且没有非预期失败，可以直接取用
  broken  出现过失败，看 note 里的原因，别直接用

一条语料的字段：
  id area title trigger text detail anti status hits misses evidence since
"""
import argparse
import io
import json
import os
import re
import sys
from datetime import date

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "references", "corpus.jsonl")
MD = os.path.join(ROOT, "references", "24_语料库.md")

AREA_ORDER = ["总则", "流程", "肤色", "左右", "开衩", "背面", "参考差异", "不新增", "穿法",
              "比例", "形态", "展翼", "姿态", "体型", "材质", "湿身", "版式", "负面"]


def load():
    if not os.path.isfile(DB):
        return []
    rows = []
    for ln in io.open(DB, encoding="utf-8"):
        ln = ln.strip()
        if ln:
            rows.append(json.loads(ln))
    return rows


def save(rows):
    tmp = DB + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, DB)


def rate(r):
    h, m = r.get("hits", 0), r.get("misses", 0)
    tot = h + m
    return "—" if not tot else f"{m / tot:.0%}"


def _norm(s):
    return re.sub(r"[^\u4e00-\u9fffa-zA-Z0-9]", "", s or "")


def _bigrams(s):
    s = _norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def sim(a, b):
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def status_of(r):
    return r.get("status") or "draft"


def by_id(rows, cid):
    for r in rows:
        if r["id"].lower() == cid.lower():
            return r
    return None


def next_id(rows, area):
    prefix = {"肤色": "SKIN", "左右": "DIR", "开衩": "SLIT", "背面": "BACK",
              "参考差异": "REF", "不新增": "ADD", "穿法": "WEAR", "比例": "RATIO",
              "形态": "FORM", "展翼": "WING", "姿态": "POSE", "体型": "BODY",
              "湿身": "WET", "版式": "LAYOUT", "负面": "NEG", "总则": "RULE",
              "流程": "FLOW"}.get(area, "MISC")
    n = 1
    while by_id(rows, f"{prefix}-{n:02d}"):
        n += 1
    return f"{prefix}-{n:02d}"


# ---------------------------------------------------------------- 命令
def cmd_list(a):
    rows = load()
    if a.area:
        rows = [r for r in rows if r.get("area") == a.area]
    if a.status:
        rows = [r for r in rows if status_of(r) == a.status]
    if not rows:
        print("没有匹配的条目")
        return
    print(f"\n{'ID':<10}{'状态':<9}{'成/败':<8}{'失败率':<8}{'类':<7}标题")
    for r in rows:
        print(f"{r['id']:<10}{status_of(r):<9}{r.get('hits',0)}/{r.get('misses',0):<6}{rate(r):<8}{r.get('area',''):<7}{r.get('title','')}")
    print(f"\n共 {len(rows)} 条")


def cmd_find(a):
    kw = a.kw.lower()
    rows = load()
    hit = []
    for r in rows:
        blob = " ".join(str(r.get(k, "")) for k in ("title", "trigger", "text", "detail")) + " " + " ".join(r.get("anti") or [])
        if kw in blob.lower():
            hit.append(r)
    if not hit:
        print(f"「{a.kw}」没有命中。可能是个新问题——解决后请用 add 记一条。")
        return
    for r in hit:
        print(f"\n── {r['id']} {r.get('title','')}　{status_of(r)}　{r.get('hits',0)} 成 / {r.get('misses',0)} 败")
        print(f"   情况：{r.get('trigger','')}")
        for ln in (r.get("text") or "").split("\n"):
            print(f"   | {ln}")
        if r.get("anti"):
            print(f"   别用：{'；'.join(r['anti'])}")


def cmd_add(a):
    rows = load()
    cid = a.id or next_id(rows, a.area)
    if by_id(rows, cid):
        sys.exit(f"⛔ {cid} 已存在，要改就直接编辑 corpus.jsonl 里那一行")
    dup = [(r0["id"], sim(a.text, r0.get("text", ""))) for r0 in rows]
    dup = [(i, s) for i, s in dup if s >= 0.7]
    if dup and not a.force:
        dup.sort(key=lambda x: -x[1])
        sys.exit("⛔ 疑似重复：{}。同一个句式只保留一条，用 `record {} --hit` 累计次数；确认是新的就加 --force"
                 .format("、".join(f"{i}（相似度 {s:.0%}）" for i, s in dup[:3]), dup[0][0]))
    r = {"id": cid, "area": a.area, "title": a.title, "trigger": a.trigger,
         "text": a.text, "detail": a.detail or "", "anti": a.anti or [],
         "status": a.status, "hits": 0, "misses": 0, "evidence": [], "since": str(date.today())}
    rows.append(r)
    save(rows)
    print(f"✓ 已加 {cid}（{a.area} / {a.title}），状态 {a.status}。出图后记得 record。")


def cmd_record(a):
    rows = load()
    r = by_id(rows, a.id)
    if not r:
        sys.exit(f"⛔ 没有 {a.id}")
    if a.hit:
        r["hits"] = r.get("hits", 0) + 1
    if a.miss:
        r["misses"] = r.get("misses", 0) + 1
    if a.note:
        r.setdefault("evidence", []).append(("✗ " if a.miss else "✓ ") + a.note)
    # 状态自动推进：命中 2 次升 stable；出现失败降 broken
    if a.miss:
        r["status"] = "broken"
    elif r.get("hits", 0) >= 2 and r.get("misses", 0) == 0:
        r["status"] = "stable"
    elif r.get("hits", 0) >= 1 and status_of(r) == "draft":
        r["status"] = "testing"
    r["since"] = str(date.today())
    save(rows)
    print(f"✓ {r['id']} → {r.get('hits',0)} 成 / {r.get('misses',0)} 败，状态 {status_of(r)}")


def cmd_audit(a):
    rows = load()
    draft = [r for r in rows if status_of(r) == "draft"]
    broken = [r for r in rows if status_of(r) == "broken"]
    print(f"\n共 {len(rows)} 条：stable {sum(1 for r in rows if status_of(r)=='stable')}"
          f"｜testing {sum(1 for r in rows if status_of(r)=='testing')}"
          f"｜draft {len(draft)}｜broken {len(broken)}")
    if broken:
        print("\n✗ broken（有失败记录，先看原因再用）：")
        for r in broken:
            print(f"  {r['id']} {r.get('title','')}　{r.get('misses',0)} 败")
            for e in (r.get("evidence") or [])[-2:]:
                if e.startswith("✗"):
                    print(f"      {e}")
    if draft:
        print("\ndraft（还没出过图，不能当结论）：")
        for r in draft:
            print(f"  {r['id']} {r.get('title','')}　{r.get('trigger','')}")
    print()


def cmd_dedupe(a):
    rows = load()
    pairs = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            s = sim(rows[i].get("text", ""), rows[j].get("text", ""))
            if s >= a.threshold:
                pairs.append((s, rows[i], rows[j]))
    pairs.sort(key=lambda x: -x[0])
    if not pairs:
        print(f"没有相似度 ≥ {a.threshold:.0%} 的条目")
        return
    print(f"\n疑似重复 {len(pairs)} 对（阈值 {a.threshold:.0%}）：")
    for s, x, y in pairs:
        print(f"\n  {s:.0%}  {x['id']} {x.get('title','')}  ↔  {y['id']} {y.get('title','')}")
        print(f"       {x['id']}：{(x.get('text') or '')[:60]}…")
        print(f"       {y['id']}：{(y.get('text') or '')[:60]}…")
    print("\n合并办法：保留更有效的那条，把另一条的 hits/misses 加到它上面，再删掉多余那行。")


def cmd_render(a):
    rows = load()
    areas = [x for x in AREA_ORDER if any(r.get("area") == x for r in rows)]
    areas += sorted({r.get("area", "") for r in rows} - set(areas))
    n = len(rows)
    cnt = {s: sum(1 for r in rows if status_of(r) == s) for s in ("stable", "testing", "draft", "broken")}

    head = f"""# 语料库

> 本文件由 `scripts/corpus.py render` 从 `references/corpus.jsonl` 生成，**不要手改**。
> 加条目：`corpus.py add --area … --title … --trigger … --text …`
> 记结果：`corpus.py record <ID> --hit|--miss --note "<哪张图、什么变化>"`
> 查：`corpus.py find <关键词>`

用法：遇到情况先 `find` 关键词，命中就照抄句式、把尖括号换成这个角色的值。语料是**句式**不是实例，参数按角色填。

统计：{n} 条｜stable {cnt['stable']}｜testing {cnt['testing']}｜draft {cnt['draft']}｜broken {cnt['broken']}

- **draft**：没出过图，只有推断，不能当结论
- **testing**：出过 1 次，方向对，样本不足
- **stable**：出过 ≥2 次、没有非预期失败，可以直接取用
- **broken**：用过这句仍然失败，先看证据里的原因

证据前缀：

- `✓` 成立，计入 hits
- `✗` 写了但没成立，计入 misses
- `✗缺` 当时根本没有这句，不计 misses（失败归因于缺失，不是这句写错）
- `⊘` 已作废，不计入（空话证据、错误归因、误记）
- `?` 待补，写了但结果没记录，不能当证据
- `≈` 间接成立，计入 hits，但只是从画面反推的

**写证据的唯一要求：写出看到了什么。** 「该句写入后对应现象成立」这种话不许再写，2026-11-29 清理过 7 条，全部作废。

"""
    out = [head]
    for area in areas:
        group = [r for r in rows if r.get("area") == area]
        if not group:
            continue
        out.append(f"## {area}\n")
        for r in group:
            st = status_of(r)
            out.append(f"### {r['id']} {r.get('title','')}　`{st}`　{r.get('hits',0)} 成 / {r.get('misses',0)} 败 · 失败率 {rate(r)}\n")
            out.append(f"**情况**：{r.get('trigger','')}\n")
            if r.get("text"):
                out.append("```\n" + r["text"].strip() + "\n```\n")
            if r.get("detail"):
                out.append(r["detail"].strip() + "\n")
            if r.get("anti"):
                out.append("**失效写法**：" + "；".join(f"`{x}`" for x in r["anti"]) + "\n")
            ev = r.get("evidence") or []
            if ev:
                out.append("**证据**：\n" + "\n".join(f"- {e}" for e in ev) + "\n")
            out.append("")
    io.open(MD, "w", encoding="utf-8", newline="\n").write("\n".join(out))
    print(f"✓ 已渲染 {os.path.relpath(MD, ROOT)}（{n} 条，{len(areas)} 个分类）")


def main():
    ap = argparse.ArgumentParser(description="语料库：条目化、带成败计数")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list"); p.add_argument("--area"); p.add_argument("--status"); p.set_defaults(func=cmd_list)
    p = sub.add_parser("find"); p.add_argument("kw"); p.set_defaults(func=cmd_find)
    p = sub.add_parser("add")
    p.add_argument("--area", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--trigger", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--detail")
    p.add_argument("--anti", action="append")
    p.add_argument("--id")
    p.add_argument("--status", default="draft", choices=["draft", "testing", "stable", "broken"])
    p.add_argument("--force", action="store_true", help="相似度 ≥70% 也强制新增")
    p.set_defaults(func=cmd_add)
    p = sub.add_parser("record")
    p.add_argument("id")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--hit", action="store_true")
    g.add_argument("--miss", action="store_true")
    p.add_argument("--note")
    p.set_defaults(func=cmd_record)
    p = sub.add_parser("dedupe")
    p.add_argument("--threshold", type=float, default=0.6)
    p.set_defaults(func=cmd_dedupe)
    p = sub.add_parser("render"); p.set_defaults(func=cmd_render)
    p = sub.add_parser("audit"); p.set_defaults(func=cmd_audit)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
