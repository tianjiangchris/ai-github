#!/usr/bin/env python
"""首批体检：第 1 批分镜写完后，先确认这几集能落进分组，再放后面批次。

为什么要有这一步：79 集全量 dry 只要 7 秒，成本不在扫描，在返工。
第 1 批发现场次/资产对不上，改一次派工单模板；第 79 集才发现，要改十几集。

用法：
  python -I -X utf8 first_batch_check.py --project "$P" [--eps 1-4] [--json]

返回码：
  0  全过，可以放后面批次
  1  没有硬错，但有脚本替你做的自动判断，需要逐条过目
  2  有硬错，回到派工单/资产表修，不要带 --allow-unresolved 往下走
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# 这三类 flag 是 group_storyboard 的自动判断，不是剧本写定的，必须人工核
GUESS_KEYS = ("按正文改绑", "对不上资产名，按正文选了", "按文本选",
              # 李元袖 G 组稿（group_storyboard.g_main）的自动判断
              "按名称包含对到", "按组内文字选了", "按最近一次往前的状态", "里没有场景，按总表")

# 组号行：G01｜28s｜3-1｜原镜 001—012  28.4s  参考 C001-1,S003-1
GROUP_LINE = re.compile(r"^(G\d+)｜\d+s｜(\d+-\d+)｜")
REF_SID = re.compile(r"\bS\d{3}-\d+\b")


def scene_spread(out):
    """同一场次里各组挂的场景图，分成两类。

    换个场景号（S003-1 / S005-1）= 一场戏在几个房间之间跳，是错的。
    同一场景换个状态（S001-2 / S001-3）= 同场不同阶段，可能正常，只提示不判错。

    return (switch, multi)：switch {beat: [sid…]}，multi {beat: [sid…]}"""
    per = {}
    for ln in out.splitlines():
        m = GROUP_LINE.match(ln.strip())
        if not m:
            continue
        per.setdefault(m.group(2), set()).update(REF_SID.findall(ln))
    switch, multi = {}, {}
    for beat, sids in per.items():
        scenes = {s.split("-")[0] for s in sids}
        if len(scenes) > 1:
            switch[beat] = sorted(sids)
        elif len(sids) > 1:
            multi[beat] = sorted(sids)
    return switch, multi


def run_dry(project, ep):
    r = subprocess.run(
        [sys.executable, "-I", "-X", "utf8",
         os.path.join(HERE, "group_storyboard.py"),
         "--project", project, "--ep", str(ep), "--dry"],
        capture_output=True, text=True, encoding="utf-8")
    return (r.stdout or "") + (r.stderr or "")


def one(project, ep):
    out = run_dry(project, ep)
    m_hard = re.search(r"硬错 (\d+)", out)
    m_cnt = re.search(r"共 (\d+) 镜 → (\d+) 组", out)
    warns = [x.strip()[2:] for x in out.splitlines() if x.strip().startswith("⚠")]
    errs = [x.strip()[2:] for x in out.splitlines() if x.strip().startswith("✗")]
    switch, multi = scene_spread(out)
    return {
        "ep": ep,
        "hard": int(m_hard.group(1)) if m_hard else -1,
        "shots": int(m_cnt.group(1)) if m_cnt else 0,
        "groups": int(m_cnt.group(2)) if m_cnt else 0,
        "guesses": [w for w in warns if any(k in w for k in GUESS_KEYS)],
        "switch": switch,
        "multi": multi,
        "hard_lines": errs,
        "raw_tail": out.strip().splitlines()[-1] if out.strip() else "",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--eps", default="1-4", help="范围，默认 1-4")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    P = os.path.abspath(a.project)
    m = re.match(r"^(\d+)-(\d+)$", a.eps.strip())
    if not m:
        print("✗ --eps 要写成 1-4 这种形式")
        return 2
    lo, hi = int(m.group(1)), int(m.group(2))

    rows = [one(P, ep) for ep in range(lo, hi + 1)]

    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            if r["hard"] < 0:
                print("EP%02d 分组跑不起来：%s" % (r["ep"], r["raw_tail"]))
                continue
            print("EP%02d %2d 镜 %2d 组  硬错 %d  自动判断 %d  同场换景 %d"
                  % (r["ep"], r["shots"], r["groups"], r["hard"],
                     len(r["guesses"]), len(r["switch"])))
            for line in r["hard_lines"]:
                print("    ✗ " + line)
            for beat, sids in r["switch"].items():
                print("    ▲ 场次 %s 换了 %d 个场景：%s" % (beat, len(sids), "、".join(sids)))
            for beat, sids in r["multi"].items():
                print("    · 场次 %s 同场景多态：%s" % (beat, "、".join(sids)))
            for g in r["guesses"]:
                print("    · " + g)

    bad = [r for r in rows if r["hard"] > 0 or r["hard"] < 0]
    guessy = [r for r in rows
              if not (r["hard"] > 0 or r["hard"] < 0) and r["guesses"]]
    spread = [r for r in rows if r["switch"]]

    print()
    if bad:
        print("✗ 有硬错：%s" % "、".join("EP%02d" % r["ep"] for r in bad))
        print("  回到派工单模板（references/10_分镜派工模板.md）或资产表修，不要加 --allow-unresolved 往下走。")
        return 2
    if guessy:
        print("△ 没有硬错，但这几集有脚本替你选的场景/状态：%s"
              % "、".join("EP%02d(%d)" % (r["ep"], len(r["guesses"])) for r in guessy))
        print("  逐条过目：挂错的场景会一路带到视频节点。错了改派工单模板（要求写全场景名）或补资产别名/state。")
        if spread:
            print("  另：%s 同一场次挂了多个场景，先确认这场戏是否真的走位跨房间，再决定要不要收成一张。"
                  % "、".join("EP%02d" % r["ep"] for r in spread))
        return 1
    if spread:
        print("△ 没有自动判断，但 %s 同一场次挂了多个场景，确认是否走位跨房间。"
              % "、".join("EP%02d" % r["ep"] for r in spread))
        return 1
    print("✓ 首批 %d 集全部通过，没有自动判断，可以放后面批次。" % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
