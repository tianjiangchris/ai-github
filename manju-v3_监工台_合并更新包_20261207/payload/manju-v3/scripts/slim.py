#!/usr/bin/env python3
"""提示词体检：量体量、量重复、量元指令。

为什么要有：提示词膨胀是渐进的，每次只加一两句，看不出来。等发现的时候已经七千多字，
五个「最高优先级」互相抵消，同一条结构写三遍。这个脚本把「膨胀」变成可读的数字。

用法：
  python -I -X utf8 scripts/slim.py <提示词.txt>
  python -I -X utf8 scripts/slim.py <提示词.txt> --baseline 6229

看什么（按重要性排）：
  1. 重复长句 —— 必须是 0。同一句出现两次，模型会在几个版本之间摇摆。
  2. 元指令词 —— 「最高优先级」「必须」「一律」「不许」。超过 8 次就开始互相抵消，
     标了五个最高优先级等于没有优先级。
  3. 英文段占比 —— 中文已经写全的时候，英文整段翻译是纯重复；只该留风格锚点。
  4. 平均句长 —— 超过 38 字，说明一句里塞了太多判断，模型容易只执行前半句。
  5. 负面词条数 —— 超过 40 条，说明在用穷举代替判断；负面词管不住的东西，正面也管不住。

阈值是参考值不是硬门禁：先跑基线，再定这一部剧的线。

2026-12-06（P7）：40 号画报（assemble_poster 拼出来的那种）自动认出来，换用 40 号的线——
  3D 800 字、实拍 620 字（锁死段算在内，「禁止：」负面行不计），超了先砍 ⑩ 再砍 ⑧。
  认法：开头是 40 号 ① 媒介句。也可以 --poster 3d|real 强制指定。
"""
import argparse
import io
import re
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

# 参考阈值（画报类提示词）。比例类按占比，绝对数按字符。
LIMIT = {"chars": 4800, "en_ratio": 0.20, "meta": 8, "sent_len": 38, "neg": 40}
META_WORDS = ["最高优先级", "必须", "一律", "不许", "严禁", "不得", "切记", "务必"]
# 40 号画报：字数上限（不含负面行）
POSTER_CAP = {"3d": 800, "real": 620}
POSTER_HEAD = {"3d": "3D 超写实 CG 角色设定画报", "real": "实拍电影级人像，真人写实照片"}


def poster_kind(t):
    s = t.lstrip()
    return next((k for k, h in POSTER_HEAD.items() if s.startswith(h)), None)


def strip_neg(t):
    """去掉独占一行的「禁止：…」负面行。"""
    return "\n".join(ln for ln in t.split("\n") if not ln.strip().startswith("禁止：")).strip()


def read(path):
    return io.open(path, encoding="utf-8").read()


def segments(t):
    """按段首标记估算六块体量。不追求精确，只要能看出哪块最大。"""
    seg = {"版式/开头": 0, "正文": 0, "负面": 0, "语法锁": 0, "复核": 0, "参数JSON": 0}
    cur = "版式/开头"
    for line in t.split("\n"):
        s = line.strip()
        if not s:
            continue
        if s.startswith("禁止：") or s.startswith("负面"):
            cur = "负面"
        elif s.startswith("【"):
            cur = "语法锁"
        elif s.startswith("{") or s.startswith('"'):
            cur = "参数JSON"
        elif s.startswith(("身材：", "版式：", "面料：", "开衩：", "画质")):
            cur = "复核"
        elif cur in ("版式/开头", "负面", "语法锁", "复核", "参数JSON") and len(s) > 120:
            cur = "正文"
        seg[cur] = seg.get(cur, 0) + len(line)
    return seg


def report(path, baseline=None, poster=None):
    t = read(path)
    n = len(t)
    kind = poster or poster_kind(t)
    pos_len = len(strip_neg(t)) if kind else n
    zh = len(re.findall(r"[\u4e00-\u9fff]", t))
    seg = segments(t)
    en = re.findall(r"[A-Za-z][A-Za-z ,.'\-]{30,}", t)
    en_len = sum(len(x) for x in en)
    sents = [s.strip() for s in re.split(r"[。；\n]", t) if len(s.strip()) > 3]
    long_sents = [s for s in sents if len(s) > 45]
    avg = sum(len(s) for s in sents) / len(sents) if sents else 0
    dup = [(s, c) for s, c in Counter(s.strip() for s in re.split(r"[。；\n]", t) if len(s.strip()) > 14).items() if c > 1]
    neg_block = re.search(r"禁止：(.*?)(?:\n\n|\Z)", t, re.S)
    neg_cnt = len([x for x in re.split(r"[，,]", neg_block.group(1)) if x.strip()]) if neg_block else 0
    meta = {w: t.count(w) for w in META_WORDS if t.count(w)}
    meta_total = sum(meta.values())

    print(f"\n{path}")
    print(f"  总量 {n} 字符｜汉字 {zh}" + (f"｜较基线 {n - baseline:+d}" if baseline else "")
          + (f"｜40 号画报（{'3D' if kind == '3d' else '实拍'}），正向 {pos_len} / 上限 {POSTER_CAP[kind]}" if kind else ""))
    print("\n  分段：")
    for k, v in sorted(seg.items(), key=lambda x: -x[1]):
        if v:
            print(f"    {k:8}{v:6}  {v/n:5.0%}")
    print(f"\n  英文长串 {len(en)} 段 / {en_len} 字符（占 {en_len/n:.0%}）")
    print(f"  平均句长 {avg:.1f} 字｜超 45 字 {len(long_sents)} 句")
    print(f"  负面词 {neg_cnt} 条｜元指令词 {meta_total} 次" + (f"（{'、'.join(f'{k}×{v}' for k,v in meta.items())}）" if meta else ""))
    print(f"  重复长句 {len(dup)} 条")
    for s, c in dup[:5]:
        print(f"    ×{c} {s[:56]}")

    flags = []
    if dup:
        flags.append(f"重复句 {len(dup)} 条：改句要替换，不许追加（FLOW-01）")
    if meta_total > LIMIT["meta"]:
        flags.append(f"元指令词 {meta_total} 次 > {LIMIT['meta']}：标得越多越没有优先级")
    if en_len / n > LIMIT["en_ratio"]:
        flags.append(f"英文段占 {en_len/n:.0%} > {LIMIT['en_ratio']:.0%}：中文写全时英文整段是重复，只留风格锚点")
    if avg > LIMIT["sent_len"]:
        flags.append(f"平均句长 {avg:.0f} > {LIMIT['sent_len']}：一句塞太多判断，拆开")
    if neg_cnt > LIMIT["neg"]:
        flags.append(f"负面词 {neg_cnt} > {LIMIT['neg']}：用穷举代替判断了")
    if kind:
        if pos_len > POSTER_CAP[kind]:
            flags.append(f"画报正向 {pos_len} > {POSTER_CAP[kind]}（不含负面行）：先砍 ⑩ 姿态句，再砍 ⑧ 锚点，锁死段不动")
    elif n > LIMIT["chars"]:
        flags.append(f"总量 {n} > {LIMIT['chars']}：先砍英文段和重复，别砍语法锁")
    print()
    if flags:
        print("  体检：")
        for f in flags:
            print(f"    · {f}")
    else:
        print("  体检：没超参考线")
    return 0


def main():
    ap = argparse.ArgumentParser(description="提示词体检")
    ap.add_argument("file")
    ap.add_argument("--baseline", type=int, default=None, help="上一次的字符数，用来看涨了还是跌了")
    ap.add_argument("--poster", choices=("3d", "real"), default=None,
                    help="按 40 号画报的线查（3D 800 / 实拍 620，不含负面行）；不给时按开头媒介句自动认")
    a = ap.parse_args()
    report(a.file, a.baseline, a.poster)


if __name__ == "__main__":
    main()
