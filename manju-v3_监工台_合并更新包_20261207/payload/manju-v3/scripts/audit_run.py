#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流程监工：只读扫一遍项目，按 SKILL 的硬规则列出「哪里不合规、下一步该干什么」。

2026-11-27 用户提「要不要专门开个监工子 agent」。结论写进 SKILL：不靠盯人，靠可执行检查。
这个脚本就是监工的实体——主会话每个阶段收尾跑一次，独立会话也可以随时跑，零成本、不花积分。

用法：
  python -I audit_run.py --project "$P"          # 体检
  python -I audit_run.py --project "$P" --json   # 机器读

退出码：0 全部通过；1 有必须处理项（✗）；2 只有提醒（⚠）
"""
import argparse
import glob
import io
import json
import os
import re
import re
import sys
import time

_s = sys.stdout
try:
    _s.reconfigure(encoding="utf-8")
except Exception:
    pass


def jload(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def jobs_of(P):
    """[(文件名, jobs)]，跳过临时文件。"""
    out = []
    for f in sorted(glob.glob(os.path.join(P, "_jobs", "*.json"))):
        b = os.path.basename(f)
        if b.startswith("_") or b.endswith(".broken") or b == "_layout.json":
            continue
        d = jload(f)
        if isinstance(d, dict) and isinstance(d.get("jobs"), list):
            out.append((b, d["jobs"]))
    return out


def check(P):
    errs, warns, info = [], [], []
    cfg = jload(os.path.join(P, "_config.json"), {}) or {}
    assets = (jload(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []

    # 1) 失败文件：有没有人被挪进去就不管了
    for f in sorted(glob.glob(os.path.join(P, "_jobs", "*_failed.json"))):
        d = jload(f, {}) or {}
        js = d.get("jobs") or []
        if js:
            errs.append(f"{os.path.basename(f)} 里有 {len(js)} 条失败作业没人管："
                        + "、".join(str(j.get("sid") or j.get("job_id")) for j in js[:6])
                        + "。按「没生成成功必须自动重试」重跑同一节点，最多 3 次。")

    # 2) 空节点：画布上建了、没出图
    for name, js in jobs_of(P):
        empty = [j for j in js if j.get("node_id") and not j.get("url")
                 and (j.get("state") or "") in ("done", "submitted", "submitting", "pending")
                 and not (j.get("out") and os.path.isfile(os.path.join(P, j["out"])))]
        if empty:
            warns.append(f"{name} 有 {len(empty)} 条建了节点但没有图："
                         + "、".join(str(j.get("sid") or j.get("job_id")) for j in empty[:6])
                         + "。用 libtv node <名> -r 重跑。")

    # 3) 提示词与核对
    prompts = {os.path.splitext(os.path.basename(f))[0]
               for f in glob.glob(os.path.join(P, "02_提示词", "*.md"))}
    reviews = {os.path.splitext(os.path.basename(f))[0]
               for f in glob.glob(os.path.join(P, "02_提示词", "_核对", "*.json"))}
    firsts, rests = set(), set()
    LIGHT = ("龙套", "群演")
    for a in assets:
        if a.get("type") == "char" and str(a.get("tier") or "").strip() in LIGHT:
            # 2026-12-07 45 号：龙套/群演设计在 01_总表/轻资产设计.json，没有逐状态 02，
            # 画报/清理版由 build_light_jobs.py 编，不参与「首状态提示词」清单
            continue
        for i, s in enumerate(a.get("states") or []):
            (firsts if i == 0 else rests).add(s["sid"])
    # 45 号分档：全片角色资产都没 tier 时，build_jobs 会回退「主角及主要配角」，
    # 龙套/群演按全规格出图（烧钱）。这里只提醒，不算错。
    _chars = [a for a in assets if a.get("type") == "char"]
    _no_tier = [a for a in _chars if not str(a.get("tier") or "").strip()]
    if _no_tier:
        warns.append(f"45 号分档未做：{len(_no_tier)}/{len(_chars)} 个角色资产没有 tier"
                     f"（{'、'.join(str(a.get('name') or a.get('id')) for a in _no_tier[:6])}）。"
                     "空 tier 会回退主角档，龙套/群演按全规格出图；先跑 asset_tier.py --project <剧> --apply")
    miss_first = sorted(firsts - prompts)
    if miss_first:
        errs.append(f"首状态提示词缺 {len(miss_first)} 条：{miss_first[:6]}。全量出图前必须补齐并通过格式门禁。")
    norev = sorted(prompts - reviews)
    if norev:
        warns.append(f"有 {len(norev)} 条提示词还没核对结论：{norev[:6]}。编译时会被门禁拦住。")

    # 4) 分镜链路断点：brief → seal → groups.json
    sb = os.path.join(P, "_jobs", "storyboard")
    brief = {int(m.group(1)) for f in glob.glob(os.path.join(sb, "EP*.brief.json"))
             for m in [re.search(r"EP(\d+)\.brief\.json$", f)] if m}
    seal = {int(m.group(1)) for f in glob.glob(os.path.join(sb, "EP*.seal.json"))
            for m in [re.search(r"EP(\d+)\.seal\.json$", f)] if m}
    groups = {int(m.group(1)) for f in glob.glob(os.path.join(sb, "EP*.groups.json"))
              for m in [re.search(r"EP(\d+)\.groups\.json$", f)] if m}
    if brief - seal:
        warns.append(f"派了工没封存：{sorted(brief - seal)[:8]}（{len(brief - seal)} 集）。"
                     "全部链返回后跑 seam_check 再 seal --ep all。")
    if seal - groups:
        errs.append(f"已封存但没分组：{sorted(seal - groups)[:8]}（{len(seal - groups)} 集）。"
                    "封存后必须 group_storyboard，否则 coverage 与视频节点拿不到组参考。")
    if seal and not os.path.isfile(os.path.join(P, "01_总表", "空间档案", "scene_coverage.json")):
        warns.append("还没有 scene_coverage.json：场景图阶段还没开始（分镜 + 分组之后才做）。")

    # 4b) 李元袖 G 组稿（real＋16:9）：选型卡归档、站位图 p4s 出图与审查
    lyx_eps, codes = [], {}
    for f in glob.glob(os.path.join(sb, "EP*.groups.json")):
        d = jload(f, {}) or {}
        if d.get("route") != "liyuanxiu":
            continue
        ep_no = int(d.get("ep") or 0)
        lyx_eps.append(ep_no)
        for g in d.get("groups") or []:
            for c in g.get("blocking") or []:
                codes.setdefault((ep_no, c), []).append(g.get("g"))
    if lyx_eps:
        if not os.path.isfile(os.path.join(sb, "选型卡.md")):
            warns.append("李元袖路线没有 _jobs/storyboard/选型卡.md：EP01 前应 storyboard.py pick → pick-adopt 归档一次。")
        p4s = {(j.get("ep"), j.get("code")): j for j in ((jload(os.path.join(P, "_jobs", "p4s.json"), {}) or {}).get("jobs") or [])
               if isinstance(j, dict)}
        no_job = [k for k in codes if k not in p4s]
        unrev = [k for k in codes if k in p4s and p4s[k].get("state") == "done" and not p4s[k].get("visual_verdict")]
        failed = [k for k in codes if k in p4s and p4s[k].get("visual_verdict") == "fail"]
        fmt = lambda ks: "、".join(f"EP{e:02d}·{c}" for e, c in sorted(ks)[:8])
        if no_job:
            warns.append(f"站位图没编作业 {len(no_job)} 张：{fmt(no_job)}。场景终稿 pass 后跑 build_jobs.py --phase p4s --ep all。")
        if unrev:
            warns.append(f"站位图出了没审 {len(unrev)} 张：{fmt(unrev)}。逐张看图后 review.py blocking-visual 登记；没 pass 的不挂。")
        if failed:
            info.append(f"站位图审为 fail {len(failed)} 张（只登记、不自动重出，对应组不挂站位图）：{fmt(failed)}")

    # 5) 画布排布模式与已建节点是否一致
    lay = jload(os.path.join(P, "_jobs", "_layout.json"), {}) or {}
    mode = lay.get("mode")
    has_built = any(j.get("node_id") for _, js in jobs_of(P) for j in js
                    if j.get("type") in ("char", "prop", "scene"))
    if has_built and mode == "blocks":
        warns.append("画布已建过素材节点但排布标成 blocks：新节点会和旧图错位，"
                     "把 _jobs/_layout.json 的 mode 改回 rows。")

    # 6) 视频前置：音色
    epv = glob.glob(os.path.join(P, "_jobs", "ep*_video.json"))
    if epv:
        vj = jload(os.path.join(P, "07_音色", "voices.json"), {}) or {}
        need = vj.get("need") or []
        if need:
            # 样本可能是 .wav（Seed Audio）或 .mp3（MiniMax），按 voices.json 里
            # 已登记的 audio_node 计数才准；旧版只 glob *.mp3，wav 项目会误报 0 条。
            made = [v for v in (vj.get("voices") or {}).values() if v.get("audio_node")]
            if len(made) < len(need):
                warns.append(f"开口角色 {len(need)} 个，音色样本只有 {len(made)} 条：建视频节点前跑 voices.py gate。")
        # 2026-12-01：放行门禁是硬关口。没凭据却已经有成片的组，说明是绕过去跑的（手工 --run 或旧版本）。
        for f in sorted(epv):
            ep_no = int(re.search(r"ep(\d+)_video", os.path.basename(f)).group(1))
            gp = os.path.join(P, "_jobs", f"ep{ep_no:02d}_gate.json")
            gate = jload(gp, {}) or {}
            rec = gate.get("groups") or {}
            ran, ungated = [], []
            for j in (jload(f, {}) or {}).get("jobs") or []:
                if not (j.get("run") and j.get("url")):
                    continue
                ran.append(j.get("g"))
                if j.get("g") not in rec:
                    ungated.append(j.get("g"))
            if ran and not rec:
                warns.append(f"EP{ep_no:02d} 有 {len(ran)} 组已出片，但没有放行凭据 —— 这批是绕开 "
                             "video_gate.py 跑的；补审跑 `video_gate.py --ep {0}`，以后的组必须先 --pass".format(ep_no))
            elif ungated:
                warns.append(f"EP{ep_no:02d} 有 {len(ungated)} 组已出片但不在放行凭据里："
                             f"{'、'.join(ungated[:6])} —— 补审后重写凭据")

    # 7) 预算
    bud = cfg.get("budget_images")
    if bud:
        built = sum(1 for _, js in jobs_of(P) for j in js if j.get("state") == "done" and j.get("node_id"))
        info.append(f"图像预算 {bud} 张，已出 {built} 张（{(built / bud * 100):.0f}%）")

    # 8) 卡住：有 pending 但作业文件很久没动
    newest = 0
    for _, js in jobs_of(P):
        pass
    for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
        newest = max(newest, os.path.getmtime(f))
    pend = sum(1 for _, js in jobs_of(P) for j in js if j.get("state") in ("pending", "submitted"))
    if pend and newest and time.time() - newest > 30 * 60:
        mins = int((time.time() - newest) / 60)
        warns.append(f"还有 {pend} 条待出/在途，但作业文件 {mins} 分钟没更新过——可能已经断了，"
                     "先 reclaim 认领，再继续提交。")

    # 9) 阶段回显：进了分镜段却没记「已读 31 号」，或记下之后 31 号被改过
    #    2026-11-29 切段后加。切段把步骤拆到 references/30、31，漏读不会报错，
    #    只会少做几步——所以由监工在这里点出来，不指望主会话自觉。
    if glob.glob(os.path.join(P, "06_分镜", "EP*.md")):
        stagefile = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "31_分镜成片段.md")
        rep = os.path.join(P, "_jobs", "阶段报告.md")
        want = ""
        if os.path.isfile(stagefile):
            h = __import__("hashlib").sha256(open(stagefile, "rb").read()).hexdigest()[:12]
            want = h
        got = ""
        if os.path.isfile(rep):
            for line in io.open(rep, encoding="utf-8"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if len(cells) >= 3 and cells[0] == "storyboard":
                    got = cells[2]
        if not got:
            warns.append("已经有分镜产出，但没有 `_jobs/阶段报告.md` 的 storyboard 回显——"
                         "无法确认开工前读没读 references/31_分镜成片段.md。补记："
                         "scripts/stage.py record --project \"$P\" --stage storyboard")
        elif want and got != want:
            errs.append(f"阶段回显对不上：记的 31 号是 {got}，现在文件是 {want}——"
                        "分镜段开工后阶段文件被改过，读完再 record 一次，否则按旧规则干的活没人知道。")

    return errs, warns, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    errs, warns, info = check(P)
    if a.json:
        print(json.dumps({"errors": errs, "warnings": warns, "info": info},
                         ensure_ascii=False, indent=1))
    else:
        print(f"监工体检：{os.path.basename(P)}")
        for x in info:
            print("  · " + x)
        if not errs and not warns:
            print("  ✅ 没有不合规项")
        for x in errs:
            print("  ✗ " + x)
        for x in warns:
            print("  ⚠ " + x)
        print(f"\n合计：必须处理 {len(errs)} 条，提醒 {len(warns)} 条")
    return 1 if errs else (2 if warns else 0)


if __name__ == "__main__":
    sys.exit(main())
