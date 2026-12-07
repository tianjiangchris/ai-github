#!/usr/bin/env python3
"""阶段交接：记「已读哪份阶段文件」，并校验它没被改过。

为什么要这个：SKILL.md 拆成「常驻 + 资产段 + 分镜段」之后，做到 ④ 时必须真去读
`references/31_分镜成片段.md`。光在文档里写「读它」不算数——今天已经出现过文档写停用、
代码还在读的错位。这里把「读过」落成一条带 sha256 的记录，文件一改就对不上。

用法：
  python -I -X utf8 stage.py record --project "$P" --stage storyboard --read references/31_分镜成片段.md
  python -I -X utf8 stage.py check  --project "$P" --stage storyboard
  python -I -X utf8 stage.py show   --project "$P"

返回码：check 0 = 已读且文件未变；1 = 没记录或记录对不上。
"""
import argparse
import hashlib
import io
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
S = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(S)
REPORT = "阶段报告.md"
KNOWN = {
    "assets": "references/30_资产阶段.md",
    "storyboard": "references/31_分镜成片段.md",
}


def report_path(P):
    return os.path.join(P, "_jobs", REPORT)


def sha12(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:12]


def read_rows(P):
    p = report_path(P)
    if not os.path.isfile(p):
        return []
    rows = []
    for line in io.open(p, encoding="utf-8"):
        t = line.strip()
        if t.startswith("|") and t.count("|") >= 5 and not set(t) <= set("|- "):
            cells = [c.strip() for c in t.strip("|").split("|")]
            if len(cells) >= 4 and cells[0] not in ("阶段", "---"):
                rows.append(cells)
    return rows


def write_rows(P, rows):
    p = report_path(P)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    out = ["# 阶段报告", "",
           "每次进新阶段时由 `scripts/stage.py record` 追加一行；`check` 按 sha256 校验文件没被改过。", "",
           "| 阶段 | 已读文件 | sha256 | 时间 |", "|---|---|---|---|"]
    for r in rows:
        out.append("| " + " | ".join(r[:4]) + " |")
    io.open(p, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("record", "check"):
        p = sub.add_parser(name)
        p.add_argument("--project", required=True)
        p.add_argument("--stage", default="storyboard", choices=sorted(KNOWN))
        p.add_argument("--read", default="", help="相对 skill 根的文件路径；缺省取该阶段的固定文件")
    p = sub.add_parser("show")
    p.add_argument("--project", required=True)
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    if not os.path.isdir(P):
        sys.exit(f"⛔ 项目目录不存在：{P}")

    if a.cmd == "show":
        rows = read_rows(P)
        if not rows:
            print("没有阶段记录（还没进过任何阶段）")
        for r in rows:
            print("  ".join(r[:4]))
        return 0

    rel = (getattr(a, "read", "") or KNOWN[a.stage]).replace("\\", "/")
    f = os.path.join(SKILL, rel.replace("/", os.sep))
    if not os.path.isfile(f):
        sys.exit(f"⛔ skill 里没有这份文件：{rel}")
    cur = sha12(f)
    rows = read_rows(P)

    if a.cmd == "record":
        rows = [r for r in rows if r[0] != a.stage]
        rows.append([a.stage, rel, cur, time.strftime("%Y-%m-%d %H:%M")])
        write_rows(P, rows)
        print(f"已记录：{a.stage} → {rel}（sha256 {cur}）")
        print(f"报告：{report_path(P)}")
        return 0

    hit = [r for r in rows if r[0] == a.stage]
    if not hit:
        sys.exit(f"⛔ {a.stage} 阶段没有已读记录。先读 {rel}，再跑：\n"
                 f"   python -I -X utf8 {os.path.join(S, 'stage.py')} record --project \"{P}\" --stage {a.stage}")
    got = hit[-1][2]
    if got != cur:
        sys.exit(f"⛔ 已读记录对不上：记的是 {got}，{rel} 现在是 {cur}。\n"
                 "   阶段文件在你读过之后被改过，重读一遍再 record。")
    print(f"✓ {a.stage} 阶段已读 {rel}（sha256 {cur}，{hit[-1][3]}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
