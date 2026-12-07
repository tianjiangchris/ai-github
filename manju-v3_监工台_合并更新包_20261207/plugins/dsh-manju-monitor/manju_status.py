#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""漫剧监控扫描（只读）

manju-v2 已停用下线；本扫描按项目目录硬扫，manju-v3 项目（01_总表 / 02_提示词 /
03_设定图 / 04_精修 / 05_多状态 / 06_分镜 / _jobs / _审查 / 08_成片）同样适用，
旧 v2 项目存档也照常读。

按用户定的 8 个区扫描 project，产出：
  <project>/_监控/status.json    机器读，后续工作台插件直接消费
  <project>/_监控/status.html    人工预览（相对路径引图，用浏览器打开）

8 个区（顺序固定）：
  ① 角色资产文生图提示词卡 + 全量分镜脚本卡
  ② 角色资产（多状态区分；一次性角色不区分；可点开对应提示词）
  ③ 道具资产
  ④ 场景资产
  ⑤ 资产阶段问题清单
  ⑥ 视频产出物（按集、按幕区分）
  ⑦ 成片阶段问题清单
  ⑧ 成片提取区

用法：
  python -I manju_status.py --project "D:\\漫剧项目\\换颜" --ensure-dirs
  python -I manju_status.py --root "D:\\漫剧项目" --all --ensure-dirs
  python -I manju_status.py --project <P> --no-html
"""
import argparse
import html
import io
import json
import os
import re
import sys
import time
from datetime import datetime

SID_RE = re.compile(r"^(?P<sid>[CSPO]\d{3}-\d+)(?P<tag>.*)$")
EP_FILE_RE = re.compile(r"^EP(\d{2,3})\.md$", re.I)
JOB_EP_RE = re.compile(r"^ep(\d{2,3})_video\.json$", re.I)
SCENE_RE = re.compile(r"\b(\d+-\d+)\b")

SECTION_DEF = [
    ("s1_prompts", "① 角色资产文生图提示词卡 / 全量分镜脚本卡",
     ["02_提示词", "02_提示词/_核对", "06_分镜"]),
    ("s2_char_assets", "② 角色资产",
     ["03_设定图", "04_精修", "05_多状态"]),
    ("s3_prop_assets", "③ 道具资产",
     ["03_设定图", "05_多状态"]),
    ("s4_scene_assets", "④ 场景资产",
     ["03_设定图", "05_多状态/_多角度", "01_总表/空间档案"]),
    ("s5_asset_issues", "⑤ 资产阶段问题清单",
     ["_审查"]),
    ("s6_video_outputs", "⑥ 视频产出物摆放区",
     ["08_成片", "08_成片/_尾段"]),
    ("s7_video_issues", "⑦ 成片阶段问题清单",
     ["08_成片/_核对"]),
    ("s8_final_outputs", "⑧ 成片提取区",
     ["08_成片/成片"]),
]
SECTION_KEYS = [s[0] for s in SECTION_DEF]
SECTION_TITLES = {s[0]: s[1] for s in SECTION_DEF}
SECTION_DIRS = {s[0]: s[2] for s in SECTION_DEF}


def read_json(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def read_text(p):
    try:
        raw = io.open(p, "rb").read()
    except OSError:
        return ""
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def rel(project, path):
    return os.path.relpath(path, project).replace("\\", "/")


def scan_images(project):
    """返回 {sid: {"03": [...], "04": [...], "05": [...], "angles": [...]}}，值为相对路径列表。"""
    idx = {}

    def put(sid, bucket, p):
        idx.setdefault(sid, {"03": [], "04": [], "05": [], "angles": []})[bucket].append(rel(project, p))

    for d, bucket in (("03_设定图", "03"), ("04_精修", "04")):
        dp = os.path.join(project, d)
        if not os.path.isdir(dp):
            continue
        for name in os.listdir(dp):
            m = SID_RE.match(name)
            if m and os.path.isfile(os.path.join(dp, name)):
                put(m.group("sid"), bucket, os.path.join(dp, name))

    p5 = os.path.join(project, "05_多状态")
    if os.path.isdir(p5):
        for name in os.listdir(p5):
            full = os.path.join(p5, name)
            if not os.path.isfile(full):
                continue
            m = SID_RE.match(name)
            if m:
                put(m.group("sid"), "05", full)
        ang = os.path.join(p5, "_多角度")
        if os.path.isdir(ang):
            for name in os.listdir(ang):
                m = SID_RE.match(name)
                if m and os.path.isfile(os.path.join(ang, name)):
                    put(m.group("sid"), "angles", os.path.join(ang, name))
    return idx


def scan_prompts(project):
    """02_提示词 下的状态提示词与核对结论。"""
    out = {}
    pdir = os.path.join(project, "02_提示词")
    if not os.path.isdir(pdir):
        return out
    for name in sorted(os.listdir(pdir)):
        m = SID_RE.match(name)
        if not m or not name.lower().endswith(".md"):
            continue
        sid = m.group("sid")
        chk = read_json(os.path.join(pdir, "_核对", sid + ".json"))
        out[sid] = {
            "file": rel(project, os.path.join(pdir, name)),
            "checked": bool(chk),
            "verdict": (chk or {}).get("verdict"),
            "issues": len((chk or {}).get("issues") or []),
            "inferences": len((chk or {}).get("inferences") or []),
        }
    return out


G_GROUP_RE = re.compile(r"^###\s*G\d+\s*[｜|]", re.M)
G_SCENE_RE = re.compile(r"^###\s*(\d+-\d+)\s+(.+?)\s*$", re.M)
G_SHOT_RE = re.compile(r"^镜头\s*\d+\s*[（(]\s*([\d.]+)\s*[–—\-~～至到]\s*([\d.]+)\s*秒?\s*[）)]", re.M)


def scan_storyboards(project):
    d = os.path.join(project, "06_分镜")
    eps = {}
    if not os.path.isdir(d):
        return eps
    for name in sorted(os.listdir(d)):
        full = os.path.join(d, name)
        if not os.path.isfile(full) or not name.lower().endswith(".md"):
            continue
        m = EP_FILE_RE.match(name)
        if m:
            text = read_text(full)
            ep = "EP" + m.group(1).zfill(2)
            # 李元袖 G 组稿（real 16:9）：### G1｜… + 镜头N（a–b秒）
            if G_GROUP_RE.search(text) and "【生成需求】" in text:
                groups = G_GROUP_RE.findall(text)
                scenes = [f"{a} {b}" for a, b in G_SCENE_RE.findall(text)]
                shots = G_SHOT_RE.findall(text)
                cur = 0.0
                total = 0.0
                for line in text.splitlines():
                    s = line.strip()
                    if G_GROUP_RE.match(s):
                        total += cur
                        cur = 0.0
                        continue
                    sm = G_SHOT_RE.match(s)
                    if sm:
                        cur = max(cur, float(sm.group(2)))
                total = round(total + cur, 1)
                seal = os.path.join(project, "_jobs", "storyboard", f"{ep}.seal.json")
                eps[ep] = {
                    "ep": ep,
                    "file": rel(project, full),
                    "segments": len(groups),
                    "scenes": scenes,
                    "shots": len(shots),
                    "seconds": total,
                    "sealed": os.path.isfile(seal),
                    "size": os.path.getsize(full),
                    "mtime": int(os.path.getmtime(full)),
                }
                continue
            # 新版段头 `## 段01｜1-1 场景｜22s｜镜001–004`；旧版场头 `## 1-1 夜 山顶`
            scenes = re.findall(r"^##\s*(?:段\s*\d+\s*[｜|])?\s*(\d+-\d+)\b", text, re.M)
            segs = re.findall(r"^##\s*段", text, re.M)
            shot_nums = re.findall(r"镜\s*(\d{2,4})", text)
            eps[ep] = {
                "ep": ep,
                "file": rel(project, full),
                "segments": len(scenes) if scenes else len(segs),
                "scenes": scenes,
                "shots": len(set(shot_nums)),
                "size": os.path.getsize(full),
                "mtime": int(os.path.getmtime(full)),
            }
    return eps


def scan_video_jobs(project, storyboards=None):
    """按集聚合视频作业：{EP01: {"scenes": {1-1: [job,...]}, ...}}

    老作业文件只有顶层 state/run，逐条没有；缺场次时按分镜场头顺序回填。
    """
    out = {}
    jdir = os.path.join(project, "_jobs")
    if not os.path.isdir(jdir):
        return out
    for name in sorted(os.listdir(jdir)):
        m = JOB_EP_RE.match(name)
        if not m:
            continue
        ep = "EP" + m.group(1).zfill(2)
        data = read_json(os.path.join(jdir, name), {}) or {}
        top_state = data.get("state")
        top_run = data.get("run")
        sb_scenes = (storyboards or {}).get(ep, {}).get("scenes") or []
        for i, j in enumerate(data.get("jobs") or []):
            nm = j.get("name") or ""
            scene = "未标场次"
            sm = re.search(r"\s(\d+-\d+)(?:\s|$)", nm.replace(ep + "-", " "))
            if sm:
                scene = sm.group(1)
            elif i < len(sb_scenes):
                scene = sb_scenes[i]
            state = j.get("state") or top_state
            if not state:
                state = "generated" if j.get("url") else "node_ready"
            item = {
                "group": j.get("g"),
                "name": nm,
                "dur": j.get("dur"),
                "state": state,
                "run": j.get("run", top_run),
                "node": j.get("node"),
                "url": j.get("url"),
            }
            out.setdefault(ep, {}).setdefault(scene, []).append(item)
    return out


def scan_output_files(project):
    """08_成片 下的 mp4：分集成片（EPxx/）与成片提取区（成片/）。"""
    per_ep = {}
    root = os.path.join(project, "08_成片")
    if not os.path.isdir(root):
        return per_ep
    for name in os.listdir(root):
        full = os.path.join(root, name)
        if os.path.isfile(full) and name.lower().endswith((".mp4", ".mov")):
            ep = "EP" + name[2:4] if name.upper().startswith("EP") else "未分集"
            per_ep.setdefault(ep, []).append(rel(project, full))
        elif os.path.isdir(full) and re.match(r"^EP\d+$", name, re.I):
            for f in sorted(os.listdir(full)):
                if f.lower().endswith((".mp4", ".mov")):
                    per_ep.setdefault(name.upper(), []).append(rel(project, os.path.join(full, f)))
    return per_ep


def scan_final_outputs(project):
    out = []
    for sub in ("08_成片/成片", "08_成片"):
        d = os.path.join(project, sub)
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            full = os.path.join(d, name)
            if os.path.isfile(full) and name.lower().endswith((".mp4", ".mov", ".zip")):
                if sub == "08_成片" and re.match(r"^EP\d+_G\d+", name, re.I):
                    continue
                out.append({"file": rel(project, full), "size": os.path.getsize(full),
                            "mtime": int(os.path.getmtime(full))})
    return out


def scan_asset_issues(project):
    issues = []
    p = os.path.join(project, "_审查", "出图问题.json")
    data = read_json(p, [])
    if isinstance(data, list):
        for it in data:
            issues.append({"sid": it.get("sid"), "phase": it.get("phase"),
                           "level": it.get("level"), "issue": it.get("issue"),
                           "source": "_审查/出图问题.json"})
    failed = []
    jdir = os.path.join(project, "_jobs")
    if os.path.isdir(jdir):
        for name in sorted(os.listdir(jdir)):
            if not name.endswith(".json"):
                continue
            data = read_json(os.path.join(jdir, name), {}) or {}
            if not isinstance(data, dict):
                continue  # 有些作业文件是数组（如 _layout.json），不是作业台账
            for j in data.get("jobs") or []:
                st = j.get("state")
                if st in ("failed", "skipped", "stale"):
                    failed.append({"sid": j.get("sid"), "phase": j.get("phase"),
                                   "state": st, "file": "_jobs/" + name,
                                   "error": j.get("error")})
    return issues, failed


def scan_video_issues(project, video_jobs):
    rows = []
    d = os.path.join(project, "08_成片", "_核对")
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            if not name.endswith(".json"):
                continue
            data = read_json(os.path.join(d, name))
            items = data if isinstance(data, list) else (data or {}).get("issues") or []
            for it in items:
                rows.append({"ep": name.replace("_视频问题.json", ""),
                             "group": it.get("group") or it.get("g") or it.get("段"),
                             "sec": it.get("sec") or it.get("second"),
                             "issue": it.get("issue"), "source": "08_成片/_核对/" + name})
    for ep, scenes in video_jobs.items():
        for scene, jobs in scenes.items():
            for j in jobs:
                if j.get("state") == "run_failed":
                    rows.append({"ep": ep, "group": j.get("group"), "sec": None,
                                 "issue": "视频生成失败（平台报错，已记 run_failed）",
                                 "source": "_jobs/" + ep.lower() + "_video.json"})
    return rows


def build(project, ensure_dirs=False, with_html=True):
    cfg = read_json(os.path.join(project, "_config.json"), {}) or {}
    assets = read_json(os.path.join(project, "01_总表", "assets.json"), {}) or {}
    prompts = scan_prompts(project)
    images = scan_images(project)
    storyboards = scan_storyboards(project)
    video_jobs = scan_video_jobs(project, storyboards)
    out_files = scan_output_files(project)
    final_files = scan_final_outputs(project)
    asset_issues, failed_jobs = scan_asset_issues(project)
    video_issues = scan_video_issues(project, video_jobs)

    folders = {}
    for key in SECTION_KEYS:
        for d in SECTION_DIRS[key]:
            full = os.path.join(project, d)
            if ensure_dirs and not os.path.isdir(full):
                os.makedirs(full, exist_ok=True)
            folders.setdefault(key, []).append(
                {"path": d, "exists": os.path.isdir(full)})

    def asset_list(kind):
        rows = []
        for a in assets.get("assets") or []:
            if a.get("type") != kind:
                continue
            states = []
            for st in a.get("states") or []:
                sid = st.get("sid") or (a.get("id") + "-1")
                pr = prompts.get(sid, {})
                states.append({
                    "sid": sid,
                    "label": st.get("label"),
                    "beats": st.get("beats") or [],
                    "change": st.get("change"),
                    "prompt": pr.get("file"),
                    "checked": pr.get("checked", False),
                    "verdict": pr.get("verdict"),
                    "images": images.get(sid, {}),
                    "folder": os.path.dirname(pr.get("file")) if pr.get("file") else None,
                })
            rows.append({
                "id": a.get("id"), "name": a.get("name"), "grade": a.get("grade"),
                "aliases": a.get("aliases") or [], "states": states,
                "multi": len(states) > 1,
                "state_count": len(states),
            })
        return rows

    chars = asset_list("char")
    props = asset_list("prop")
    scenes = asset_list("scene")

    # 场景补平面图（空间档案目录里的 <sid>_平面图.png）
    space_dir = os.path.join(project, "01_总表", "空间档案")
    for sc in scenes:
        for st in sc["states"]:
            sid = st["sid"]
            for suffix in ("_平面图.png", "_图例.png"):
                p = os.path.join(space_dir, sid + suffix)
                if os.path.isfile(p):
                    st["images"].setdefault("plan", []).append(rel(project, p))
        sc["space_archive"] = os.path.isfile(os.path.join(space_dir, (sc.get("id") or "") + ".json"))

    # 无 assets.json 时回落到提示词文件名
    if not assets.get("assets"):
        for sid in prompts:
            kind = {"C": "char", "S": "scene", "P": "prop"}.get(sid[0], "other")
            bucket = {"char": chars, "scene": scenes, "prop": props}.get(kind)
            if bucket is None:
                continue
            aid = sid.split("-")[0]
            row = next((r for r in bucket if r["id"] == aid), None)
            if row is None:
                row = {"id": aid, "name": aid, "grade": None, "aliases": [],
                       "states": [], "multi": False, "state_count": 0}
                bucket.append(row)
            row["states"].append({"sid": sid, "label": None, "beats": [],
                                  "change": None, "prompt": prompts[sid]["file"],
                                  "checked": prompts[sid]["checked"],
                                  "verdict": prompts[sid]["verdict"],
                                  "images": images.get(sid, {}),
                                  "folder": "02_提示词"})

    sections = {
        "s1_prompts": {
            "chars": [{
                "id": c["id"], "name": c["name"], "grade": c["grade"],
                "states": c["states"], "folder": "02_提示词",
            } for c in chars],
            "storyboards": sorted(storyboards.values(), key=lambda x: x.get("ep", "")),
            "folders": folders["s1_prompts"],
        },
        "s2_char_assets": {"items": chars, "folders": folders["s2_char_assets"]},
        "s3_prop_assets": {"items": props, "folders": folders["s3_prop_assets"]},
        "s4_scene_assets": {"items": scenes, "folders": folders["s4_scene_assets"]},
        "s5_asset_issues": {"issues": asset_issues, "failed_jobs": failed_jobs,
                            "trial_verdict": read_json(os.path.join(project, "_jobs", "trial_verdict.json")),
                            "folders": folders["s5_asset_issues"]},
        "s6_video_outputs": {
            "episodes": [{"ep": ep, "scenes": [{"scene": sc, "jobs": js} for sc, js in sorted(v.items())],
                          "files": out_files.get(ep, [])}
                         for ep, v in sorted(video_jobs.items())],
            "folders": folders["s6_video_outputs"],
        },
        "s7_video_issues": {"issues": video_issues, "folders": folders["s7_video_issues"]},
        "s8_final_outputs": {"files": final_files, "folders": folders["s8_final_outputs"]},
    }

    # 统计
    all_states = sum(len(c["states"]) for c in chars + props + scenes)
    prompted = sum(1 for c in chars + props + scenes for s in c["states"] if s["prompt"])
    checked = sum(1 for c in chars + props + scenes for s in c["states"] if s["checked"])
    img_count = sum(len(v["03"]) + len(v["04"]) + len(v["05"]) + len(v["angles"]) for v in images.values())
    video_states = {}
    for scenes_ in video_jobs.values():
        for jobs in scenes_.values():
            for j in jobs:
                video_states[j.get("state")] = video_states.get(j.get("state"), 0) + 1

    status = {
        "schema": "manju-v2-monitor/1",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "project": {
            "name": cfg.get("title") or os.path.basename(project),
            "path": project,
            "stage": cfg.get("stage"),
            "style": cfg.get("style"),
            "aspect": cfg.get("aspect"),
            "genre": cfg.get("genre"),
            "budget_images": cfg.get("budget_images"),
            "video": cfg.get("video"),
            "script_sha256": cfg.get("script_sha256"),
            "libtv_project": cfg.get("libtv_project"),
        },
        "summary": {
            "assets": {"char": len(chars), "prop": len(props), "scene": len(scenes)},
            "states": all_states, "prompts": prompted, "checked": checked,
            "images": img_count,
            "storyboards": len(storyboards),
            "video_groups": video_states,
            "asset_issues": len(asset_issues), "video_issues": len(video_issues),
            "failed_jobs": len(failed_jobs),
            "final_files": len(final_files),
        },
        "sections": [{"key": k, "no": i + 1, "title": SECTION_TITLES[k],
                      "data": sections[k]} for i, k in enumerate(SECTION_KEYS)],
    }

    outdir = os.path.join(project, "_监控")
    os.makedirs(outdir, exist_ok=True)
    json_path = os.path.join(outdir, "status.json")
    with io.open(json_path, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
    html_path = None
    if with_html:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import render_pages
        html_path = render_pages.write_pages(status, project, outdir)
    return status, json_path, html_path


def esc(v):
    return html.escape("" if v is None else str(v))


def render_html(st):
    p = st["project"]
    s = st["summary"]

    def files_block(files):
        if not files:
            return '<div class="empty">暂无</div>'
        rows = "".join(
            '<div class="file"><span class="mono">%s</span><span class="muted">%.1f MB</span></div>'
            % (esc(f), (os.path.getsize(os.path.join(p["path"], f)) if os.path.isfile(os.path.join(p["path"], f)) else 0) / 1048576)
            for f in files)
        return rows

    def img_thumb(project, relpath, label=None):
        if not relpath:
            return ""
        return ('<figure><img loading="lazy" src="../%s"><figcaption>%s</figcaption></figure>'
                % (esc(relpath), esc(label or os.path.basename(relpath))))

    def state_card(project, stt, multi):
        imgs = stt["images"]
        thumbs = "".join(img_thumb(project, x) for x in (imgs.get("03") or []) + (imgs.get("04") or []) + (imgs.get("05") or []))
        if imgs.get("plan"):
            thumbs += "".join(
                img_thumb(project, x, "图例" if os.path.basename(x).endswith("_图例.png") else "平面图")
                for x in imgs["plan"])
        if imgs.get("angles"):
            thumbs += "".join(img_thumb(project, x) for x in imgs["angles"])
        prompt_link = ('<a class="btn" href="../%s" target="_blank">提示词</a>' % esc(stt["prompt"])) if stt["prompt"] else '<span class="muted">无提示词</span>'
        chk = "已核对" if stt["checked"] else "未核对"
        chk_cls = "ok" if stt.get("verdict") == "pass" else ("bad" if stt["checked"] else "warn")
        label = stt.get("label") or stt["sid"]
        return ('<div class="state"><div class="state-head"><b>%s</b> <span class="muted">%s</span>'
                '<span class="badge %s">%s</span>%s</div>%s</div>'
                % (esc(stt["sid"]), esc(label), chk_cls, esc(chk), prompt_link, thumbs))

    def asset_card(a, kind):
        states = a["states"]
        if kind == "char":
            body = "".join(state_card(p["path"], x, a["multi"]) for x in states) if a["multi"] else (state_card(p["path"], states[0], False) if states else "")
        else:
            body = "".join(state_card(p["path"], x, a["multi"]) for x in states)
        return ('<div class="card"><div class="card-head"><h3>%s <span class="muted">%s</span></h3>'
                '<div class="muted">%s · %d 状态</div></div>%s'
                '<div class="card-foot"><a class="btn" href="file:///%s">打开文件夹</a></div></div>'
                % (esc(a["id"]), esc(a["name"]), esc(a.get("grade") or ""), len(states),
                   body or '<div class="empty">暂无资产图</div>', esc(os.path.join(p["path"], "03_设定图"))))

    sec = {x["key"]: x for x in st["sections"]}
    s1 = sec["s1_prompts"]["data"]
    s2 = sec["s2_char_assets"]["data"]
    s3 = sec["s3_prop_assets"]["data"]
    s4 = sec["s4_scene_assets"]["data"]
    s5 = sec["s5_asset_issues"]["data"]
    s6 = sec["s6_video_outputs"]["data"]
    s7 = sec["s7_video_issues"]["data"]
    s8 = sec["s8_final_outputs"]["data"]

    char_prompt_cards = "".join(
        '<div class="card"><div class="card-head"><h3>%s <span class="muted">%s</span></h3><div class="muted">%s 级</div></div>%s</div>'
        % (esc(c["id"]), esc(c["name"]), esc(c.get("grade") or "-"),
           "".join('<div class="chip">%s <span class="muted">%s</span> %s %s</div>'
                   % (esc(x["sid"]), esc(x.get("label") or ""),
                      '<span class="badge %s">%s</span>' % (
                          "ok" if x.get("verdict") == "pass" else ("bad" if x.get("checked") else "warn"),
                          "已核对" if x.get("checked") else "未核对"),
                      ('<a class="link" href="../%s" target="_blank">打开提示词</a>' % esc(x["prompt"])) if x.get("prompt") else '<span class="bad">缺提示词</span>')
                   for x in c["states"]))
        for c in s1["chars"])

    story_cards = "".join(
        '<div class="card"><div class="card-head"><h3>%s</h3><div class="muted">%s 段 / %s 镜</div></div>'
        '<div class="muted mono">%s</div>'
        '<div class="card-foot">%s <a class="btn" href="file:///%s">打开文件夹</a></div></div>'
        % (esc(e.get("ep")), esc(e.get("segments") or 0), esc(e.get("shots") or 0), esc(e.get("file")),
           ('<a class="btn" href="../%s" target="_blank">分镜</a>' % esc(e.get("file"))) if e.get("file") else "",
           esc(os.path.join(p["path"], "06_分镜")))
        for e in s1["storyboards"])

    video_cards = ""
    for ep in s6["episodes"]:
        scenes = "".join(
            '<div class="scene"><div class="scene-head">幕 %s</div>%s</div>'
            % (esc(sc["scene"]),
               "".join('<div class="job"><b>%s</b> <span class="muted">%s</span><span class="badge %s">%s</span></div>'
                       % (esc(j.get("group")), esc(j.get("name")), "ok" if j.get("state") == "generated" else ("warn" if j.get("state") == "node_ready" else "bad"), esc(j.get("state")))
                       for j in sc["jobs"]))
            for sc in ep["scenes"])
        video_cards += ('<div class="card"><div class="card-head"><h3>%s</h3><div class="muted">%d 组</div></div>%s'
                        '<div class="card-foot">%s</div></div>'
                        % (esc(ep["ep"]), sum(len(x["jobs"]) for x in ep["scenes"]), scenes,
                           " ".join('<span class="mono">%s</span>' % esc(f) for f in ep.get("files") or []) or '<span class="muted">本地暂无 mp4</span>'))

    issue_rows = "".join(
        '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
        % (esc(i.get("sid")), esc(i.get("phase")), esc(i.get("level")), esc(i.get("issue")))
        for i in s5["issues"])
    failed_rows = "".join(
        '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
        % (esc(j.get("sid")), esc(j.get("phase")), esc(j.get("state")), esc(j.get("file")))
        for j in s5["failed_jobs"])
    video_issue_rows = "".join(
        '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
        % (esc(i.get("ep")), esc(i.get("group")), esc(i.get("issue")), esc(i.get("source")))
        for i in s7["issues"])

    nav = "".join('<a href="#%s">%s</a>' % (x["key"], esc(x["title"])) for x in st["sections"])
    body = f"""
<div class="head"><h1>{esc(p['name'])}</h1>
<div class="muted">{esc(p['path'])}</div>
<div class="meta">stage: {esc(p['stage'])} · {esc(p['style'])} · {esc(p['aspect'])} · 预算 {esc(p['budget_images'])} 张 · 更新 {esc(st['generated_at'])}</div>
<div class="summary">
 <span>角色 {s['assets']['char']}</span><span>道具 {s['assets']['prop']}</span><span>场景 {s['assets']['scene']}</span>
 <span>状态 {s['states']}</span><span>提示词 {s['prompts']}/{s['states']}</span><span>已核对 {s['checked']}</span>
 <span>图片 {s['images']}</span><span>分镜 {s['storyboards']} 集</span>
 <span>视频组 {s['video_groups']}</span><span>资产问题 {s['asset_issues']}</span><span>成片问题 {s['video_issues']}</span>
</div></div>
<nav class="toc">{nav}</nav>

<section id="s1_prompts"><h2>① 提示词卡与分镜脚本</h2>
<h3 class="sub">角色资产文生图提示词卡</h3><div class="grid">{char_prompt_cards or '<div class="empty">暂无</div>'}</div>
<h3 class="sub">全量分镜脚本</h3><div class="grid">{story_cards or '<div class="empty">暂无分镜</div>'}</div></section>

<section id="s2_char_assets"><h2>② 角色资产</h2><div class="grid">{''.join(asset_card(a,'char') for a in s2['items']) or '<div class="empty">暂无</div>'}</div></section>
<section id="s3_prop_assets"><h2>③ 道具资产</h2><div class="grid">{''.join(asset_card(a,'prop') for a in s3['items']) or '<div class="empty">暂无</div>'}</div></section>
<section id="s4_scene_assets"><h2>④ 场景资产</h2><div class="grid">{''.join(asset_card(a,'scene') for a in s4['items']) or '<div class="empty">暂无</div>'}</div></section>
<section id="s5_asset_issues"><h2>⑤ 资产阶段问题清单</h2>
<table><tr><th>编号</th><th>阶段</th><th>级别</th><th>问题</th></tr>{issue_rows or '<tr><td colspan="4" class="empty">暂无</td></tr>'}</table>
<table><tr><th>编号</th><th>阶段</th><th>状态</th><th>来源</th></tr>{failed_rows or '<tr><td colspan="4" class="empty">无失败作业</td></tr>'}</table></section>
<section id="s6_video_outputs"><h2>⑥ 视频产出物</h2><div class="grid">{video_cards or '<div class="empty">暂无视频作业</div>'}</div></section>
<section id="s7_video_issues"><h2>⑦ 成片阶段问题清单</h2>
<table><tr><th>集</th><th>组</th><th>问题</th><th>来源</th></tr>{video_issue_rows or '<tr><td colspan="4" class="empty">暂无</td></tr>'}</table></section>
<section id="s8_final_outputs"><h2>⑧ 成片提取区</h2>
<div class="grid"><div class="card"><div class="card-head"><h3>成片提取</h3></div>
{files_block([f['file'] for f in s8['files']]) or '<div class="empty">暂无</div>'}
<div class="card-foot"><a class="btn" href="file:///{esc(os.path.join(p['path'],'08_成片','成片'))}">打开文件夹</a></div></div></div></section>
"""
    css = """
body{font:14px/1.6 -apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:0;padding:24px 28px;background:#f4f5f7;color:#222}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px;padding-top:14px;border-top:1px solid #ddd}
h3{font-size:14px;margin:0}.sub{margin:14px 0 8px;color:#555}
.muted{color:#888;font-size:12px}.mono{font-family:Consolas,monospace;font-size:12px;word-break:break-all}
.meta{margin-top:6px;color:#666;font-size:12px}
.summary{margin-top:12px;display:flex;gap:8px;flex-wrap:wrap}
.summary span{background:#fff;border:1px solid #e2e4e8;border-radius:14px;padding:3px 10px;font-size:12px}
.toc{display:flex;gap:6px;flex-wrap:wrap;margin-top:14px}
.toc a{font-size:12px;color:#3b5bdb;text-decoration:none;background:#fff;border:1px solid #e2e4e8;border-radius:12px;padding:2px 9px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.card{background:#fff;border:1px solid #e2e4e8;border-radius:10px;padding:12px}
.card-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:8px}
.card-foot{margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.btn{font-size:12px;color:#3b5bdb;text-decoration:none;border:1px solid #cfd6ff;border-radius:6px;padding:2px 8px;background:#f5f7ff}
.link{color:#3b5bdb;text-decoration:none;font-size:12px}
.chip{display:flex;justify-content:space-between;gap:8px;padding:5px 0;border-bottom:1px dashed #eee;font-size:12px}
.state{border-top:1px solid #f0f0f0;padding-top:8px;margin-top:8px}
.state-head{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:12px}
.badge{font-size:11px;border-radius:10px;padding:1px 7px;color:#fff}
.badge.ok{background:#2f9e44}.badge.warn{background:#e8a33d}.badge.bad{background:#e03131}
figure{display:inline-block;margin:6px 6px 0 0;width:120px;vertical-align:top}
figure img{width:120px;height:68px;object-fit:cover;border:1px solid #e2e4e8;border-radius:4px;background:#fafafa}
figcaption{font-size:10px;color:#999;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e4e8;border-radius:8px;font-size:12px;margin-bottom:10px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #f0f0f0;vertical-align:top}
th{background:#fafbfc;color:#555}
.scene{border-top:1px dashed #eee;padding:6px 0}
.scene-head{font-size:12px;color:#555;margin-bottom:4px}
.job{display:flex;gap:8px;align-items:center;font-size:12px;padding:2px 0}
.file{display:flex;justify-content:space-between;gap:10px;padding:3px 0;border-bottom:1px dashed #f0f0f0}
.empty{color:#aaa;font-size:12px;padding:6px 0}
"""
    return ("<!doctype html><html lang='zh'><head><meta charset='utf-8'>"
            "<title>%s · 漫剧监控</title><style>%s</style></head><body>%s</body></html>"
            % (esc(p["name"]), css, body))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--root")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--ensure-dirs", action="store_true")
    ap.add_argument("--no-html", action="store_true")
    args = ap.parse_args()

    targets = []
    if args.project:
        targets = [args.project]
    elif args.root and args.all:
        for name in sorted(os.listdir(args.root)):
            full = os.path.join(args.root, name)
            if os.path.isdir(full) and os.path.isfile(os.path.join(full, "_config.json")):
                targets.append(full)
    else:
        sys.exit("需要 --project 或 --root + --all")

    for t in targets:
        try:
            st, jp, hp = build(os.path.abspath(t), ensure_dirs=args.ensure_dirs,
                               with_html=not args.no_html)
            s = st["summary"]
            print("%-28s 角色%d 道具%d 场景%d 状态%d 提示词%d/%d 核对%d 图%d 分镜%d集 视频组%s 资产问题%d 成片问题%d" % (
                st["project"]["name"], s["assets"]["char"], s["assets"]["prop"], s["assets"]["scene"],
                s["states"], s["prompts"], s["states"], s["checked"], s["images"],
                s["storyboards"], s["video_groups"],
                s["asset_issues"], s["video_issues"]))
            print("  -> " + jp)
            if hp:
                print("  -> " + hp)
        except Exception as e:  # noqa: BLE001
            print("FAIL %s : %s" % (t, e))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
