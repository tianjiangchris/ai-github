#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""双跑对照：同一剧本、同一 skill、同一项目事实，两条路径各出一稿，比出差异。

用途（2026-11-28 用户定）：改口径、改派工单、换 skill 版本之后，先跑一集对照，
差异在阈值内才往全剧推。2026-11-25 蟹塘 EP01 就是没做这一步，
独立调用 29 镜／120.1 秒、走 manju 51 镜／150.7 秒，差 76%。

用法：
  python -I -X utf8 scripts/dual_run_compare.py --a 独立稿.md --b 工作流稿.md
  # 放宽镜数容差到 20%
  python -I -X utf8 scripts/dual_run_compare.py --a A.md --b B.md --shots-tol 0.20

判据（默认值，可按项目改）：
  镜数差   ≤ 15%
  总秒数差 ≤ 10%
  同镜号正文相似度 < 70% 的镜数，占可比镜数 ≤ 20%

退出码：0 在阈值内；1 超阈值；2 输入缺失或解析不出镜头
"""
import argparse
import difflib
import io
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

SHOT = re.compile(r"^#{2,4}\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒")


def load(path):
    """返回 {镜号: (秒数, 归一化正文)}，按出现顺序。"""
    if not os.path.isfile(path):
        return None
    raw = io.open(path, encoding="utf-8").read()
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import liyuanxiu as LY
    if LY.is_liyuanxiu(raw):
        # 李元袖 G 组稿：镜号＝全集连续镜号，正文＝镜头行原文
        return {sh["seq"]: (f"{sh['sec']:g}", re.sub(r"\s+", "", sh["text"]))
                for g in LY.parse(raw)["groups"] for sh in g["shots"]}
    # 站位小节写给站位图，不是分镜正文：不进逐镜比对（2026-12-03）
    import blocking as _BK
    lines = _BK.strip(raw.split("\n"))
    shots, cur, buf = {}, None, []

    def flush():
        if cur is not None:
            body = "".join(x.strip() for x in buf)
            body = re.sub(r"\s+", "", body)
            shots[cur] = (buf[0], body)

    for ln in lines:
        s = ln.strip()
        m = SHOT.match(s)
        if m:
            flush()
            cur, buf = int(m.group(1)), [m.group(2)]
            continue
        if s.startswith("# ") and not s.startswith("# 《"):
            flush()
            cur, buf = None, []
            continue
        if cur is not None and s:
            buf.append(s)
    flush()
    return shots


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True, help="独立调用的稿")
    ap.add_argument("--b", required=True, help="走工作流的稿")
    ap.add_argument("--shots-tol", type=float, default=0.15)
    ap.add_argument("--secs-tol", type=float, default=0.10)
    ap.add_argument("--text-sim", type=float, default=0.70, help="低于这个相似度算改写")
    ap.add_argument("--diff-ratio", type=float, default=0.20, help="改写的镜最多占可比镜数的比例")
    a = ap.parse_args()

    A, B = load(a.a), load(a.b)
    if A is None or B is None:
        print("缺输入：%s" % (a.a if A is None else a.b))
        return 2
    if not A or not B:
        print("解析不出镜头标题（要 `### 镜头001｜2.5秒｜近景` 这种）")
        return 2

    na, nb = len(A), len(B)
    sa = round(sum(float(v[0]) for v in A.values()), 1)
    sb = round(sum(float(v[0]) for v in B.values()), 1)
    d_shots = abs(nb - na) / na
    d_secs = abs(sb - sa) / sa if sa else 0

    both = sorted(set(A) & set(B))
    changed, missing, extra = [], sorted(set(A) - set(B)), sorted(set(B) - set(A))
    for n in both:
        r = difflib.SequenceMatcher(None, A[n][1], B[n][1]).ratio()
        if r < a.text_sim:
            changed.append((n, r))
    ratio = len(changed) / len(both) if both else 0

    print("=" * 60)
    print("双跑对照")
    print("=" * 60)
    print("  A 独立调用   %3d 镜  %6.1f 秒" % (na, sa))
    print("  B 工作流     %3d 镜  %6.1f 秒" % (nb, sb))
    print("  镜数差       %+.1f%%   （阈值 ±%.0f%%）" % ((nb - na) / na * 100, a.shots_tol * 100))
    print("  秒数差       %+.1f%%   （阈值 ±%.0f%%）" % ((sb - sa) / sa * 100 if sa else 0, a.secs_tol * 100))
    print("  可比镜       %3d 个，其中正文改写 %d 个（%.0f%%，阈值 %.0f%%）"
          % (len(both), len(changed), ratio * 100, a.diff_ratio * 100))
    if missing:
        print("  只在 A 有    %s" % "、".join("镜%03d" % n for n in missing[:12]))
    if extra:
        print("  只在 B 有    %s" % "、".join("镜%03d" % n for n in extra[:12]))
    if changed:
        print("  改写最多     %s" % "、".join("镜%03d(%.0f%%)" % (n, r * 100) for n, r in changed[:8]))

    bad = []
    if d_shots > a.shots_tol:
        bad.append("镜数差 %.0f%% 超 %.0f%%" % (d_shots * 100, a.shots_tol * 100))
    if d_secs > a.secs_tol:
        bad.append("秒数差 %.0f%% 超 %.0f%%" % (d_secs * 100, a.secs_tol * 100))
    if ratio > a.diff_ratio:
        bad.append("改写占比 %.0f%% 超 %.0f%%" % (ratio * 100, a.diff_ratio * 100))
    if missing or extra:
        bad.append("镜号覆盖不一致（A 缺 %d、B 缺 %d）" % (len(extra), len(missing)))

    print("-" * 60)
    if bad:
        print("✗ 超阈值，不要往全剧推：" + "；".join(bad))
        return 1
    print("✓ 在阈值内")
    return 0


if __name__ == "__main__":
    sys.exit(main())
