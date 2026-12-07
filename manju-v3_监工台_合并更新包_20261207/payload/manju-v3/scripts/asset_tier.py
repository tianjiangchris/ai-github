#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产分级：按 45 号文件判 主角及主要配角 / 主要配角 / 配角 / 龙套 / 群演。

判据（用户 2026-12-07 定）：
  集数 = assets.json 每个状态 beats（12-3 这种）的集号去重计数
  台词 = 00_剧本.txt 里「角色名（情绪）：」开头的行数，同名合并

用法：
  python -I -X utf8 asset_tier.py --project <剧目录>              # 打表
  python -I -X utf8 asset_tier.py --project <剧目录> --apply      # 写回 assets.json 的 tier
  python -I -X utf8 asset_tier.py --project <剧目录> --lead 王楚,郑夏雨   # 指定主角（男女主）
"""
import argparse, io, json, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")
LEAD_HINT = re.compile(r"男|女|主角")
# 群演名：泛称，谁演都行（用户定义「台词≤5 句且谁说都可以」）。人名不在此列，一律算龙套。
CROWD_WORDS = ("学生", "信徒", "保镖", "士兵", "守卫", "侍卫", "仆人", "侍女", "打手", "路人",
               "群众", "观众", "宾客", "客人", "弟子", "喽啰", "伙计", "侍者", "门房", "军士",
               "队员", "考生", "工人", "村民", "市民", "学员")
# 非人 / 妖兽 / 召唤物：不参与人形四档，也不自设档位，走 v3 原有的非人单张流程。
NONHUMAN_WORDS = ("龙", "蛇", "兽", "魔", "灵", "妖", "鬼", "影", "生物", "虚影", "傀儡")


def episodes_of(asset):
    eps = set()
    for s in asset.get("states", []):
        for b in s.get("beats", []):
            m = re.match(r"(\d+)-", str(b))
            if m:
                eps.add(int(m.group(1)))
    return eps


def lines_of(script, names):
    """每个名字在剧本里作为说话人出现的行数。"""
    cnt = {n: 0 for n in names}
    pat = re.compile(r"^\s*([^\s（(：:]{1,12})\s*[（(][^）)]*[）)]\s*[：:]")
    for line in script.splitlines():
        m = pat.match(line)
        if not m:
            continue
        who = m.group(1).strip()
        if who in cnt:
            cnt[who] += 1
    return cnt


def classify(asset, eps, lines, leads):
    """顺序：主角 → 非人（不判档）→ 群演（台词≤5 且泛称，不受集数限制）→ 主要配角 → 配角 → 龙套。

    2026-12-07：用户只给了四档，非人不算第五档——返回空串，不打 tier。
    """
    name = asset["name"]
    if name in leads:
        return "主角及主要配角"
    if asset.get("non_human") or any(w in name for w in NONHUMAN_WORDS):
        return ""
    n_ep, n_line = len(eps), lines.get(name, 0)
    if n_line <= 5 and any(w in name for w in CROWD_WORDS):
        return "群演"
    if n_ep > 10:
        return "主要配角"
    if n_ep > 3:
        return "配角"
    return "龙套"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--lead", default="", help="姓名逗号分隔，指定主角/主要配角档")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    doc = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
    script = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read()
    chars = [x for x in doc["assets"] if x.get("type") == "char"]
    names = [c["name"] for c in chars]
    lines = lines_of(script, names)
    leads = {x.strip() for x in a.lead.split(",") if x.strip()}
    rows, skipped = [], []
    for c in chars:
        eps = episodes_of(c)
        t = classify(c, eps, lines, leads)
        if not t:
            skipped.append(c["name"])
            continue
        rows.append((t, c["name"], len(eps), lines.get(c["name"], 0), len(c.get("states", [])), c))
    order = {"主角及主要配角": 0, "主要配角": 1, "配角": 2, "龙套": 3, "群演": 4}
    rows.sort(key=lambda r: (order[r[0]], -r[3], -r[2]))
    print(f"{'档':<8}{'角色':<10}{'集数':>5}{'台词':>5}{'状态':>5}")
    for t, n, e, l, s, _ in rows:
        print(f"{t:<8}{n:<10}{e:>5}{l:>5}{s:>5}")
    if skipped:
        print("\n非人（不参与四档，走 v3 非人单张流程，不打 tier）：", "、".join(skipped))
    if a.apply:
        for t, n, e, l, s, c in rows:
            c["tier"] = t
            c["tier_facts"] = {"episodes": e, "lines": l}
        for c in chars:                       # 非人清掉旧的第五档标记
            if c["name"] in skipped:
                c.pop("tier", None)
        json.dump(doc, io.open(os.path.join(P, "01_总表", "assets.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("\n已写回 assets.json 的 tier / tier_facts")


if __name__ == "__main__":
    main()
