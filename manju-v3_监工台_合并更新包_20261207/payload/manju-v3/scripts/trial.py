#!/usr/bin/env python3
"""语法验证台账：按版本记，按语法算。

为什么要有这个：corpus.jsonl 的 hits/misses 是「一句一计」，看不出
「这句单独有效」还是「跟别的句一起写才有效」，也分不清「这句写错了」
和「该写的那句没写」。台账把每一版当成一行实验记录，语法是列，
失败必须归因到具体某条语法，统计才有意义。

存储：references/trials.jsonl
报表：references/27_语法统计.md

用法：
  python -I -X utf8 scripts/trial.py list
  python -I -X utf8 scripts/trial.py stats [--phase 体态]
  python -I -X utf8 scripts/trial.py check          # 与 corpus.jsonl 对账
  python -I -X utf8 scripts/trial.py render

grams 的取值（每条语法在某版里的结果）：
  hit   写了，该现象成立
  miss  写了，该现象没成立
  anti  写的是已证伪的写法，现象失败
  none  写了，但这版看不出来（被裁切、被手挡住、看图不能判断）
  lack  该写没写（不是这句的错，是缺了这句）

verdict（整版）：
  pass 达成目标，可作基线
  partial 部分达成，有明确缺陷
  fail 主要目标没达成
  blocked 没出图（审核拦截等），不产生画面证据
"""
import argparse
import io
import json
import os
import sys
from datetime import date

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "references", "trials.jsonl")
MD = os.path.join(ROOT, "references", "27_语法统计.md")
CORPUS = os.path.join(ROOT, "references", "corpus.jsonl")

G = ("hit", "miss", "anti", "none", "lack")
V_CN = {"pass": "达成", "partial": "部分", "fail": "未达成", "blocked": "未出图"}
G_CN = {"hit": "成", "miss": "败", "anti": "踩反例", "none": "看不出", "lack": "缺这句"}


def load(path=DB):
    if not os.path.isfile(path):
        return []
    return [json.loads(x) for x in io.open(path, encoding="utf-8") if x.strip()]


def load_corpus():
    if not os.path.isfile(CORPUS):
        return []
    return [json.loads(x) for x in io.open(CORPUS, encoding="utf-8") if x.strip()]


def tally(trials):
    """语法 ID → 各计数的字典，保持首次出现顺序。"""
    out = {}
    for t in trials:
        for gid, r in (t.get("grams") or {}).items():
            if r not in G:
                sys.exit(f"⛔ {t.get('v')} 里 {gid} 的取值 {r!r} 不合法，只能是 {G}")
            d = out.setdefault(gid, {k: 0 for k in G} | {"vers": []})
            d[r] += 1
            d["vers"].append((t.get("v"), r))
    return out


def judge(c):
    """给一条语法定性。返回 (标签, 说明)。"""
    h, m, a = c["hit"], c["miss"], c["anti"]
    if a and not h:
        return "证伪", "用过就被打回来，别再写"
    if h and m >= 2:
        return "不稳定", "成过也败过，且败了两次以上——同一句给出不同结果，先查是不是写法里有模糊词"
    if m >= 2:
        return "反复失效", "写了两次以上都没成，要么句法错、要么受模型能力限制"
    if m == 1 and h == 0:
        return "单次失效", "只试过一次，先看缺陷是否真由这句引起"
    if h >= 2 and m == 0:
        return "有效", "≥2 版成立、没有非预期失败"
    if h == 1 and m == 0:
        return "有效·薄", "只成过 1 次，方向对但样本不够"
    if h and m:
        return "有效·有争议", "成功过也失败过，用前看失败那版的条件"
    return "未验证", "只在纸上，没有画面证据"


def cmd_list(a):
    rows = load()
    if a.phase:
        rows = [r for r in rows if r.get("phase") == a.phase]
    print(f"\n{'版':<5}{'阶段':<7}{'整版':<7}{'采用':<5}改动")
    for t in rows:
        print(f"{t['v']:<5}{t.get('phase',''):<7}{V_CN.get(t.get('verdict'),'?'):<7}"
              f"{'✓' if t.get('adopted') else ' ':<5}{t.get('changed','')}")
        for d in t.get("defects") or []:
            print(f"        · {d}")
    print(f"\n共 {len(rows)} 版")


def cmd_stats(a):
    rows = load()
    if a.phase:
        rows = [r for r in rows if r.get("phase") == a.phase]
    if not rows:
        print("台账是空的")
        return
    cnt = {v: sum(1 for r in rows if r.get("verdict") == v) for v in V_CN}
    print(f"\n{len(rows)} 版：达成 {cnt['pass']}｜部分 {cnt['partial']}｜未达成 {cnt['fail']}｜未出图 {cnt['blocked']}")
    print(f"采用为基线：{sum(1 for r in rows if r.get('adopted'))} 版")
    tb = tally(rows)
    buckets = {}
    for gid, c in tb.items():
        buckets.setdefault(judge(c)[0], []).append(gid)
    print("\n按定性分组：")
    for k in ("有效", "有效·薄", "有效·有争议", "不稳定", "证伪", "单次失效", "反复失效", "未验证"):
        if buckets.get(k):
            print(f"  {k:<10}{len(buckets[k]):>2} 条  {'、'.join(buckets[k])}")
    print(f"\n语法条目共 {len(tb)} 条；其中带画面证据的 {sum(1 for c in tb.values() if c['hit'] or c['miss'] or c['anti'])} 条")


def cmd_check(a):
    """台账算出来的成败 vs corpus 里记的成败。差异需要人裁决。"""
    trials = load()
    tb = tally(trials)
    corpus = {r["id"]: r for r in load_corpus()}
    only_t = [g for g in tb if g not in corpus]
    only_c = [g for g in corpus if g not in tb]
    print("\n对账：台账（按版归因） vs 语料库（累计计数）\n")
    print(f"{'ID':<10}{'台账 成/败/反例':<18}{'语料库 成/败':<14}判定")
    diff = []
    for gid, c in tb.items():
        r = corpus.get(gid)
        if not r:
            continue
        lh, lm = c["hit"], c["miss"]
        ch, cm = r.get("hits", 0), r.get("misses", 0)
        if (lh, lm) == (ch, cm):
            verdict = "一致"
        elif lh > ch:
            verdict = "语料库记少了"
            diff.append((gid, verdict))
        elif lm > cm:
            verdict = "语料库记少了失败"
            diff.append((gid, verdict))
        else:
            verdict = "语料库含其他项目"
        trip = "{}/{}/{}".format(lh, lm, c["anti"])
        print(f"{gid:<10}{trip:<18}{str(ch)+'/'+str(cm):<14}{verdict}")
    if only_t:
        print(f"\n只在台账里、语料库还没有：{'、'.join(only_t)}")
    if only_c:
        print(f"只在语料库里、台账没覆盖：{'、'.join(only_c)}")
    if diff:
        print(f"\n需要裁决 {len(diff)} 条：{'、'.join(x[0] for x in diff)}")
        print("规则：先把台账当权威（它带版本与归因），再改 corpus.jsonl 的计数。")
    else:
        print("\n没有需要裁决的差异。")


def cmd_render(a):
    rows = load()
    if not rows:
        sys.exit("台账是空的")
    tb = tally(rows)
    corpus = {r["id"]: r for r in load_corpus()}
    cnt = {v: sum(1 for r in rows if r.get("verdict") == v) for v in V_CN}
    nd = sum(len(r.get("defects") or []) for r in rows)
    buckets = {}
    for gid, c in tb.items():
        buckets.setdefault(judge(c)[0], []).append(gid)

    o = []
    o.append("# 语法验证统计\n")
    o.append(f"> 由 `scripts/trial.py render` 从 `references/trials.jsonl` 生成，**不要手改**。\n"
             f"> 最后更新 {date.today()}｜源头项目：安吉拉重设计（《女神逼我退队》C002-1）\n")

    o.append("## 一、统计口径\n")
    o.append("一条语法算不算「验证过」，分五档。分档的理由是：同一个提示词里写了七八条语法，"
             "出图成立只能说明这组话合起来成立，不能说明每一条都独立有效。\n")
    o.append("| 取值 | 含义 | 为什么单列 |\n|---|---|---|")
    o.append("| `hit` | 写了，该现象成立 | 正证据 |")
    o.append("| `miss` | 写了，该现象没成立 | 句法本身或模型能力的问题 |")
    o.append("| `anti` | 写的是已知失效写法，现象失败 | 这是「无效语法」的复现，不是意外 |")
    o.append("| `none` | 写了，但这一版看不出来 | 被手挡、被裁切、角度不对，不能算成败 |")
    o.append("| `lack` | 该写没写 | 失败原因归到「缺这句」，不记到别的句头上 |\n")
    o.append("**关键约定**：一版失败，必须归因到具体哪条语法失效（`miss`/`anti`），"
             "或者归到哪条没写（`lack`）。不许笼统记成「这版不行」。"
             "v14 就是反例——胸段缩小被误记成软体写法失效，实际是改写法时把体量锚点一起删了。\n")

    o.append("## 二、版本台账\n")
    o.append(f"共 {len(rows)} 版：达成 {cnt['pass']}｜部分 {cnt['partial']}｜未达成 {cnt['fail']}｜未出图 {cnt['blocked']}。"
             f"采用为基线 {sum(1 for r in rows if r.get('adopted'))} 版，累计记录缺陷 {nd} 条。\n")
    o.append("| 版 | 阶段 | 改动 | 整版 | 采用 | 缺陷 |\n|---|---|---|---|---|---|")
    for t in rows:
        ds = "；".join(t.get("defects") or []) or "—"
        o.append(f"| {t['v']} | {t.get('phase','')} | {t.get('changed','')} | "
                 f"{V_CN.get(t.get('verdict'),'?')} | {'✓' if t.get('adopted') else ''} | {ds} |")
    o.append("")

    o.append("## 三、有效语法\n")
    o.append("「有效」= 成立过、且没有非预期失败。括号里是成立版号；`薄` 表示只成过 1 次。\n")
    for label in ("有效", "有效·薄", "有效·有争议"):
        ids = buckets.get(label)
        if not ids:
            continue
        o.append(f"### {label}（{len(ids)} 条）\n")
        o.append("| ID | 标题 | 成 | 败 | 成立版 |\n|---|---|---|---|---|")
        for gid in ids:
            c = tb[gid]
            r = corpus.get(gid, {})
            vs = "、".join(v for v, x in c["vers"] if x == "hit")
            o.append(f"| {gid} | {r.get('title','（语料库未收录）')} | {c['hit']} | {c['miss']} | {vs} |")
        o.append("")

    o.append("## 四、无效语法\n")
    o.append("分三种：**被证伪的写法**（写下去就出问题，可直接抄进负面区）、**反复失效的句法**"
             "（写了但模型不执行，属于能力边界）、**流程级错误**（不是句子的问题，是改版动作做错了）。\n")
    fake = [g for g in (buckets.get("证伪") or []) if corpus.get(g, {}).get("area") != "流程"]
    flow = [g for g in (buckets.get("证伪") or []) if corpus.get(g, {}).get("area") == "流程"]
    if fake:
        o.append(f"### 被证伪的写法（{len(fake)} 条）\n")
        o.append("| ID | 这条在讲什么 | 踩过的版 | 后果（失败现象） |\n|---|---|---|---|")
        for gid in fake:
            c = tb[gid]
            r = corpus.get(gid, {})
            vs = "、".join(v for v, x in c["vers"] if x == "anti")
            cons = (r.get("detail") or "").split("\n")[0][:90]
            o.append(f"| {gid} | {r.get('title','')} | {vs} | {cons} |")
        o.append("")
    ids = buckets.get("不稳定") or []
    if ids:
        o.append(f"### 不稳定的句法（{len(ids)} 条）\n")
        o.append("同一句在不同次出图里给出不同结果。这类不要靠加大描写力度解决，"
                 "先查句子里有没有「半收」「略微」「适中」这种没有稳定所指的词。\n")
        o.append("| ID | 标题 | 成 | 败 | 出现过的版 |\n|---|---|---|---|---|")
        for gid in ids:
            c2 = tb[gid]
            vs = "、".join(f"{v}{G_CN[x]}" for v, x in c2["vers"] if x in ("hit", "miss"))
            o.append(f"| {gid} | {corpus.get(gid,{}).get('title','')} | {c2['hit']} | {c2['miss']} | {vs} |")
        o.append("")
    ids = buckets.get("反复失效") or []
    if ids:
        o.append(f"### 反复失效的句法（{len(ids)} 条）\n")
        o.append("| ID | 标题 | 败 | 失败版 | 说明 |\n|---|---|---|---|---|")
        for gid in ids:
            c = tb[gid]
            vs = "、".join(v for v, x in c["vers"] if x == "miss")
            o.append(f"| {gid} | {corpus.get(gid,{}).get('title','')} | {c['miss']} | {vs} | 见该条证据 |")
        o.append("")
    if flow:
        o.append(f"### 流程级错误（{len(flow)} 条）\n")
        o.append("这两条不改变句式，改变的是改版的动手方式，所以单独列——句子写得再好，"
                 "改版时追加而不替换、换阶段不继承，同样会把上一版的成果丢掉。\n")
        o.append("| ID | 标题 | 踩过的版 |\n|---|---|---|")
        for gid in flow:
            vs = "、".join(v for v, x in tb[gid]["vers"] if x == "anti")
            o.append(f"| {gid} | {corpus.get(gid,{}).get('title','')} | {vs} |")
        o.append("")
    ids = (buckets.get("单次失效") or []) + (buckets.get("未验证") or [])
    if ids:
        o.append(f"### 还不能定性（{len(ids)} 条）\n")
        o.append("单次失效 1 条不算结论；`未验证` 是只有推断、没有画面。这两类不许在读图时当依据。\n")
        o.append("、".join(f"`{x}`" for x in ids) + "\n")

    o.append("## 五、覆盖度\n")
    areas = {}
    for gid, c in tb.items():
        ar = corpus.get(gid, {}).get("area", "未归类")
        d = areas.setdefault(ar, {"n": 0, "ev": 0})
        d["n"] += 1
        if c["hit"] or c["miss"] or c["anti"]:
            d["ev"] += 1
    o.append("| 类目 | 条目 | 有画面证据 | 覆盖率 |\n|---|---|---|---|")
    for ar, d in sorted(areas.items(), key=lambda x: -x[1]["n"]):
        o.append(f"| {ar} | {d['n']} | {d['ev']} | {d['ev']/d['n']:.0%} |")
    o.append("")
    o.append("覆盖率高不等于验证充分：一条语法在一版里成立，可能只是跟其他六条一起成立。"
             "真正独立的单变量对照只有两组——v10 对 v11（同一提示词，只换参考对象）、"
             "v13 对 v14 对 v15（只改胸段写法）。其余都是组合验证。\n")

    o.append("## 六、这一轮的账\n")
    good = len(buckets.get("有效", [])) + len(buckets.get("有效·薄", [])) + len(buckets.get("有效·有争议", []))
    bad = len(fake) + len(buckets.get("反复失效", [])) + len(buckets.get("不稳定", [])) + len(flow)
    paper = len(buckets.get("单次失效", [])) + len(buckets.get("未验证", []))
    o.append(f"- 可用的语法 **{good} 条**：{len(buckets.get('有效',[]))} 条多版成立，"
             f"{len(buckets.get('有效·薄',[]))} 条只成过一版（用的时候当参考，别当结论）")
    parts = []
    if fake:
        parts.append(f"{len(fake)} 条写法一写就出问题")
    if buckets.get("反复失效"):
        parts.append(f"{len(buckets['反复失效'])} 条写了模型不执行（{('、'.join(buckets['反复失效']))}）")
    if flow:
        parts.append(f"{len(flow)} 条是改版动作做错（{('、'.join(flow))}）")
    o.append(f"- 已经打掉的 **{bad} 条**：" + "；".join(parts))
    o.append(f"- 还停在纸上的 **{paper} 条**：只有推断、没有画面证据，不许当结论引用")
    o.append(f"- 样本密度：{len(rows)} 版里 {sum(1 for r in rows if r.get('verdict') in ('pass','partial'))} 版出了可用画面，"
             f"每版平均记 {sum(len(r.get('grams') or {}) for r in rows)/len(rows):.1f} 条语法")
    o.append("\n有两条结论落在改版方法上，不是句式上：REF-02（失败图不当参考）和 FLOW-02（换阶段要继承已验语法）。"
             "句子写错只坏一版，这两条错了会连坏好几版。BODY-03（薄料才读得出体量）介于两者之间——"
             "它是一句材质要求，但每次重写都容易被漏掉。\n")

    io.open(MD, "w", encoding="utf-8", newline="\n").write("\n".join(o))
    print(f"✓ 已渲染 {os.path.relpath(MD, ROOT)}（{len(rows)} 版 / {len(tb)} 条语法）")


def main():
    ap = argparse.ArgumentParser(description="语法验证台账")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list"); p.add_argument("--phase"); p.set_defaults(func=cmd_list)
    p = sub.add_parser("stats"); p.add_argument("--phase"); p.set_defaults(func=cmd_stats)
    p = sub.add_parser("check"); p.set_defaults(func=cmd_check)
    p = sub.add_parser("render"); p.set_defaults(func=cmd_render)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
