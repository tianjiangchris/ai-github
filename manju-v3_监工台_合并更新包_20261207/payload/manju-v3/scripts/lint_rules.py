# -*- coding: utf-8 -*-
"""规则体检：给 SKILL.md 做结构体检，并在打补丁前告诉你"这条规则在别处还有几处约束"。

用法：
  python -I -X utf8 lint_rules.py                       # 全量体检
  python -I -X utf8 lint_rules.py --about 场景清理        # 打补丁前查：这个词相关的所有既有约束
  python -I -X utf8 lint_rules.py --about 音色 --show 20
  python -I -X utf8 lint_rules.py --json                # 机器可读

退出码：0 无阻断问题；1 有阻断问题（体积超预算 / 死分支残留 / 标题带版本号）

为什么要有它：
  补丁之所以会撞旧需求，是因为旧约束散落在 1000 行里，肉眼找不到。
  这个脚本不判断哪条规则对，只负责把"同一个主题下的全部约束"摆到一屏里。
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(os.path.dirname(HERE), "SKILL.md")

# 硬约束词：出现即视为一条"要求"
HARD = ["必须", "不得", "一律", "禁止", "只能", "不许", "严禁", "务必", "不准"]
HARD_RE = re.compile("|".join(HARD))

# 否定式祈使：这份文档的主要规则形态是「不接」「不写」「不重跑」，不是「必须」。
# 只在列表项/表格行里认，避免把叙述句也当成规则。
NEG_RE = re.compile(r"不[写接改重新生自动增入传拆并设给猜编删除换连调补另]")

# 死分支信号：这些词出现说明该段是历史/停用内容，仍占模型注意力
DEAD_TITLE = ["停用", "已停", "不适用", "历史", "保留代码", "旧流程", "废弃", "备用", "仅作"]
DEAD_BODY = ["仅作历史说明", "不默认调用", "不再被流程调用", "以下仅作", "保留代码", "已由上面的"]

# 标题里不该带的版本/日期
VER_RE = re.compile(r"\bv\d+\.\d+\b|20\d\d-\d\d-\d\d|20\d\d\.\d\d")

SIZE_WARN = 80 * 1024
SIZE_FAIL = 120 * 1024

FUNC_GRAMS = set("""
必须 不得 一律 禁止 只能 不许 严禁 务必 不准 可以 不能 需要 要求 规则 流程 步骤 说明 注意
一个 这个 那个 每个 所有 任何 以下 上面 上述 下面 其中 因为 所以 但是 如果 就是 还是 或者
已经 不要 没有 不是 是否 时候 之后 之前 同时 另外 其次 然后 现在 这种 那种
""".split())


def load():
    with open(SKILL, "r", encoding="utf-8") as f:
        return f.read().splitlines()


def sections(lines):
    """返回 [(行号, 层级, 标题)]，行号从 1 起。"""
    out = []
    for i, ln in enumerate(lines, 1):
        m = re.match(r"^(#{1,4})\s+(.*)$", ln)
        if m:
            out.append((i, len(m.group(1)), m.group(2).strip()))
    return out


def chapter_of(secs, lineno):
    """给定行号，返回所属章节路径，如 '流程④b 噪声过滤 › ④b-1 洗'。"""
    stack = []
    for ln, lvl, title in secs:
        if ln > lineno:
            break
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        stack.append((lvl, title))
    return " › ".join(t for _, t in stack[1:]) or "(文首)"


def is_listy(text):
    """列表项 / 表格行 / 编号项：这类行里的否定句基本就是规则。"""
    t = text.lstrip()
    return t.startswith(("-", "|", "*", "1.", "2.", "3.", "4.", "5.", "6.", "7.", "8.", "9."))


def rule_kind(text):
    """返回 strong / neg / None。"""
    if HARD_RE.search(text):
        return "strong"
    if is_listy(text) and NEG_RE.search(text):
        return "neg"
    return None


def clauses(lines, secs):
    """把含约束的行拆成约束句：[{line, chapter, text, kind}]"""
    out = []
    for i, ln in enumerate(lines, 1):
        if not (HARD_RE.search(ln) or (is_listy(ln) and NEG_RE.search(ln))):
            continue
        t = ln.strip()
        # 表格行、列表项、普通段落统一处理：按句号/分号再切
        for piece in re.split(r"[。；]", t):
            piece = piece.strip(" -|")
            k = rule_kind(piece)
            if len(piece) >= 6 and k:
                out.append({"line": i, "chapter": chapter_of(secs, i),
                            "text": piece, "kind": k})
    return out


def grams(text, nmin=2, nmax=5):
    cjk = re.findall(r"[\u4e00-\u9fff]+", text)
    out = set()
    for seg in cjk:
        for n in range(nmin, nmax + 1):
            for i in range(len(seg) - n + 1):
                g = seg[i:i + n]
                if g in FUNC_GRAMS:
                    continue
                if any(h in g for h in HARD):
                    continue
                out.add(g)
    return out


def hot_topics(cls, top=12, min_df=4):
    """找被反复约束的主题：靠 n-gram 文档频率，不做分词。"""
    df = {}
    for idx, c in enumerate(cls):
        for g in grams(c["text"]):
            df.setdefault(g, set()).add(idx)
    cand = {g: s for g, s in df.items() if len(s) >= min_df}
    # 去掉被更长 gram 完全覆盖的短 gram（"分镜"被"分镜脚本"覆盖则丢弃）
    keys = sorted(cand, key=len, reverse=True)
    keep = []
    for g in keys:
        if not any(g in k and cand[g] <= cand[k] for k in keep):
            keep.append(g)
    rows = []
    for g in keep:
        idxs = sorted(cand[g])
        chapters = []
        for i in idxs:
            ch = cls[i]["chapter"]
            if ch not in chapters:
                chapters.append(ch)
        rows.append({"topic": g, "n": len(idxs), "chapters": chapters,
                     "lines": [cls[i]["line"] for i in idxs]})
    rows.sort(key=lambda r: (-r["n"], -len(r["topic"])))
    return rows[:top]


def check_size(lines, raw_len):
    if raw_len >= SIZE_FAIL:
        return "fail", "%d KB，超硬上限 %d KB。模型读不完，规则之间必然互相稀释。" % (
            raw_len // 1024, SIZE_FAIL // 1024)
    if raw_len >= SIZE_WARN:
        return "warn", "%d KB，已超预算 %d KB（硬上限 %d KB）。再加规则前先删等价规则，不要再涨。" % (
            raw_len // 1024, SIZE_WARN // 1024, SIZE_FAIL // 1024)
    return "ok", "%d KB" % (raw_len // 1024)


def check_dead(lines, secs):
    hits = []
    for i, ln in enumerate(lines, 1):
        t = ln.strip()
        if t.startswith("#"):
            if any(k in t for k in DEAD_TITLE):
                hits.append((i, "标题声明停用/历史", t[:60]))
        elif any(k in t for k in DEAD_BODY):
            hits.append((i, "正文声明停用/历史", t[:60]))
    return hits


def check_dup_headings(secs):
    seen, dups = {}, []
    for ln, lvl, title in secs:
        key = (lvl, re.sub(r"[（(].*?[)）]", "", title).strip())
        if key in seen:
            dups.append((seen[key], ln, title))
        else:
            seen[key] = ln
    return dups


def check_ver_headings(secs):
    return [(ln, t) for ln, lvl, t in secs if VER_RE.search(t)]


def check_density(lines, secs):
    """按 H2 统计硬约束词密度，找超载章节。"""
    h2 = [(ln, t) for ln, lvl, t in secs if lvl == 2]
    rows = []
    for k, (ln, title) in enumerate(h2):
        end = h2[k + 1][0] if k + 1 < len(h2) else len(lines)
        body = lines[ln - 1:end]
        n = sum(len(HARD_RE.findall(x)) for x in body)
        rows.append({"title": title, "line": ln, "span": end - ln, "hits": n,
                     "per100": round(n * 100.0 / max(1, end - ln), 1)})
    rows.sort(key=lambda r: -r["hits"])
    return rows


def about(lines, secs, kw, show=40, rules_only=False):
    """查这个词在全文出现过的所有地方。规则往往跨两三行，只扫带硬约束词的行会漏。"""
    hit = []
    for i, ln in enumerate(lines, 1):
        if kw not in ln:
            continue
        t = ln.strip()
        if not t:
            continue
        has_rule = rule_kind(t)
        if rules_only and not has_rule:
            continue
        hit.append({"line": i, "chapter": chapter_of(secs, i),
                    "kind": has_rule or "none", "text": t})
    return hit[:show], len(hit)


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--about", help="查某个主题下所有既有约束")
    ap.add_argument("--show", type=int, default=40, help="--about 最多显示几条")
    ap.add_argument("--rules-only", action="store_true", help="--about 只看带硬约束词的行")
    ap.add_argument("--top", type=int, default=12, help="热点主题个数")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    lines = load()
    secs = sections(lines)
    raw = os.path.getsize(SKILL)

    if a.about:
        hits, total = about(lines, secs, a.about, a.show, a.rules_only)
        if a.json:
            print(json.dumps({"keyword": a.about, "total": total, "hits": hits},
                             ensure_ascii=False, indent=2))
            return 0
        nrule = sum(1 for h in hits if h["kind"] != "none")
        print("「%s」在 SKILL.md 里出现 %d 处，其中 %d 处是规则\n" % (a.about, total, nrule))
        cur = None
        MARK = {"strong": "◆", "neg": "◇", "none": "·"}
        for h in hits:
            if h["chapter"] != cur:
                cur = h["chapter"]
                print("── %s" % cur)
            print("   %s L%-5d %s" % (MARK[h["kind"]], h["line"], h["text"][:108]))
        if total > len(hits):
            print("\n（只显示前 %d 条，用 --show 调整）" % len(hits))
        print("\n◆ = 必须/不得/一律 这类强制句；◇ = 列表里「不写/不接/不改」这类否定祈使句。")
        print("两种都是规则。改之前逐条对照：新规则是否与其中某条在同一场景下给出相反动作。")
        return 0

    size_state, size_msg = check_size(lines, raw)
    dead = check_dead(lines, secs)
    dups = check_dup_headings(secs)
    vers = check_ver_headings(secs)
    dens = check_density(lines, secs)
    cls = clauses(lines, secs)
    topics = hot_topics(cls, a.top)

    if a.json:
        print(json.dumps({
            "size": {"state": size_state, "msg": size_msg, "bytes": raw, "lines": len(lines)},
            "constraints": len(cls),
            "dead": dead, "dup_headings": dups, "version_headings": vers,
            "density": dens, "topics": topics,
        }, ensure_ascii=False, indent=2))
        return 1 if size_state == "fail" or dead else 0

    print("=" * 68)
    print("manju-v3 / SKILL.md 规则体检")
    print("=" * 68)
    print("体积     %s  %s" % ("✗" if size_state == "fail" else ("⚠" if size_state == "warn" else "✓"), size_msg))
    print("行数     %d" % len(lines))
    n_strong = sum(1 for c in cls if c["kind"] == "strong")
    n_neg = len(cls) - n_strong
    print("规则     %d 处　◆强制 %d ＋ ◇否定祈使 %d" % (len(cls), n_strong, n_neg))

    print("\n── 死分支：声明停用但仍留在正文里 %d 处 " % len(dead) + "─" * 20)
    if not dead:
        print("   无")
    for ln, kind, t in dead[:15]:
        print("   L%-5d [%s] %s" % (ln, kind, t))
    if len(dead) > 15:
        print("   …另有 %d 处" % (len(dead) - 15))

    print("\n── 重复标题 %d 组 " % len(dups) + "─" * 33)
    if not dups:
        print("   无")
    for a1, b1, t in dups:
        print("   L%-5d 与 L%-5d  同名：%s" % (a1, b1, t[:60]))

    print("\n── 标题里带版本号/日期 %d 个 " % len(vers) + "─" * 26)
    if not vers:
        print("   无")
    for ln, t in vers[:10]:
        print("   L%-5d %s" % (ln, t[:70]))

    print("\n── 硬约束最密的章节 " + "─" * 38)
    for r in dens[:8]:
        print("   %-46s L%-5d %3d 处 / %3d 行" % (r["title"][:46], r["line"], r["hits"], r["span"]))

    print("\n── 被反复约束的主题（同一个东西被要求了很多次）" + "─" * 12)
    for r in topics:
        print("   %-10s %2d 处  散在 %d 个章节" % (r["topic"], r["n"], len(r["chapters"])))
        print("              " + " | ".join(c[:22] for c in r["chapters"][:3]))

    print("\n── 下一步 " + "─" * 46)
    blocked = bool(size_state == "fail" or dead)
    if blocked:
        if size_state == "fail":
            print("   有阻断项：SKILL.md 超硬上限，先把正文搬进 references 或删等价规则。")
        if dead:
            print("   有阻断项：正文里还留着声明停用的段落，先清掉再做别的。")
    else:
        print("   要加规则时，先跑 --about <主题>，把既有约束全看一遍。")
        print("   看完仍然要加，就加在既有那一段里，不要新起一段。")
    print("=" * 68)
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
