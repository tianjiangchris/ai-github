#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""流程⑤c：整集成片合成（v2 缺 P8 的补口，2026-11-28 按 v1 SOP P8 恢复）

按组号拼接该集**全部已生成**的视频段 → 输出 08_成片/EPxx_成片.mp4 → 校验时长/段数/音轨。

铁律（沿用 manju-pipeline 铁律 8「合成/汇总不做隐含过滤」）：
    已生成的段一律入片、一律上报；缺什么就明确标什么，不按「只拼完整场次」丢段。
    未出片/被隔离的组不入片，但必须在报告里逐条列出，且整集标 incomplete。

用法：
    python -I $S/scripts/merge_episodes.py --project "$P" --ep 5,6          # 只算不拼
    python -I $S/scripts/merge_episodes.py --project "$P" --ep 5 --go       # 真拼
    python -I $S/scripts/merge_episodes.py --project "$P" --ep all --go
选项：
    --tail-carry N   报告里提示接缝处已含 N 秒尾段重叠（只影响说明，不改片）
    --reencode       段参数不一致时强制重编码（默认先试 -c copy，失败再重编码）
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys


def load(P, ep):
    f = os.path.join(P, "_jobs", "ep%02d_video.json" % ep)
    if not os.path.exists(f):
        return None
    d = json.load(io.open(f, encoding="utf-8"))
    return d.get("jobs") or d.get("groups") or []


def gnum(g):
    m = re.search(r"G(\d+)", str(g.get("g") or g.get("gid") or ""))
    return int(m.group(1)) if m else 999


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,codec_name,r_frame_rate,width,height,sample_rate,channels",
                        "-of", "json", path], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return None
    j = json.loads(r.stdout or "{}")
    dur = float((j.get("format") or {}).get("duration") or 0)
    st = j.get("streams") or []
    return {
        "duration": dur,
        "video": [s for s in st if s.get("codec_type") == "video"],
        "audio": [s for s in st if s.get("codec_type") == "audio"],
    }


def sig(info):
    if not info or not info["video"]:
        return None
    v = info["video"][0]
    a = info["audio"][0] if info["audio"] else {}
    return (v.get("codec_name"), v.get("r_frame_rate"), v.get("width"), v.get("height"),
            a.get("codec_name"), a.get("sample_rate"), a.get("channels"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", required=True, help="5,6 或 5-8 或 all")
    ap.add_argument("--go", action="store_true", help="真拼；不带只出计划")
    ap.add_argument("--out-dir", default="08_成片")
    ap.add_argument("--reencode", action="store_true", help="保留参数：现在默认就重编码")
    ap.add_argument("--copy-fast", action="store_true", help="草拼：-c copy 不重编码（SPS 不同会出坏片，仅限自查）")
    ap.add_argument("--tail-carry", type=float, default=0.0)
    a = ap.parse_args()
    P = os.path.abspath(a.project)

    if a.ep.strip().lower() == "all":
        eps = sorted(int(m.group(1)) for m in
                     (re.match(r"EP(\d+)_video\.json$", n) for n in os.listdir(os.path.join(P, "_jobs")))
                     if m)
    else:
        eps = []
        for part in a.ep.replace("，", ",").split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                s, e = part.split("-", 1)
                eps += list(range(int(s), int(e) + 1))
            else:
                eps.append(int(part))

    outdir = os.path.join(P, a.out_dir)
    rc = 0
    for ep in eps:
        jobs = load(P, ep)
        if jobs is None:
            print("EP%02d 没有 ep%02d_video.json，跳过" % (ep, ep))
            rc = 1
            continue
        jobs = sorted(jobs, key=gnum)
        segs, miss = [], []
        for j in jobs:
            g = j.get("g") or j.get("gid")
            if j.get("state") == "generated" and j.get("url"):
                p = os.path.join(outdir, "EP%02d" % ep, "EP%02d_%s.mp4" % (ep, str(g).split("｜")[0].strip()))
                if os.path.exists(p) and os.path.getsize(p) > 0:
                    segs.append((g, p))
                else:
                    miss.append((g, "作业记 generated 但本地文件缺失"))
            else:
                miss.append((g, j.get("state") or "未跑"))
        if not segs:
            print("EP%02d 没有任何可入片的段" % ep)
            rc = 1
            continue

        sigs = {}
        total = 0.0
        for g, p in segs:
            info = probe(p)
            total += info["duration"] if info else 0
            sigs.setdefault(str(sig(info)), []).append(g)
        uniform = len(sigs) == 1
        out = os.path.join(outdir, "EP%02d_成片.mp4" % ep)

        print("EP%02d  段数 %d  合计 %.1f 秒（%.2f 分）" % (ep, len(segs), total, total / 60.0))
        if a.tail_carry:
            print("  接缝处每处含 %.0f 秒尾段重叠（逐段串接得来，通常不外露）" % a.tail_carry)
        if not uniform:
            print("  ⚠ 段参数不一致，按 %s 处理" % ("重编码" if a.reencode else "重编码（自动回退）"))
        for g, why in miss:
            print("  ·  %s 不入片：%s" % (g, why))
        if miss:
            print("  ⚠ 本集不完整：缺 %d 段（上面已逐条列出），不假装完成" % len(miss))
        print("  → %s" % out)
        if not a.go:
            continue

        if not os.path.isdir(os.path.dirname(out)):
            os.makedirs(os.path.dirname(out))
        lst = os.path.join(P, "_jobs", "_concat_ep%02d.txt" % ep)
        with io.open(lst, "w", encoding="utf-8") as f:
            for _, p in segs:
                f.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))

        ok = False
        if uniform and not a.reencode:
            # 2026-12-04：-c copy 在 SPS/PPS 不同的段之间会拼出「时长对、画面静止、尾部无帧」的坏片（实测 EP04），
            # 默认不再走 copy；要快速草拼只能显式 --copy-fast（不保证可播）。
            if getattr(a, "copy_fast", False):
                cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
                       "-i", lst, "-c", "copy", "-movflags", "+faststart", out]
                r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
                ok = r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
        if not ok:
            # 2026-12-04：段参数不一致（混合 24/25/30 fps 等）时，concat demuxer 会拼出静止段/时轴错乱，
            # 改用 concat 滤镜逐段解码再重编码。
            cmd = ["ffmpeg", "-v", "error", "-y"]
            for _, p in segs:
                cmd += ["-i", p]
            fc = "".join("[%d:v][%d:a]" % (i, i) for i in range(len(segs)))
            fc += "concat=n=%d:v=1:a=1[v][a]" % len(segs)
            cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-r", "24", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            ok = r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
            if not ok:
                print("  ✗ 合成失败：%s" % (r.stderr or "").strip()[:240])
                rc = 1
                continue
        try:
            os.remove(lst)
        except OSError:
            pass

        info = probe(out)
        d = info["duration"] if info else 0
        drift = d - total
        print("  校验：成片 %.1f 秒 / 段合计 %.1f 秒 / 偏差 %+.2f 秒" % (d, total, drift))
        print("        视频 %s / 音频 %s / 段数 %d" % (
            "有" if (info and info["video"]) else "无",
            "有" if (info and info["audio"]) else "无", len(segs)))
        if abs(drift) > 0.5:
            print("  ✗ 时长偏差过大，检查段序或丢帧")
            rc = 1
        if not (info and info["audio"]):
            print("  ✗ 成片没有音轨")
            rc = 1

    if not a.go:
        print("\n只是计划，没有拼片。确认后加 --go")
    return rc


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")   # GBK 控制台不再因 ⚠ 崩溃（2026-12-04）
    except Exception:
        pass
    sys.exit(main())
