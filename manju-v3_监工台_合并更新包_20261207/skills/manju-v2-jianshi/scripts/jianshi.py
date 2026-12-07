#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""漫剧监工巡检（manju-v3）：会话层 + 项目层两层证据，输出在制项目的阶段链、异常与下一步。

用法：
  python jianshi.py                       # 自动挑在制项目
  python jianshi.py --project "<剧目录>"   # 指定项目
  python jianshi.py --align               # 只做版本对齐检查
  python jianshi.py --json                # 机器读
  python jianshi.py --skill "<技能目录>"  # 指定判据技能目录（默认 v3）

退出码：0 无异常；1 有必须处理项；2 只有提醒。
"""
import argparse
import glob
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
SNAPSHOT = os.path.join(SKILL_DIR, "references", "对齐快照.json")


def libtv_bin():
    """画布 CLI。macOS 用 ~/.libtv/libtv，Windows 用 libtv.exe。找不到就返回空串。"""
    home = os.path.expanduser("~")
    candidates = [
        os.environ.get("DSH_LIBTV_EXE") or "",
        os.path.join(home, ".libtv", "libtv"),
        os.path.join(home, ".libtv", "libtv.exe"),
    ]
    userprofile = os.environ.get("USERPROFILE") or ""
    if userprofile:
        candidates.append(os.path.join(userprofile, ".libtv", "libtv.exe"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def _skill_profile(skill=None):
    """技能目录 → (profile 名, 快照路径, 对齐文档路径)。v2 用默认文件名，其余用 _<名> 后缀，互不覆盖。"""
    base = skill or default_skill()
    name = os.path.basename(os.path.normpath(base)) or "manju-v3"
    if name == "manju-v2":
        return name, SNAPSHOT, os.path.join(os.path.dirname(SNAPSHOT), "流程对齐_auto.md")
    tag = "_" + name.replace("manju-", "")
    ref = os.path.dirname(SNAPSHOT)
    return name, os.path.join(ref, "对齐快照" + tag + ".json"), os.path.join(ref, "流程对齐_auto" + tag + ".md")
HOME = os.path.expanduser("~")
# 便携路径：优先环境变量（Host 插件会传 MANJU_*），否则用当前用户 home 下的标准位置
WB_SKILL = os.environ.get("MANJU_WB_SKILL") or os.path.join(HOME, ".workbuddy", "skills", "manju-v2")
DSH_SKILL = os.environ.get("MANJU_DSH_SKILL") or os.path.join(HOME, ".dsh", "skills", "manju-v2")
WB_DB = os.environ.get("MANJU_WB_DB") or os.path.join(HOME, ".workbuddy", "workbuddy.db")
V3_SKILL = os.environ.get("MANJU_V3_SKILL") or os.path.join(HOME, ".workbuddy", "skills", "manju-v3")
V3_CLOSED_ROOT = os.environ.get("MANJU_V3_CLOSED_ROOT") or r"d:\manju-v3"


def default_skill():
    """默认判据技能目录。2026-12-01 起 manju-v2 已从磁盘删除（旧链路清理），默认只剩 v3；
    仍保留 `--skill` 覆盖（自测/自定义目录用）。"""
    for p in (V3_SKILL, WB_SKILL, DSH_SKILL):
        if p and os.path.isdir(p):
            return p
    return V3_SKILL
PROJ_ROOT = os.environ.get("MANJU_PROJECT_ROOT") or r"D:\漫剧项目"
# 老机器上已有的 _jianshi 状态目录继续沿用；新机器用 plugin-data 下的私有目录
_LEGACY_DATA = r"C:\Users\Administrator\Aurabot\qq-chats\_jianshi"
DATA_DIR = os.environ.get("MANJU_JIANSHI_DATA") or (
    _LEGACY_DATA if os.path.isdir(_LEGACY_DATA) else os.path.join(HOME, ".dsh", "plugin-data", "dsh-manju-jianshi")
)
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    pass
USER_STOP_FILE = os.path.join(DATA_DIR, "user-stop.json")
ISSUE_STATE_FILE = os.path.join(DATA_DIR, "issue-state.json")
CONFIDENCE_BY_ID = {
    "failed-jobs": "high", "prompt-review": "high", "dialogue-audit": "high",
    "asset-gap": "high", "voices": "medium", "clean": "medium", "stalled": "medium",
    "scene-prompts": "medium", "skip-step": "medium", "coverage": "medium",
    "board-probes": "low", "asset-spec": "low", "other": "low", "quota": "high",
}

HANDLED_FILE = os.path.join(DATA_DIR, "handled.json")
FORCED_FILE = os.path.join(DATA_DIR, "forced.json")
WATCH_FILE = os.path.join(DATA_DIR, "watch-state.json")
WATCH_ROOTS_FILE = os.path.join(DATA_DIR, "watch-roots.json")
_EXTRA_ENV = os.environ.get("MANJU_EXTRA_ROOTS") or ""
EXTRA_ROOTS_DEFAULT = [p for p in _EXTRA_ENV.split(";") if p.strip()] or [os.path.join(PROJ_ROOT, "_售卖验收")]

MANJU_MARKERS = ("06_分镜", "_jobs", "03_设定图", "01_总表")


def extra_roots():
    """额外扫描根：子目录里的项目（如 _售卖验收/xxx/yyy）。可被 watch-roots.json 覆盖。"""
    try:
        data = jload(WATCH_ROOTS_FILE, {})
        roots = data.get("roots") if isinstance(data, dict) else None
        if isinstance(roots, list) and roots:
            return [r for r in roots if os.path.isdir(r)]
    except Exception:
        pass
    return [r for r in EXTRA_ROOTS_DEFAULT if os.path.isdir(r)]


FORGOTTEN_FILES = [
    os.path.join("C:/Users/Administrator/Aurabot/qq-chats/_jianshi", "forgotten-projects.json"),
    os.path.join(os.path.expanduser("~"), ".dsh", "plugin-data", "dsh-manju-jianshi", "forgotten-projects.json"),
]


def read_forgotten():
    """监工台里被「移出监工台」的项目：本机插件写 forgotten-projects.json，这里读同一份并跳过。"""
    keys = set()
    for f in FORGOTTEN_FILES:
        try:
            doc = jload(f, [])
        except Exception:
            continue
        if isinstance(doc, list):
            for item in doc:
                keys.add(os.path.normcase(os.path.normpath(str(item))))
    return keys


def read_watch(P):
    """每项目的监工开关；默认开启。关闭后不巡检、不自动处理。"""
    try:
        data = jload(WATCH_FILE, {}) or {}
    except Exception:
        data = {}
    key = os.path.normcase(os.path.normpath(P))
    rec = None
    for k, v in data.items():
        if os.path.normcase(os.path.normpath(k)) == key:
            rec = v
            break
    if rec is None:
        return {"enabled": True}
    return {"enabled": bool(rec.get("enabled", True)), "at": rec.get("at"), "note": rec.get("note", "")}
WB_LOG_ROOT = os.environ.get("MANJU_WB_LOG") or os.path.join(HOME, ".workbuddy", "logs")
KB = 1024


def jload(p, default=None):
    try:
        with io.open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def jobs_pending(f):
    """_jobs/*.json 里是否有 pending/submitted 作业。

    2026-12-04 实测崩溃：五百世_第 _正文 的 `_jobs/video_nodes_删除前_*.json`、`_blank_nodes.json`
    是 JSON list（删节点前快照），旧写法 `(jload(f) or {}).get("jobs")` 直接 AttributeError，
    pick_projects 整个巡检挂掉。这里对三种坏数据都容错：文件不是 dict、jobs 不是 list、列表项不是 dict。
    """
    doc = jload(f)
    if not isinstance(doc, dict):
        return False
    jobs = doc.get("jobs")
    if not isinstance(jobs, list):
        return False
    return any(isinstance(j, dict) and j.get("state") in ("pending", "submitted") for j in jobs)


def sha256(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm_skill_base(base):
    """DSH 镜像只是执行副本，判据以 wb 为准。
    2026-12-01 实测踩坑：selftest 用 `--skill <DSH 镜像>` 跑判定，镜像与 wb 版本不同 → 自动
    resync 把 wb 的 v2 快照覆盖成镜像哈希，桌面 /align 随即报 23 个文件漂移。传镜像路径时归一到 wb。"""
    try:
        if base and os.path.isdir(WB_SKILL) and \
                os.path.normcase(os.path.abspath(base)) == os.path.normcase(os.path.abspath(DSH_SKILL)):
            return WB_SKILL
    except Exception:
        pass
    return base


# ---------- 版本对齐 ----------

def align(skill=None):
    skill = _norm_skill_base(skill)
    _name, _snap_path, _doc = _skill_profile(skill)
    snap = jload(_snap_path, {}) or {}
    hashes = snap.get("hashes") or {}
    base = skill or default_skill()
    drift, missing, checked = [], [], 0
    for rel, want in hashes.items():
        p = os.path.join(base, rel.replace("/", os.sep))
        if not os.path.exists(p):
            # 源缺失时退回镜像
            p = os.path.join(DSH_SKILL, rel.replace("/", os.sep))
        if not os.path.exists(p):
            missing.append(rel)
            continue
        checked += 1
        if sha256(p) != want:
            drift.append(rel)
    # 技能里有、快照里没有的新文件
    fresh = []
    for sub in ("scripts", "references"):
        d = os.path.join(base, sub)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if not f.endswith((".py", ".md", ".json")):
                continue
            rel = sub + "/" + f
            if rel not in hashes:
                fresh.append(rel)
    return {
        "base": base, "snapshot_version": snap.get("version"),
        "snapshot_aligned_at": snap.get("aligned_at"),
        "checked": checked, "drift": sorted(drift), "missing": sorted(missing),
        "new_files": sorted(fresh),
    }


# ---------- 会话层 ----------

def wb_sessions(limit=20):
    out = {"sessions": [], "error": None}
    if not os.path.isfile(WB_DB):
        out["error"] = "workbuddy.db 不存在"
        return out
    try:
        con = sqlite3.connect("file:%s?mode=ro" % WB_DB.replace("\\", "/"), uri=True)
        q = ("select id,title,status,updated_at,last_activity_at,cwd from sessions "
             "where deleted_at is null order by last_activity_at desc limit %d" % limit)
        now = time.time()
        logdir = os.path.join(WB_LOG_ROOT, time.strftime("%Y-%m-%d"), "sdk", "conversations")
        for sid, title, status, upd, act, cwd in con.execute(q):
            a = act / 1000.0 if act else None
            # 数据库 last_activity 可能滞后；用会话日志 mtime 补正“还在跑”
            try:
                log_m = 0
                if os.path.isdir(logdir):
                    for lf in glob.glob(os.path.join(logdir, sid + "*.log")):
                        if lf.endswith("-warning.log"):
                            continue
                        log_m = max(log_m, os.path.getmtime(lf))
                if log_m:
                    a = max(a or 0, log_m)
            except Exception:
                pass
            out["sessions"].append({
                "id": sid, "title": title, "status": status, "cwd": cwd,
                "last_active": time.strftime("%m-%d %H:%M:%S", time.localtime(a)) if a else "-",
                "minutes_ago": round((now - a) / 60, 1) if a else None,
            })
    except Exception as e:  # 数据库被锁 / 结构变化，不致命
        out["error"] = str(e)
    return out


# ---------- 项目层 ----------

def newest_mtime(p):
    # 监工自己写/收尾台账类文件不算“wb 在推进”，否则会污染“最后改动”判定
    SKIP_FILES = {"_layout.json", "决策记录.md", "探针台账.md", "停点②确认.md", "确认记录.md", "巡检记录.md"}
    mx = 0
    for root, dirs, files in os.walk(p):
        # _监控 是查看器刷新出来的产物，不代表项目推进；.git/缓存同理
        dirs[:] = [d for d in dirs if d not in ("_监控", ".git", "__pycache__", "_tmp_check", "_tmp_review")]
        for f in files:
            if f in SKIP_FILES:
                continue
            try:
                mx = max(mx, os.path.getmtime(os.path.join(root, f)))
            except Exception:
                pass
    return mx


def jobs_summary(P):
    res = {}
    for f in sorted(glob.glob(os.path.join(P, "_jobs", "*.json"))):
        b = os.path.basename(f)
        if b.startswith("_") or b.endswith(".broken"):
            continue
        d = jload(f)
        if isinstance(d, dict) and isinstance(d.get("jobs"), list) and d["jobs"]:
            st = {}
            for j in d["jobs"]:
                st[j.get("state")] = st.get(j.get("state"), 0) + 1
            res[b] = st
    return res


SID_RX = r"(?:EP\d+-)?G\d+|[A-Za-z]\d{3}-\d+"


def run_log_fails(P):
    """从 *_run.log 的 DONE 汇总行与失败行，抽出失败的 sid（资产状态号或视频组号 Gxx）及原因。"""
    out = []  # [(log名, sid, reason)]
    for f in glob.glob(os.path.join(P, "_jobs", "*_run.log")):
        try:
            txt = io.open(f, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        name = os.path.basename(f)
        for line in txt.splitlines():
            m = re.search(r"DONE\b.*?fails=(\S.*)$", line)
            if m:
                for item in re.findall(r"(" + SID_RX + r")\(([^)]+)\)", m.group(1)):
                    out.append((name, item[0], item[1]))
            m2 = re.search(r"\b(NO_URL|no-node|no-url|FAIL|ERROR)\s+(" + SID_RX + r")(?:\s+(\S+))?", line)
            if m2:
                out.append((name, m2.group(2), m2.group(3) or m2.group(1)))
    # 去重
    seen, uniq = set(), []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def result_missing(P):
    bad = []
    for f in glob.glob(os.path.join(P, "_jobs", "*_result.json")):
        d = jload(f, {}) or {}
        if not isinstance(d, dict):
            continue
        for k, v in d.items():
            if not isinstance(v, dict):
                continue
            outp = v.get("out")
            if outp and not os.path.exists(os.path.join(P, outp.replace("/", os.sep))):
                bad.append((os.path.basename(f), k, outp))
    return bad


def _final_mp4s(P):
    """整集成片件：v3/v2 ⑤c 都输出 `08_成片/EPxx_成片.mp4`。
    旧项目没有 `_成片` 后缀时，退回顶层 `08_成片/EPxx.mp4`，排除 `_尾段/` 与组段 `EP01_G01.mp4`。"""
    base = os.path.join(P, "08_成片")
    finals = glob.glob(os.path.join(base, "**", "EP*_成片.mp4"), recursive=True)
    if finals:
        return finals
    for f in glob.glob(os.path.join(base, "**", "EP*.mp4"), recursive=True):
        n = os.path.basename(f)
        if re.search(r"_G\d+", n) or os.sep + "_尾段" + os.sep in f:
            continue
        finals.append(f)
    return finals


def stage_chain(P, flow="v3"):
    """分镜之后的链路（v3，2026-12-01 起只有这一条）：封存 → 分组 → ②-S 场景coverage →
    p3g 清理 → 视频节点 → 成片。⑤ 视频节点直接读导演稿，闸是「分组」。"""
    sb = os.path.join(P, "_jobs", "storyboard")
    eps = [os.path.basename(f) for f in glob.glob(os.path.join(P, "06_分镜", "EP*.md"))]
    eps = [e for e in eps if re.match(r"EP\d+\.md$", e)]
    seal = len(glob.glob(os.path.join(sb, "EP*.seal.json")))
    groups = len(glob.glob(os.path.join(sb, "EP*.groups.json")))
    _da = [f for f in glob.glob(os.path.join(P, "_jobs", "**", "EP*.dialogue*.json"), recursive=True)
           if re.search(r"EP\d+\.dialogue(_audit)?\.json$", os.path.basename(f))]
    daudit = len({re.search(r"EP(\d+)", os.path.basename(f)).group(1) for f in _da})
    coverage = os.path.isfile(os.path.join(P, "01_总表", "空间档案", "scene_coverage.json"))
    p3g = len(glob.glob(os.path.join(P, "03_设定图", "_清理终稿", "*")))
    vjson = glob.glob(os.path.join(P, "_jobs", "ep*_video.json"))
    video = 0
    for f in vjson:
        d = jload(f, {}) or {}
        groups_v = d.get("groups") if isinstance(d, dict) else None
        if isinstance(groups_v, dict):
            for g in groups_v.values():
                if not isinstance(g, dict):
                    continue
                # v3 组状态是 pending/running/generated/run_failed/blocked，没有 node_ready；
                # 只认 node_ready 会让「视频组」恒为 0、成片缺口永远不报（2026-12-01 审计指出）。
                if flow == "v3" or g.get("state") == "node_ready":
                    video += 1
    # 2026-12-01 修：成片 = 整集合成件（v3 ⑤c 输出 08_成片/EPxx_成片.mp4），
    # 不能把 08_成片/EP01/EP01_G01.mp4、_尾段/*.mp4 这类中间产物算成片（合欢宗曾把 12 段误判成 12 个成片）。
    finals = _final_mp4s(P)
    prompts = len(glob.glob(os.path.join(P, "02_提示词", "*.md")))
    asset_jobs = {}
    # 2026-12-07：加 p2x/p3x（完全换装新画报/新两段式）与 light（45 号龙套/群演清理画报）。
    # light 的 poster 作业正常收尾状态是 purged（原画报用完即弃），也算终态。
    _TERM = ("done", "generated", "node_ready", "failed", "skipped", "purged")
    for name in ("p2.json", "p3a.json", "p3b.json", "p2x.json", "p3x.json", "light.json"):
        d = jload(os.path.join(P, "_jobs", name), {}) or {}
        jobs = d.get("jobs") if isinstance(d, dict) else None
        if not isinstance(jobs, list):
            continue
        done = sum(1 for j in jobs if isinstance(j, dict) and j.get("state") in ("done", "generated", "node_ready"))
        terminal = sum(1 for j in jobs if isinstance(j, dict) and j.get("state") in _TERM)
        asset_jobs[name] = {"done": done, "total": len(jobs), "terminal": terminal}
    # 2026-12-04：提示词的「应写数量」是状态数，不是图片作业数（一张状态出 03/04/05 多张图，
    # 拿 prompts / asset_jobs_total 比会永远不到 100%，监工台流程进度会卡在「提示词」当当前步）。
    states_n = 0
    try:
        _table = jload(os.path.join(P, "01_总表", "assets.json"), {}) or {}
        _assets = _table.get("assets") if isinstance(_table, dict) else None
        if isinstance(_assets, list):
            for _asset in _assets:
                if isinstance(_asset, dict):
                    states_n += len(_asset.get("states") or [])
    except Exception:
        states_n = 0
    _vj = jload(os.path.join(P, "07_音色", "voices.json"), {}) or {}
    _voices = _vj.get("voices")
    if isinstance(_voices, dict):
        voices = len(_voices)
    elif isinstance(_voices, list):
        voices = len(_voices)
    else:
        voices = 0
    if not voices:
        voices = len(glob.glob(os.path.join(P, "07_音色", "*.mp3"))) + len(glob.glob(os.path.join(P, "07_音色", "*.wav")))
    return {
        "分镜稿": len(eps), "封存": seal, "台词审核": daudit, "分组": groups,
        "scene_coverage": coverage, "p3g清理终稿": p3g,
        "视频节点": len(vjson), "视频组": video, "成片mp4": len(finals), "成片": len(finals),
        "提示词": prompts, "资产作业": asset_jobs, "音色": voices, "资产状态": states_n,
    }


def asset_last_mtime(P):
    """资产段最后一次动作的时间（作业日志/作业文件/图目录）。"""
    cands = []
    for rel in ("_jobs/p3b_run.log", "_jobs/p3b.json", "_jobs/p2.json", "_jobs/p3a.json",
                "_jobs/p2x.json", "_jobs/p3x.json", "_jobs/light.json"):
        p = os.path.join(P, rel)
        if os.path.exists(p):
            cands.append(os.path.getmtime(p))
    for sub in ("05_多状态", "04_精修", "03_设定图"):
        dd = os.path.join(P, sub)
        if os.path.isdir(dd):
            for f in os.listdir(dd):
                try:
                    cands.append(os.path.getmtime(os.path.join(dd, f)))
                except Exception:
                    pass
    return max(cands) if cands else 0


def storyboard_first_mtime(P):
    fs = [f for f in glob.glob(os.path.join(P, "06_分镜", "EP*.md"))
          if re.match(r"EP\d+\.md$", os.path.basename(f))]
    return min((os.path.getmtime(f) for f in fs), default=0)


def fmt_ts(t):
    return time.strftime("%m-%d %H:%M", time.localtime(t)) if t else "-"


# 链路（2026-12-01 起只按 v3）：封存 → 分组 → ②-S 场景coverage → p3g 清理 → 视频节点 → 成片。
# ④b 噪声过滤已删除、不洗稿；⑤ 建节点直接切导演稿，闸门是「分组」。
CHAIN_STEPS = [
    ("封存", lambda c: c["分镜稿"] == 0 or c["封存"] >= c["分镜稿"]),
    ("分组", lambda c: c["封存"] == 0 or c["分组"] >= c["封存"]),
    ("场景coverage", lambda c: c["分组"] == 0 or c["scene_coverage"]),
    ("场景清理终稿", lambda c: (not c["scene_coverage"]) or c["p3g清理终稿"] > 0),
    ("视频节点", lambda c: c["分组"] == 0 or c["视频节点"] > 0),
    ("成片", lambda c: c["视频组"] == 0 or c["成片mp4"] > 0),
]


def chain_gap(c, flow=None):
    """done 只收到第一个缺口为止（2026-12-01 修：原实现把缺口之后的步骤也算进 done，
    显示成“已完成”，coverage/视频/成片三处缺口被吞）。flow 参数保留兼容，恒按 v3 链路。"""
    done, next_step = [], None
    for name, ok in CHAIN_STEPS:
        if next_step is not None:
            break
        if ok(c):
            done.append(name)
        else:
            next_step = name
    return done, next_step


def audit(P, skill):
    ar = os.path.join(skill, "scripts", "audit_run.py")
    if not os.path.isfile(ar):
        return {"error": "audit_run.py 不存在", "errors": [], "warnings": [], "info": []}
    try:
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", ar, "--project", P, "--json"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
        data = jload_str(r.stdout)
        if not isinstance(data, dict):
            return {"error": "audit_run 输出不是 JSON", "stderr": (r.stderr or "")[-400:]}
        data["rc"] = r.returncode
        # 2026-12-07：v3 audit_run.py 还没有 45 号 tier 概念，会把龙套/群演的首状态当
        # 「首状态提示词缺」报错（轻资产设计在 01_总表/轻资产设计.json、没有逐状态 02）。
        # 只把「报错里列出的状态全部是轻资产」的条目剔出来，降级成 info；混合的仍按真问题报。
        try:
            light = light_sids(P)
            if light:
                kept, dropped = [], []
                for x in (data.get("errors") or []):
                    sids = set(re.findall(r"[CPSO]\d{3}-\d+", str(x)))
                    (dropped if (sids and sids <= light) else kept).append(x)
                if dropped:
                    data["errors"] = kept
                    data["filtered_light"] = len(dropped)
                    info = list(data.get("info") or [])
                    info.append("audit_run 有 %d 条报错只落在龙套/群演首状态提示词上（v3 audit_run.py 尚未按 45 号 tier 跳过轻资产：设计在 01_总表/轻资产设计.json，没有逐状态 02）：不判项目，记 v3 侧缺口" % len(dropped))
                    data["info"] = info
        except Exception:
            pass
        return data
    except Exception as e:
        return {"error": str(e)}


def jload_str(s):
    try:
        return json.loads(s)
    except Exception:
        return None


DSH_TASK_FILES = [
    os.path.join("C:/Users/Administrator/Aurabot/qq-chats/_jianshi", "launch-tasks.json"),
    os.path.join(os.path.expanduser("~"), ".dsh", "plugin-data", "dsh-manju-jianshi", "launch-tasks.json"),
]
DSH_SESSION_ROOT = os.path.join(os.path.expanduser("~"), ".dsh", "sessions")


def dsh_runner_active(P, minutes=10):
    """监工台派给这个项目的会话是否还在活动（按会话目录内最新文件 mtime 判定）。

    只认 launch-tasks.json 里 project == P 的会话；别的项目/别的剧的会话不算，
    用户自己开的聊天会话也不算。返回 [{sessionId, kind, minutes}]。
    """
    cutoff = time.time() - minutes * 60
    want = os.path.normcase(os.path.normpath(str(P)))
    tasks = []
    for f in DSH_TASK_FILES:
        try:
            doc = jload(f, {}) or {}
            tasks.extend(doc.get("tasks") or [])
        except Exception:
            continue
    active = []
    seen = set()
    for task in tasks:
        try:
            proj = os.path.normcase(os.path.normpath(str(task.get("project") or "")))
        except Exception:
            continue
        if proj != want:
            continue
        sid = str(task.get("sessionId") or "").strip()
        if not sid or sid in seen:
            continue
        seen.add(sid)
        newest = 0
        for ws in glob.glob(os.path.join(DSH_SESSION_ROOT, "*", "session-" + sid)):
            for f in glob.glob(os.path.join(ws, "*")):
                try:
                    newest = max(newest, os.path.getmtime(f))
                except Exception:
                    pass
            try:
                newest = max(newest, os.path.getmtime(ws))
            except Exception:
                pass
        if newest and newest >= cutoff:
            active.append({"sessionId": sid, "kind": str(task.get("kind") or ""),
                           "minutes": int((time.time() - newest) / 60)})
    return active


def detect_user_stop(P, sessions, last_change_ts=0):
    """用户手动停止 = 硬边界：监工不接手、不 nudge、不报私停。
    来源：① 人工标记 _jianshi/user-stop.json；② wb 会话日志里 stopReason=cancelled（近 6 小时）。
    """
    # ① 人工标记
    try:
        marks = jload(USER_STOP_FILE, {}) or {}
        for key, value in marks.items():
            if os.path.normcase(os.path.normpath(key)) == os.path.normcase(os.path.normpath(P)) and value.get("stopped"):
                return {"stopped": True, "source": "manual", "at": value.get("at"), "note": value.get("note", "")}
    except Exception:
        pass
    # ② wb 日志 cancelled
    day = time.strftime("%Y-%m-%d")
    logdir = os.path.join(WB_LOG_ROOT, day, "sdk", "conversations")
    if not os.path.isdir(logdir):
        return None
    key = os.path.basename(P)[:6]
    cutoff = time.time() - 6 * 3600
    titles = {item.get("id"): (item.get("title") or "") for item in (sessions or [])}
    for f in glob.glob(os.path.join(logdir, "*.log")):
        try:
            if os.path.getmtime(f) < cutoff:
                continue
            text = io.open(f, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        if '"stopReason":"cancelled"' not in text:
            continue
        # 取消必须发生在项目最后改动之后（允许 10 分钟误差）；否则是别的项目/历史取消
        if os.path.getmtime(f) < (last_change_ts or 0) - 600:
            continue
        sid = os.path.basename(f).split(".")[0]
        title = ""
        for cand_id, cand_title in titles.items():
            if cand_id and sid.startswith(cand_id[:8]):
                title = cand_title
                break
        if "监工" in title or "nudge" in title.lower():
            continue  # 监工自己下发的纠偏会话被取消，不算用户手动停止
        if (key and key in title) or "漫剧" in title:
            return {"stopped": True, "source": "wb-cancelled", "at": time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(f))),
                    "note": "会话「" + (title or sid[:8]) + "」被手动取消"}
        # 2026-12-01 修：原来的「时间关联兜底」会把无关会话的取消当成项目手动停止
        # （实测：项目刚启动，另一个「查找GitHub…」会话被取消 → 项目被标“用户已手动停止”）。
        # 只保留能证明与该项目有关的判据：标题命中项目名/漫剧，或会话 cwd 在项目路径下。
        cwd = ""
        for item in (sessions or []):
            if item.get("id") and (item.get("id") or "").startswith(sid[:8]):
                cwd = item.get("cwd") or ""
                break
        if cwd and os.path.normcase(os.path.normpath(str(cwd))).startswith(
                os.path.normcase(os.path.normpath(P))):
            return {"stopped": True, "source": "wb-cancelled", "at": time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(f))),
                    "note": "会话「" + (title or sid[:8]) + "」在项目目录下被取消"}
    return None


ISSUE_MAP = [
    ("跳过停点", "skip-step", "history"),
    ("绕过停点", "skip-step", "history"),
    ("跳步", "skip-step", "history"),
    ("首状态提示词缺", "scene-prompts", "later"),
    ("失败未处理", "failed-jobs", "action"),
    ("音色账", "voices", "action"),
    ("停摆", "stalled", "action"),
    ("scene_coverage", "coverage", "later"),
    ("决策留痕", "decision-log", "action"),
    ("④c", "dialogue-audit", "action"),
    ("画布未入台账", "board-probes", "action"),
    ("资产图规格不符", "asset-spec", "action"),
    ("还没核对", "prompt-review", "action"),
    ("额度不足", "quota", "action"),
]
# 2026-12-04 删掉「分好组还没洗」→ clean：④b 噪声过滤（洗稿层）2026-11-30 已整段废止，
# 链路不再产出该标题，留着只会在改判定时误导成还有洗稿步骤。


def classify_issues(items):
    """给每条异常挂 id 与 kind：action=可一键解决 / history=历史不可改 / later=后续阶段待办。
    2026-11-30：条目显式带了 kind（如第 4 位是 info）就尊重它，不再被 ISSUE_MAP 改写成 action。"""
    out = []
    for item in items or []:
        title = item[0] if len(item) > 0 else ""
        detail = item[1] if len(item) > 1 else ""
        given_kind = item[3] if len(item) > 3 else ""
        issue_id, kind = "other", "action"
        for key, mapped_id, mapped_kind in ISSUE_MAP:
            if key in title or key in detail:
                issue_id, kind = mapped_id, mapped_kind
                break
        if given_kind and given_kind != "action":
            kind = given_kind
        out.append([title, detail, issue_id, kind])
    return out


AUTO_DUE_SECONDS = 480  # 问题挂满一轮（巡检间隔 10 分钟）还没被处理，就由下一轮巡检自动处理


HANDLED_TTL = 4 * 3600  # 用户点过「一键解决」的记录 4 小时后失效，新问题重新参与自动处理


def issue_key(project, issue_id, title=""):
    """issue_id 粒度太粗（很多问题都归 other），会一票抑制同类新问题；
    带 title 指纹后，只有「同一条问题」才吃 handled 抑制。"""
    base = os.path.normcase(os.path.normpath(project)) + "|" + (issue_id or "other")
    if not title:
        return base
    import hashlib
    h = hashlib.sha1(str(title).encode("utf-8")).hexdigest()[:10]
    return base + "|" + h


def load_handled():
    try:
        d = jload(HANDLED_FILE, {}) or {}
    except Exception:
        return {}
    now = time.time()
    out = {}
    for k, v in d.items():
        try:
            ts = float(v)
        except Exception:
            continue
        if now - ts <= HANDLED_TTL:
            out[k] = ts
    return out


def update_issue_state(rep, project, wb_busy=False):
    """给 action 问题补 first_seen / auto_due：挂满一轮未处理 -> auto_due=true。
    wb_busy=true 表示有 wb 会话正在推进该项目：auto_due 仍算到期，但标 blocked_by='wb-running'（排队中），
    监工不接手，避免双写。用户点过「一键解决」的（handled.json 有记录）不自动处理。"""
    now = time.time()
    state = jload(ISSUE_STATE_FILE, {}) or {}
    handled = load_handled()
    items = (rep.get("anomalies") or []) + (rep.get("warnings") or [])
    keep = set()
    for issue in items:
        kind = issue[3] if len(issue) > 3 else "action"
        if kind != "action":
            continue
        key = issue_key(project, issue[2] if len(issue) > 2 else "other", issue[0] if issue else "")
        keep.add(key)
        rec = state.get(key)
        if not rec:
            rec = {"first_seen": now, "status": "open", "title": issue[0]}
            state[key] = rec
        user_touched = False
        forced = False
        try:
            forced_marks = jload(FORCED_FILE, {}) or {}
            forced_at = float(forced_marks.get(key, 0) or 0)
            forced = bool(forced_at and now - forced_at < 24 * 3600)
        except Exception:
            pass
        touched = handled.get(key)
        user_touched = bool(touched and now - float(touched) < 900)
        issue.append({
            "first_seen": rec.get("first_seen", now),
            "age_seconds": round(now - rec.get("first_seen", now)),
            "auto_due": (now - rec.get("first_seen", now)) >= AUTO_DUE_SECONDS and not user_touched,
            "user_touched": user_touched,
            "blocked_by": "wb-running" if wb_busy else "",
            "priority": "p0" if (len(issue) > 2 and issue[2] in ASSET_ISSUE_IDS) else "normal",
            "forced": forced,
            "confidence": CONFIDENCE_BY_ID.get((issue[2] if len(issue) > 2 else "other"), "low"),
            "evidence": str(issue[1] if len(issue) > 1 else "")[:240],
        })
    for key in list(state):
        if key.startswith(os.path.normcase(os.path.normpath(project)) + "|") and key not in keep:
            del state[key]
    try:
        os.makedirs(os.path.dirname(ISSUE_STATE_FILE), exist_ok=True)
        with io.open(ISSUE_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def mark_issue(project, issue_id, status="handled"):
    state = jload(ISSUE_STATE_FILE, {}) or {}
    key = issue_key(project, issue_id) if project else issue_id
    hit = state.get(key) or (state.get(issue_id) if issue_id in state else None)
    if not hit:
        for k, v in state.items():
            if k.endswith("|" + issue_id):
                hit = v
                key = k
                break
    if not hit:
        return None
    hit["status"] = status
    hit["at"] = time.time()
    try:
        with io.open(ISSUE_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception:
        return None
    return key


def _sha256(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _skill_version(skill):
    """技能版本号。
    2026-12-01 修：manju-v3 的 _改动记录.md 里还留着 v2.x 历史条目，只取最大 vX.Y 会把 v3 报成 v2.7，
    桌面就显示“对齐 v2.7”。现在目录名带 vN 且 N 大于记录里的最大主版本时，按目录名给 vN，
    并附 _改动记录 最新日期（如 v3@2026-12-01）；v2 目录名与记录版本一致，仍走旧的 vX.Y。"""
    rec = os.path.join(skill, "_改动记录.md")
    name = os.path.basename(os.path.normpath(skill))
    best = "v?"
    latest_date = ""
    text = ""
    try:
        text = io.open(rec, encoding="utf-8", errors="replace").read()
    except Exception:
        pass
    if text:
        versions = []
        for m in re.finditer(r"v(\d+)\.(\d+)(?:\.(\d+))?", text):
            versions.append((int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)))
        if versions:
            a, b, c = max(versions)
            best = "v%d.%d" % (a, b) + (".%d" % c if c else "")
        dates = re.findall(r"(?m)^#{2,4}\s*(\d{4}-\d{2}-\d{2})", text)
        if dates:
            latest_date = max(dates)
    m = re.search(r"v(\d+)", name)
    if m:
        major = int(m.group(1))
        rec_major = int(best[1]) if re.match(r"v\d", best) else 0
        if major > rec_major:
            return "v%d" % major + ("@" + latest_date if latest_date else "")
    return best


def resync_snapshot(skill=None):
    """扫描技能目录，重建对齐快照 + 自动流程对齐文档。
    保证技能迭代替换后，监工判据跟着更新（不靠人工改 references）。"""
    skill = _norm_skill_base(skill)
    base = skill or default_skill()
    _name, _snap_path, _auto_doc = _skill_profile(skill)
    files = ["SKILL.md", "_改动记录.md"]
    for sub in ("scripts", "references"):
        d = os.path.join(base, sub)
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)):
                if f.endswith((".py", ".md")):
                    files.append(sub + "/" + f)
    hashes = {}
    for rel in files:
        p = os.path.join(base, rel.replace("/", os.sep))
        if os.path.exists(p):
            hashes[rel] = _sha256(p)
    version = _skill_version(base)
    aligned_at = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    snap = {
        "skill": _name, "version": version, "aligned_at": aligned_at,
        "source": base, "mirror": DSH_SKILL,
        "note": "由 jianshi.py --resync 自动生成；wb 技能迭代后自动重新对齐。",
        "hashes": hashes,
    }
    try:
        with io.open(_snap_path, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False, indent=1)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    # 自动摘录关键判据章节
    sections = []
    try:
        text = io.open(os.path.join(base, "SKILL.md"), encoding="utf-8", errors="replace").read()
        lines = text.splitlines()
        wanted = ["停点", "没生成成功必须自动重试", "审核拦截改写", "续跑"]
        for key in wanted:
            start = None
            for i, line in enumerate(lines):
                if line.startswith("## ") and key in line:
                    start = i
                    break
            if start is None:
                continue
            end = len(lines)
            for j in range(start + 1, len(lines)):
                if lines[j].startswith("## "):
                    end = j
                    break
            sections.append("\n".join(lines[start:end]).strip())
    except Exception as e:
        sections = ["（读取 SKILL.md 失败：%s）" % e]
    doc = ("# " + _name + " 流程对齐（自动）\n\n"
           "> 版本 %s · 对齐于 %s · 自动摘录自 `%s/SKILL.md`。\n"
           "> 本文件由 `jianshi.py --resync` 生成；wb 技能迭代后会自动重建，不要手改。\n\n"
           "## 判据摘录\n\n" % (version, aligned_at, base))
    doc += "\n\n---\n\n".join(sections) + "\n"
    auto_doc = _auto_doc
    try:
        with io.open(auto_doc, "w", encoding="utf-8") as f:
            f.write(doc)
    except Exception:
        auto_doc = ""
    return {"ok": True, "version": version, "aligned_at": aligned_at,
            "checked": len(hashes), "source": base, "doc": auto_doc}


BOARD_STD_NAME = re.compile(r"^(C|P|S|O)\d{3}(-\d+)?$")


def asset_scan(P):
    """调 dsh-manju-monitor 的 manju_status.py 生成 _监控/status.json，返回 summary。
    只读；失败返回 {}。用于“应有 vs 实际”比对（p3b 多状态漏跑检测）。"""
    try:
        script = os.path.join("C:\\Users\\Administrator\\Aurabot\\qq-chats\\dsh-manju-monitor", "manju_status.py")
        if not os.path.exists(script):
            return {}
        subprocess.run([sys.executable, "-I", script, "--project", P, "--no-html"],
                       capture_output=True, timeout=120)
        status_file = os.path.join(P, "_监控", "status.json")
        if not os.path.exists(status_file):
            return {}
        data = jload(status_file, {}) or {}
        return data.get("summary") or {}
    except Exception:
        return {}


def multi_state_gate(P, flow):
    """v3 资产门禁（2026-11-30 用户指出；2026-12-01 改为调度 v3 自己的 pair.py）：
    配对表、两段式（面部/三视图/合图三件套）、union 头身同变、no_costume 的判据都在
    v3 的 pair.py check / verify 里。监工不复制这套规则——手写那版会把合法 union 的
    16:9 单图误报成「绕过两段式」。只有配对表缺失或 pair.py 不存在时才退回首版启发式。"""
    out = []
    if flow != "v3":
        return out
    pair_json = os.path.join(P, "01_总表", "配对.json")
    if not os.path.exists(pair_json):
        # v3 的配对表在「试跑-2」才 pair.py init；在那之前没有配对表是正常，不报 P0（2026-12-01 审计指出）
        # 2026-12-01 收紧：首状态试跑（04_精修 的面部/三视图）阶段还没有配对表是正常的，
        # 只有出现多状态产物（05_多状态 图 / p3b 作业 / 名字带“装造B”“合图”）才报。
        _multi = [f for f in glob.glob(os.path.join(P, "04_精修", "*.png"))
                  if ("装造B" in os.path.basename(f) or "合图" in os.path.basename(f))]
        # 2026-12-07：只有角色（C 开头、非龙套/群演）的多状态作业才触发配对表门禁；
        # 45 号轻资产走 build_light_jobs，不要求配对表；道具/场景 p3b 作业也不要求。
        _light_now = light_sids(P)
        _p3b_jobs = (jload(os.path.join(P, "_jobs", "p3b.json"), {}) or {}).get("jobs") or []
        _p3b_chars = [j for j in _p3b_jobs if isinstance(j, dict)
                      and str(j.get("sid") or "").startswith("C")
                      and j.get("sid") not in _light_now
                      and (j.get("type") in (None, "char"))]
        _outp = _multi \
            or glob.glob(os.path.join(P, "05_多状态", "**", "*.png"), recursive=True) \
            or bool(_p3b_chars)
        if _outp:
            out.append(("配对表缺失（多状态门禁）",
                        "01_总表/配对.json 不存在：v3 要求脸版本 F 与装造 B 的组合写进配对表、pair.py check 通过才许出多状态图",
                        "asset-spec", "action"))
        return out
    script = os.path.join(V3_SKILL, "scripts", "pair.py")
    if not os.path.isfile(script):
        return _multi_state_fallback(P)
    def _recent(Pdir, minutes=10):
        """项目最近 minutes 分钟内还有改动 → 视为进行中。"""
        try:
            latest = 0.0
            for dp, dn, fn in os.walk(Pdir):
                if dp.count(os.sep) - Pdir.count(os.sep) > 2:
                    dn[:] = []
                    continue
                for f in fn:
                    try:
                        latest = max(latest, os.path.getmtime(os.path.join(dp, f)))
                    except Exception:
                        pass
            return (time.time() - latest) <= minutes * 60
        except Exception:
            return False

    _in_progress = _recent(P)
    _light = light_sids(P)
    for sub, title in (("check", "配对表门禁不过（pair.py check）"),
                       ("verify", "资产形态不对（pair.py verify）")):
        try:
            r = subprocess.run([sys.executable, "-I", "-X", "utf8", script, sub, "--project", P],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=180)
        except Exception:
            continue
        if r.returncode != 0:
            bad = [ln.strip() for ln in (r.stdout or "").splitlines()
                   if ("✗" in ln or "⚠" in ln)][:5]
            # 2026-12-07：45 号把龙套/群演摘出三件套（只出清理画报/群像）。v3 pair.py 目前
            # 不做 tier 判断，它的 ✗ 若只落在这些轻资产上，属 v3 侧缺口，不判项目。
            if _light and bad:
                keep, dropped = [], 0
                for ln in bad:
                    sids = set(re.findall(r"[CPSO]\d{3}-\d+", ln))
                    if sids and sids <= _light:
                        dropped += 1
                        continue
                    keep.append(ln)
                if dropped:
                    out.append(("配对表门禁（龙套/群演不适用）",
                                "v3 pair.py 尚未按 45 号轻资产档放行：%d 条 ✗ 只落在龙套/群演状态上（这类状态只出清理画报/群像，没有三视图与合图）→ 记 v3 侧缺口，不判项目" % dropped,
                                "asset-spec", "warning"))
                bad = keep
            if not bad:
                continue
            detail = "；".join(bad) or ((r.stdout or "")[-260:] + (r.stderr or "")[-160:]).strip()
            # verify 的 ✗ 在三件套还没出全时必然出现；项目进行中就只提醒，不占必须处理
            if sub == "verify" and _in_progress:
                out.append((title + "（进行中，三件套未出全属正常）", detail, "asset-spec", "warning"))
            else:
                out.append((title, detail, "asset-spec", "action"))
    return out


def _multi_state_fallback(P):
    """pair.py 不可用时的退路（2026-12-07 重写）：
    v3 的 02 稿只写角色段，面部/三视图模板由 build_jobs 编译时拼进去，拿旧关键词
    （「头部三视/全身三视/背后/21:9」）判提示词结构必然误报，这一条整体停用。
    只保留「05_多状态 出现 16:9 剧情单图」一条，并跳过龙套/群演、reuse_of、场景与联合图。"""
    out = [("多状态门禁降级",
            "v3 pair.py 不可用/路径不对：配对表与三件套无法按 v3 现版判，本轮只做降级检查（不报提示词结构）",
            "asset-spec", "warning")]
    light = light_sids(P)
    reuse = reuse_sids(P)
    try:
        from PIL import Image
        weird = []
        for f in glob.glob(os.path.join(P, "05_多状态", "**", "*.png"), recursive=True):
            name = os.path.basename(f)
            m = re.match(r"^([CPSO]\d{3}(?:-\d+)?)", name)
            if m and (m.group(1).startswith("S") or m.group(1) in light or m.group(1) in reuse):
                continue
            if any(k in name for k in ("三视图", "面部", "合图", "试跑", "站位", "联合", "_U")):
                continue
            with Image.open(f) as im:
                w, h = im.size
            if h and abs(w / h - 16 / 9) <= 0.06:
                weird.append(name)
        if weird:
            out.append(("多状态产物为剧情单图（绕过两段式）",
                        "05_多状态 里有 16:9 剧情单图（应为无头三视图 B / 面部 F / 合图；龙套群演只出清理画报）：%s"
                        % "、".join(weird[:8]),
                        "asset-spec", "action"))
    except Exception:
        pass
    return out


def tier_audit(P, flow):
    """45 号分档闸门：v3 项目角色资产没有 tier 时，build_jobs 回退「主角及主要配角」，
    龙套/群演会按全规格出三视图/合图（烧钱）。只提醒、不替执行侧判档。"""
    out = []
    if flow != "v3":
        return out
    chars = [a for a in asset_table(P) if a.get("type") == "char"]
    if not chars:
        return out
    missing = [a for a in chars if not str(a.get("tier") or "").strip()]
    if missing:
        out.append((
            "分档未做（45 号）",
            "%d/%d 个角色资产没有 tier（%s…）：build_jobs 对空 tier 回退「主角及主要配角」，"
            "龙套/群演会按全规格出三视图与合图；先跑 asset_tier.py --project \"$P\" --apply"
            % (len(missing), len(chars),
               "、".join(str(a.get("name") or a.get("id")) for a in missing[:6])),
            "asset-spec", "action"))
    return out


def audit_debt(P):
    """资产图审核轮欠账。审核轮要监工逐张读图（read_image），脚本只记账；
    没有 agent 轮次时欠账会累积，这里把它摆到报告里，防止「没人审 = 没问题」。"""
    try:
        st = jload(os.path.join(P, "_审查", "审核状态.json"), {}) or {}
        recs = st.get("images") or {}
    except Exception:
        recs = {}
    total = audited = 0
    for sub in ("03_设定图", "04_精修", "05_多状态"):
        d = os.path.join(P, sub)
        if not os.path.isdir(d):
            continue
        for f in glob.glob(os.path.join(d, "*.png")):
            rel = sub + "/" + os.path.basename(f)
            total += 1
            rec = recs.get(rel) or {}
            try:
                if rec and rec.get("mtime") == int(os.path.getmtime(f)) \
                        and rec.get("size") == os.path.getsize(f):
                    audited += 1
            except Exception:
                pass
    pending = total - audited
    if total and pending:
        return ("审图欠账",
                "%d 张资产图还没过审核轮（已审 %d/%d）：审核轮要监工逐张读图，脚本只记账；"
                "本轮先跑 asset_audit.py --new --limit 12 并 commit，剩余下一轮"
                % (pending, audited, total), "asset-spec", "info")
    return None


def project_flow_version(P):
    """判项目走的流程版本：v3 init 会写 _config.json 的 theme 键（v2 没有）；
    其次看有没有 v3 的阶段报告，或项目在封闭测试台根下。默认 v2。"""
    try:
        cfg = jload(os.path.join(P, "_config.json"), {}) or {}
        if isinstance(cfg, dict) and "theme" in cfg:
            return "v3"
    except Exception:
        pass
    if os.path.isfile(os.path.join(P, "_jobs", "阶段报告.md")):
        return "v3"
    if str(P).lower().startswith(V3_CLOSED_ROOT.lower()):
        return "v3"
    return "v2"


def confirm_files(P):
    """停点②用户确认凭据（v2/v3 各项目落盘名不一，监工都认）。"""
    return [os.path.join(P, "_jobs", n) for n in
            ("停点②确认.md", "停点2确认.md", "确认记录.md", "资产确认.md", "首轮资产确认.md")]


def skill_for_project(P, default=None):
    """项目走 v3 就用 v3 技能目录，否则用给定/默认目录。
    2026-12-01：对齐快照、门禁脚本、版本号都必须跟着项目流程版本走，
    否则 v3 项目会显示“对齐 v2.7”（已复现）。"""
    d = default or default_skill()
    try:
        if project_flow_version(P) == "v3" and os.path.isdir(V3_SKILL):
            return V3_SKILL
    except Exception:
        pass
    return d


def _sha12(path):
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()[:12]
    except Exception:
        return ""


def _stage_rows(P):
    p = os.path.join(P, "_jobs", "阶段报告.md")
    rows = []
    if not os.path.isfile(p):
        return rows
    try:
        for line in io.open(p, encoding="utf-8", errors="replace"):
            t = line.strip()
            if t.startswith("|") and t.count("|") >= 5 and not set(t) <= set("|- "):
                cells = [c.strip() for c in t.strip("|").split("|")]
                if len(cells) >= 4 and cells[0] not in ("阶段", "---"):
                    rows.append(cells)
    except Exception:
        return rows
    return rows


def group_audit(P, c):
    """2026-12-04 用户令：核分镜段 16 路切组；2026-12-05 加强制补齐与强切点回修核验。

    读 <项目>/_jobs/storyboard/组表.json，核：
      - 分镜已开但组表缺失 → 报「分镜切组」；
      - from/to 从 1 起首尾相接、不重不漏；每组 5–8 集（末组可少）；
      - 组头 head_prev：安全切「无」，否则 06_分镜/EPxx.md（不许「上一集」）；
        fill 模式（16 路补齐）下所有组头必须「无」，强切点不等上一集；
      - concurrency = 16；fill 模式组数不少于 target（16 路补齐没做全要报）；
      - 强切点（forced_cut: true）：全部集写完时，`_jobs/强制切点接戏.md` 必须逐条有结论。
    """
    out = {"ok": True, "groups": 0, "concurrency": None, "issues": []}
    n = c.get("分镜稿") or 0
    if not n:
        return out
    path = os.path.join(P, "_jobs", "storyboard", "组表.json")
    if not os.path.isfile(path):
        out["ok"] = False
        out["issues"].append("分镜已开 %d 集，但没有 _jobs/storyboard/组表.json：监工台无法核 16 路切组" % n)
        return out
    d = jload(path, {}) or {}
    if not isinstance(d, dict):
        out["ok"] = False
        out["issues"].append("组表.json 不是对象")
        return out
    raw = d.get("groups")
    if not isinstance(raw, list) or not raw:
        out["ok"] = False
        out["issues"].append("组表.json 没有 groups 数组")
        return out
    gs = []
    for g in raw:
        try:
            f, t = int(g.get("from")), int(g.get("to"))
        except Exception:
            out["issues"].append("组表有 from/to 不是整数的组：%r" % (g,))
            continue
        h = str(g.get("head_prev") or "").strip()
        fc = bool(g.get("forced_cut"))
        seam = str(g.get("seam") or "").strip()
        gs.append((f, t, h, fc, seam))
    gs.sort()
    out["groups"] = len(gs)
    eps = d.get("episodes")
    if isinstance(eps, list):
        try:
            expected = sorted({int(x) for x in eps})
        except Exception:
            expected = list(range(1, n + 1))
    else:
        expected = list(range(1, n + 1))
    covered = []
    for i, (f, t, h, fc, seam) in enumerate(gs):
        if f < 1 or t < f:
            out["issues"].append("组 EP%02d—EP%02d 边界不合法" % (f, t))
            continue
        size = t - f + 1
        covered.extend(range(f, t + 1))
        if size > 8:
            out["issues"].append("组 EP%02d—EP%02d 有 %d 集，超过 8 集上限" % (f, t, size))
        if size < 5 and i < len(gs) - 1:
            out["issues"].append("组 EP%02d—EP%02d 只有 %d 集，低于 5 集（末组除外）" % (f, t, size))
        if i == 0:
            if h not in ("", "无"):
                out["issues"].append("第一组组头应写「无」，现在写的是「%s」" % h)
        else:
            if not h:
                out["issues"].append("组 EP%02d—EP%02d 组头没写上一集路径" % (f, t))
            elif h == "上一集":
                out["issues"].append("组 EP%02d—EP%02d 组头写的是「上一集」，要写 06_分镜/EPxx.md" % (f, t))
            elif h != "无" and not re.search(r"EP\d+\.md$", h):
                out["issues"].append("组 EP%02d—EP%02d 组头路径不像 06_分镜/EPxx.md：%s" % (f, t, h))
    if covered != expected:
        miss = sorted(set(expected) - set(covered))
        dup = sorted({x for x in covered if covered.count(x) > 1})
        out["issues"].append("组表覆盖不完整/不连续：缺 %s，重 %s" % (miss[:8], dup[:8]))
    fill = bool(d.get("fill"))
    out["fill"] = fill
    try:
        target = int(d.get("target")) if d.get("target") is not None else None
    except Exception:
        target = None
    out["target"] = target
    if fill:
        for (f, t, h, fc, seam) in gs:
            if h not in ("", "无"):
                out["issues"].append(
                    "fill 模式下组 EP%02d—EP%02d 组头应写「无」（强切不等上一集），现在写的是「%s」" % (f, t, h))
        if target and len(gs) < target:
            out["issues"].append(
                "组数 %d 少于目标 %d：16 路补齐没做全（集数撑得住时必须补到目标组数）" % (len(gs), target))
    forced = [(f - 1, f) for (f, t, h, fc, seam) in gs if fc and f > 1]
    out["forced_cuts"] = ["EP%02d→EP%02d" % (a, b) for a, b in forced]
    if forced and n >= len(expected):
        rp = os.path.join(P, "_jobs", "强制切点接戏.md")
        txt = ""
        if os.path.isfile(rp):
            try:
                txt = io.open(rp, encoding="utf-8").read()
            except Exception:
                txt = ""
        missing = []
        for a, b in forced:
            if not txt or ("EP%02d" % a) not in txt or ("EP%02d" % b) not in txt:
                missing.append("EP%02d→EP%02d" % (a, b))
        if missing:
            out["issues"].append(
                "强切点缺接戏回修结论（_jobs/强制切点接戏.md）：%s" % "、".join(missing[:10]))
    try:
        conc = int(d.get("concurrency"))
    except Exception:
        conc = None
    out["concurrency"] = conc
    if conc is None:
        out["issues"].append("组表没写 concurrency（分镜段标准 16）")
    elif conc != 16:
        out["issues"].append("组表 concurrency=%d，分镜段标准是 16" % conc)
    if conc and len(gs) > conc:
        out["issues"].append("组数 %d > 并发 %d，会分轮；确认接续表已写轮次" % (len(gs), conc))
    out["ok"] = not out["issues"]
    return out


def stage_audit(P):
    """v3 拆两段（常驻 SKILL + 30 资产段 / 31 分镜段）后的阶段门禁：
    ① 已进④（有分镜产物）但 _jobs/阶段报告.md 无 storyboard 已读记录 → 绕过阶段门禁；
    ② 有记录但记录里的 sha256 与当前 references/31_分镜成片段.md 不符 → 阶段文件改过未重读。
    只对 v3 项目生效（有阶段报告，或项目在封闭测试台根下），v2 项目不报。"""
    out = []
    try:
        report = os.path.join(P, "_jobs", "阶段报告.md")
        if project_flow_version(P) != "v3":
            return out
        sb_dir = os.path.join(P, "06_分镜")
        sb = [f for f in glob.glob(os.path.join(sb_dir, "*.md"))
              if re.match(r"EP\d+\.md$", os.path.basename(f))] if os.path.isdir(sb_dir) else []
        groups = glob.glob(os.path.join(P, "_jobs", "storyboard", "*.groups.json"))
        started = bool(sb or groups)
        if not started:
            return out
        rows = _stage_rows(P)
        hit = [r for r in rows if r and r[0] == "storyboard"]
        target = os.path.join(V3_SKILL, "references", "31_分镜成片段.md")
        cur = _sha12(target) if os.path.isfile(target) else ""
        if not hit:
            out.append((
                "绕过阶段门禁",
                "已有 06_分镜/_jobs/storyboard 产物，但 _jobs/阶段报告.md 里没有 storyboard 的已读记录："
                "没读 references/31_分镜成片段.md（v3 拆分段）就进了④",
                "stage-gate", "skip-step"))
        elif cur and hit[-1][2] != cur:
            out.append((
                "阶段文件被改后未重读",
                "阶段报告记录的 sha256=%s，当前 references/31_分镜成片段.md=%s："
                "阶段文件读过之后被改过（技能更新也会触发），先重读并重新 record 再往前跑："
                "python -I -X utf8 scripts/stage.py record --project \"%s\" --stage storyboard --read references/31_分镜成片段.md"
                % (hit[-1][2], cur, P),
                "stage-gate", "skip-step"))
    except Exception:
        return out
    return out


def board_probes(P):
    # 已登记到 _jobs/探针台账.md 的节点视为已归档处理，不再报（监工只报未处理项）
    if os.path.exists(os.path.join(P, "_jobs", "探针台账.md")):
        return {"count": 0, "names": []}
    """画布上非台账节点（探针/试排）：图片节点名不是 C/P/S 编号、也不带「·状态」的，说明没进 03_设定图 台账。
    只读，不删除。"""
    try:
        cfg = jload(os.path.join(P, "_config.json"), {}) or {}
    except Exception:
        cfg = {}
    pid = cfg.get("libtv_project")
    lib = libtv_bin()
    if not pid or not os.path.isfile(lib):
        return {"checked": False}
    try:
        r = subprocess.run([lib, "node", "list", "-p", str(pid)],
                           capture_output=True, text=True, encoding="utf-8", timeout=90)
        nodes = (json.loads(r.stdout or "{}").get("nodes") or [])
    except Exception:
        return {"checked": False}
    bad = []
    for node in nodes:
        if node.get("type") != "image":
            continue
        name = (node.get("name") or "").strip()
        if not name or BOARD_STD_NAME.match(name) or "·" in name:
            continue
        # 2026-12-01：平面图/布局/分区/资产合图上传版是 v3 流程内的参考节点，不算探针
        if any(k in name for k in ("平面图", "布局", "分区", "资产合图", "上传版")):
            continue
        bad.append(name)
    return {"checked": True, "count": len(bad), "probes": bad[:20]}


ASSET_ISSUE_IDS = {"board-probes", "failed-jobs", "scene-prompts", "voices", "coverage", "asset-spec"}
ASSET_AUDIT_FILE = os.path.join(DATA_DIR, "asset-audit.md")


# ===== 2026-12-07 对齐 v3：45 号资产分级 / p2x·p3x 完全换装 / reuse_of / 场景 21:9 =====
# 判据源：v3 2026-12-07 现版（45 号分级、37 号三视图、43/44 号面部模板、20 号合图上下拼、
# SKILL.md 固定模型表）。监工只核「件数 / 阶段路由 / 画幅 / 短边」这类客观项；
# 版式措辞、面部占比、素不素等画面细节以 v3 模板与门禁为准，不复制进监工判据（复制必漂）。
ASSET_TABLE_REL = os.path.join("01_总表", "assets.json")
LIGHT_TIERS = ("龙套", "群演")      # 45 号：走 build_light_jobs，只出清理画报/群像，无三视图/合图
SPEC_TOL = {"16:9": 0.06, "21:9": 0.14, "4:3": 0.08, "3:2": 0.06}
SPEC_TOL_RATIO = {"16:9": 16 / 9, "21:9": 21 / 9, "4:3": 4 / 3, "3:2": 3 / 2}
# 画幅规则生效日：早于该日期的旧版产物不按新画幅判错（v3 明确旧图不自动重做/重拼）
SPEC_RULE_SINCE = {"21:9": "2026-12-06", "4:3": "2026-12-01"}


def _spec_rule_ok(f, label):
    """旧版产物不判：文件 mtime 早于该画幅规则的生效日 → 跳过。"""
    since = SPEC_RULE_SINCE.get(label)
    if not since:
        return True
    try:
        return time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(f))) >= since
    except Exception:
        return True
SCENE_VIEWS = ("正面", "反面", "左侧", "右侧", "细节", "斜俯", "拼版", "轴测")
# 版本变体 / 裁图 / 缩略 / 对比 / 第二张：不是现行标准产物名，不判规格（旧版产物不算错）
AUX_NAME_RX = re.compile(r"(_small|_thumb|缩略|裁图|_近景|_肖像|_cmp_|_sheet_|_stack|"
                         r"_v\d|_重出|_候选|_旧|_bak|_备份|图横排|_对比|_原画报_)")


def asset_table(P):
    """v3 资产总表（01_总表/assets.json），读不出返回 []。"""
    try:
        d = jload(os.path.join(P, ASSET_TABLE_REL), {}) or {}
        return [a for a in (d.get("assets") or []) if isinstance(a, dict)]
    except Exception:
        return []


def sid_index(P):
    """sid -> (asset, state)。"""
    out = {}
    for a in asset_table(P):
        for s in a.get("states") or []:
            if isinstance(s, dict) and s.get("sid"):
                out[s["sid"]] = (a, s)
    return out


def sid_tier(P, sid, table=None):
    """45 号四档：主角及主要配角 / 主要配角 / 配角 / 龙套 / 群演。没写 tier 的旧项目返回空。"""
    table = table if table is not None else asset_table(P)
    cid = str(sid).split("-")[0]
    for a in table:
        if str(a.get("id") or "") == cid or str(a.get("name") or "") == cid:
            return str(a.get("tier") or "").strip()
    return ""


def light_sids(P, table=None):
    """龙套/群演的状态号：按规定不出三视图/合图/独立面部，不参与三件套与提示词缺判定。"""
    table = table if table is not None else asset_table(P)
    out = set()
    for a in table:
        if str(a.get("tier") or "").strip() in LIGHT_TIERS:
            for s in a.get("states") or []:
                if isinstance(s, dict) and s.get("sid"):
                    out.add(s["sid"])
    return out


def reuse_sids(P):
    """reuse_of 状态：按规定不出图，不参与「提示词/图片缺」判定。返回 {sid: 解析目标}。"""
    idx = sid_index(P)
    out = {}
    for sid, (_a, st) in idx.items():
        if not st.get("reuse_of"):
            continue
        cur, seen = sid, set()
        while cur in idx and idx[cur][1].get("reuse_of") and cur not in seen:
            seen.add(cur)
            cur = idx[cur][1]["reuse_of"]
        out[sid] = cur if cur in idx else ""
    return out


def _spec_expect(sub, name, P, table):
    """按现行流程的标准产物名判画幅，返回 (want_ratio, label) 或 None（不判）。"""
    if AUX_NAME_RX.search(name):
        return None
    stem = os.path.splitext(name)[0]
    m = re.match(r"^([CPSO]\d{3}(?:-\d+)?)(?:_(.+))?$", stem)
    if not m:
        return None
    sid, suffix = m.group(1), (m.group(2) or "")
    prefix = sid[0]
    if sub == "03_设定图":
        if suffix == "基准":                       # 场景 p2 首状态源图（Image 16:9）
            return (16 / 9, "16:9")
        if prefix == "S" and suffix in SCENE_VIEWS:  # p2b 补充机位/斜俯（2026-12-06 起 21:9）
            return (21 / 9, "21:9")
        if suffix:
            return None                            # 其它 03 产物不判
        return (16 / 9, "16:9")                    # 角色画报 / 道具 / 非人 / 旧场景状态
    if sub == "04_精修":
        if suffix in ("面部", "状态面部", "头部"):
            return (21 / 9, "21:9")
        if suffix in ("三视图", "全身"):
            return (4 / 3, "4:3")
        if suffix in ("资产合图", "状态合图", "合图"):
            return ("合图", "合图")                # 2026-12-07 起上下拼，比例不固定，只查短边
        if suffix == "画报资产":                   # 龙套清理版（45 号 2.3）
            return (16 / 9, "16:9")
        if suffix == "群像资产":                   # 群演清理版（45 号 2.4）
            return (21 / 9, "21:9")
        if suffix in ("联合", "U", "union"):
            return (16 / 9, "16:9")
        return None
    if sub == "05_多状态":
        if suffix in ("三视图", "全身"):
            return (4 / 3, "4:3")
        if suffix in ("资产合图", "状态合图", "合图"):
            return ("合图", "合图")
        if suffix in ("面部", "状态面部"):
            return (21 / 9, "21:9")
        if suffix in ("联合", "U", "union"):
            return (16 / 9, "16:9")
        if suffix:
            return None
        if prefix == "S":                          # p3b 场景后续状态终稿（Seedream 直出 21:9）
            return (21 / 9, "21:9")
        return None                                # 角色裸 <sid>.png 不判（剧情单图由 pair 门禁抓）
    return None


def asset_spec_problems(P):
    """资产图规格（2026-12-07 对齐 v3）：
    - 角色画报 16:9；p3a/p3x 面部 21:9、三视图 4:3；合图（上下拼）只查短边 ≥1000；
    - 龙套清理画报 16:9、群演群像资产 21:9；配角三视图 2K、群像 3K 等画质由 v3 脚本定，
      监工只卡短边 ≥1000（2K 起），不按 3K 卡；
    - 场景：p2 基准 16:9、p2b 补充机位 21:9、p3b 后续状态终稿 21:9、p3g 清理终稿 21:9；
    - p4s 站位图按 `_config.p4s_ratio → plate_ratio → 21:9` 核画幅；
    - 只核标准产物名；版本变体/裁图/缩略/第二张一律不判（旧版产物不算错）。
    """
    problems = []
    try:
        from PIL import Image
    except Exception:
        return problems
    table = asset_table(P)

    def _size(f):
        try:
            with Image.open(f) as im:
                return im.size
        except Exception:
            return None

    for sub in ("03_设定图", "04_精修", "05_多状态"):
        d = os.path.join(P, sub)
        if not os.path.isdir(d):
            continue
        for f in glob.glob(os.path.join(d, "*.png")):
            wh = _size(f)
            if not wh or not wh[1]:
                continue
            w, h = wh
            name = os.path.basename(f)
            exp = _spec_expect(sub, name, P, table)
            if not exp:
                continue
            want, label = exp
            if want == "合图":
                if min(w, h) < 1000:
                    problems.append("%s %dx%d 合图短边低于2K" % (name, w, h))
                continue
            if not _spec_rule_ok(f, label):
                continue                            # 旧版产物：不按新画幅判错
            ratio = w / h
            if abs(ratio - want) > SPEC_TOL.get(label, 0.06):
                problems.append("%s %dx%d 非%s" % (name, w, h, label))
            elif min(w, h) < 1000:
                problems.append("%s %dx%d 低于2K" % (name, w, h))

    # p3g 清理终稿：Seedream 5.5 / 2K / 21:9（2026-12-06 起从 16:9 扩到 21:9）
    for f in glob.glob(os.path.join(P, "03_设定图", "_清理终稿", "*.png")):
        wh = _size(f)
        if not wh or not wh[1]:
            continue
        w, h = wh
        if not _spec_rule_ok(f, "21:9"):
            continue
        if abs(w / h - 21 / 9) > SPEC_TOL["21:9"]:
            problems.append("%s %dx%d 非21:9（p3g 清理终稿）" % (os.path.basename(f), w, h))

    # p4s 站位图：默认跟场景终稿 21:9；旧项目显式 plate_ratio 16:9 的仍 16:9；p4s_ratio 点名优先
    try:
        cfg = jload(os.path.join(P, "_config.json"), {}) or {}
        pr = str(cfg.get("plate_ratio") or "21:9")
        want_label = str(cfg.get("p4s_ratio") or pr)
        if want_label in SPEC_TOL:
            for f in glob.glob(os.path.join(P, "05_多状态", "_站位图", "*.png")):
                wh = _size(f)
                if not wh or not wh[1]:
                    continue
                w, h = wh
                if not _spec_rule_ok(f, want_label):
                    continue
                if abs(w / h - SPEC_TOL_RATIO[want_label]) > SPEC_TOL.get(want_label, 0.06):
                    problems.append("%s %dx%d 非%s（p4s 站位图）" % (os.path.basename(f), w, h, want_label))
    except Exception:
        pass
    return problems[:12]


def log_asset_audit(P, rep):
    """资产问题审计台账：P0 问题逐条落盘（时间/项目/类型/证据），供向工作流问责。同日同项目同类同摘要去重。"""
    existing = ""
    try:
        if os.path.exists(ASSET_AUDIT_FILE):
            existing = io.open(ASSET_AUDIT_FILE, encoding="utf-8").read()
    except Exception:
        existing = ""
    lines = []
    for issue in (rep.get("anomalies") or []) + (rep.get("warnings") or []):
        if len(issue) > 2 and issue[2] in ASSET_ISSUE_IDS:
            snippet = (issue[1] or "")[:40]
            if ("｜%s｜%s｜" % (os.path.basename(P), issue[2])) in existing and snippet in existing:
                continue
            lines.append("- %s｜%s｜%s｜%s｜%s" % (
                time.strftime("%m-%d %H:%M"), os.path.basename(P), issue[0],
                issue[2], (issue[1] or "")[:160]))
    if not lines:
        return
    try:
        with io.open(ASSET_AUDIT_FILE, "a", encoding="utf-8") as f:
            if not existing:
                f.write("# 资产问题审计台账（P0）\n\n时间｜项目｜问题｜类型｜证据\n\n")
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass


def p4s_issue(P, cfg, chain, anomalies):
    """p4s 站位图判据（2026-12-03：两条真人路线都出；2026-12-07：默认画幅跟场景终稿 21:9，
    旧项目显式 plate_ratio 16:9 的仍 16:9，p4s_ratio 用户点名才写；竖屏取条暂停）。
    该有却没有、有却没审、审了 fail；3D 路线不查；还没进场景段不催。"""
    if not isinstance(cfg, dict):
        return None
    style = str(cfg.get("style") or "")
    if style != "real":
        return None
    md = ""
    for f in sorted(glob.glob(os.path.join(P, "06_分镜", "EP*.md"))):
        if not re.match(r"EP\d+\.md$", os.path.basename(f)):
            continue
        try:
            md += io.open(f, encoding="utf-8", errors="ignore").read()
        except Exception:
            pass
        if "站位" in md:
            break
    if "站位" not in md:
        return None
    c = chain or {}
    if not c.get("p3g清理终稿"):
        return None
    p4s = os.path.join(P, "_jobs", "p4s.json")
    if not os.path.isfile(p4s):
        return ("站位图缺失", "分镜稿有站位段，但没有 _jobs/p4s.json（②-S 之后、⑤ 之前必须出 p4s）", "station-p4s", "action", {})
    try:
        d = json.load(io.open(p4s, encoding="utf-8"))
    except Exception:
        return ("站位图作业读不出", "p4s.json 解析失败", "station-p4s", "action", {})
    jobs = [j for j in (d.get("jobs") or []) if isinstance(j, dict)]
    if not jobs:
        return ("站位图缺失", "p4s.json 里没有作业", "station-p4s", "action", {})
    done = [j for j in jobs if j.get("state") in ("done", "generated") and j.get("url")]
    passed = [j for j in done if j.get("visual_verdict") == "pass"]
    failed = [j for j in done if j.get("visual_verdict") == "fail"]
    unread = [j for j in done if not j.get("visual_verdict")]
    todo = [j for j in jobs if j not in done]
    if unread:
        names = "、".join(str(j.get("sid") or j.get("job_id") or "?") for j in unread[:5])
        return ("站位图未审", "%d 张 p4s 已出图但没登记审查结论：%s" % (len(unread), names), "station-p4s", "action", {})
    if not passed:
        return ("站位图待出", "%d 张 p4s 还没出图（②-S 之后、⑤ 之前必须出）" % len(todo), "station-p4s", "action", {})
    if failed:
        names = "、".join(str(j.get("job_id") or j.get("blocking") or "?") for j in failed[:5])
        return ("站位图不合格", "%d 张 p4s 审为 fail：%s（等用户点名重出）" % (len(failed), names), "station-p4s", "action", {})
    if not passed:
        return ("站位图缺失", "没有一张 p4s 通过像素审查", "station-p4s", "action", {})
    return None


def video_issue(P, cfg):
    """视频段判据（2026-12-03 用户指出监工漏报）：
    ① 作业里 state=run_failed / blocked 的组（提交失败、依赖挂起）；
    ② 有 node_ready/running 但超过 40 分钟没有新成片；
    ③ 画布节点 taskInfo.status=6（提交失败）——只在有 ep*_video.json 时按作业状态判，避免每次读画布。
    """
    import glob as _glob
    vids = sorted(_glob.glob(os.path.join(P, "_jobs", "ep*_video.json")))
    if not vids:
        return None
    failed, blocked, stalled = [], [], 0
    newest = 0
    out_dir = os.path.join(P, "08_成片")
    for f in vids:
        try:
            d = json.load(io.open(f, encoding="utf-8"))
        except Exception:
            continue
        ep = os.path.basename(f).split("_")[0].upper()
        for j in d.get("jobs") or []:
            if not isinstance(j, dict):
                continue
            st = j.get("state")
            if st == "run_failed":
                failed.append(f"{ep}-{j.get('g')}")
            elif st == "blocked" and j.get("blocked_by") == "gate":
                blocked.append(f"{ep}-{j.get('g')}")
            elif st in ("node_ready", "pending") and j.get("run"):
                stalled += 1
    if os.path.isdir(out_dir):
        for root, _dirs, files in os.walk(out_dir):
            for x in files:
                try:
                    m = os.path.getmtime(os.path.join(root, x))
                except Exception:
                    continue
                newest = max(newest, m)
    mins = int((time.time() - newest) / 60) if newest else 9999
    if failed:
        return ("视频提交失败", "%d 组视频没提交成功：%s（点开画布会出现红色「提交失败」）"
                % (len(failed), "、".join(failed[:6])), "video-failed", "action", {"forced": True})
    if newest and mins >= 40 and stalled:
        return ("视频停着", "最近一次出片 %d 分钟前，还有 %d 组已触发没出片" % (mins, stalled),
                "video-stalled", "action", {})
    if blocked:
        return ("视频被门禁拦", "%d 组在 gate 状态：%s" % (len(blocked), "、".join(blocked[:6])),
                "video-gate", "action", {})
    return None


def project_report(P, skill, sessions=None):
    # 2026-11-30：判定用的 skill 跟着项目流程走——v3 项目用 v3 的门禁脚本（audit_run 等），不再一律 v2
    _flow = project_flow_version(P)
    _skill = V3_SKILL if (_flow == "v3" and os.path.isdir(V3_SKILL)) else skill
    name = os.path.basename(P)
    rep = {"project": name, "path": P, "anomalies": [], "warnings": [], "info": []}
    rep["flow_version"] = _flow
    rep["skill_used"] = os.path.basename(os.path.normpath(_skill))
    # 2026-12-01：每项目挂自己的对齐信息，v3 项目不再显示 v2 快照/版本号
    try:
        rep["align"] = align(_skill)
    except Exception:
        rep["align"] = None
    # 最后改动看整个项目（排除 _监控 等查看器产物）；只统计 06_分镜/_jobs 会把
    # 还停在提示词/资产阶段的项目误判成“停摆”
    latest = newest_mtime(P)
    rep["last_change"] = time.strftime("%m-%d %H:%M", time.localtime(latest)) if latest else None
    rep["minutes_since_change"] = round((time.time() - latest) / 60, 1) if latest else None

    js = jobs_summary(P)
    c = stage_chain(P, _flow)
    rep["chain"] = c
    done, nxt = chain_gap(c, _flow)
    rep["chain_done"] = done
    rep["next_step"] = nxt

    # 2026-12-04 用户令：16 路切组进监管项（组表缺失/组边界/组头路径/并发）
    try:
        ga = group_audit(P, c)
        rep["group_audit"] = ga
        for msg in ga.get("issues") or []:
            rep["warnings"].append(("分镜切组", msg))
    except Exception as e:
        rep["group_audit"] = {"ok": False, "issues": [str(e)]}
        rep["warnings"].append(("分镜切组", "组表核验异常：" + str(e)))

    # 用户改稿重定基准留痕（2026-12-03 用户令）：seal 带 user_edit.waived 是合法基准，不报绕过内容门禁
    waived_eps = set()
    for f in glob.glob(os.path.join(P, "_jobs", "storyboard", "EP*.seal.json")):
        d = jload(f, {}) or {}
        if isinstance(d, dict) and d.get("user_edit"):
            m = re.search(r"EP(\d+)", os.path.basename(f))
            if m:
                waived_eps.add(m.group(1))
    if waived_eps:
        rep["info"].append("已按用户改稿重定基准 %d 集（seal.user_edit.waived，内容门禁降级记录）：%s"
                           % (len(waived_eps), "、".join("EP" + x for x in sorted(waived_eps)[:8])))

    # ④c 台词审核：封存了但审核没跟上（用户改稿 waived 的集不计）
    waived_missing = 0
    try:
        _da_eps = set()
        for f in glob.glob(os.path.join(P, "_jobs", "**", "EP*.dialogue*.json"), recursive=True):
            m = re.search(r"EP(\d+)\.dialogue(_audit)?\.json$", os.path.basename(f))
            if m:
                _da_eps.add(m.group(1))
        waived_missing = len([x for x in waived_eps if x not in _da_eps])
    except Exception:
        waived_missing = 0
    if c["封存"] and c["台词审核"] + waived_missing < c["封存"]:
        rep["warnings"].append(("④c未全", "台词审核 %d 集 < 封存 %d 集：封存前应过 dialogue_audit"
                                % (c["台词审核"], c["封存"])))

    # 停点②必须有用户确认记录：首轮资产与音色都终态、分镜已开，但没有确认文件 → 报绕过
    try:
        _cfs = confirm_files(P)
        has_confirm = any(os.path.exists(f) for f in _cfs)
        # v3 终态含 failed/skipped（隔离也是终态）；只看 done>=total 会把“失败已隔离”当未终态
        asset_done = bool(c.get("资产作业")) and all(
            (v.get("terminal") if v.get("terminal") is not None else (v.get("done") or 0)) >= (v.get("total") or 0)
            for v in (c.get("资产作业") or {}).values())
        if asset_done and (c.get("音色") or 0) > 0 and (c.get("分镜稿") or 0) > 0 and not has_confirm:
            scope = "首轮资产（角色、道具与角色音色）" if _flow == "v3" else "资产图与音色"
            rep["anomalies"].append(("停点②绕过", "%s都已终态、分镜也已开始，但项目里没有停点②的用户确认记录（_jobs/停点②确认.md / 资产确认.md）" % scope, "skip-step", "history"))
        rep["anomalies"] += stage_audit(P)
        rep["anomalies"] += multi_state_gate(P, rep.get("flow_version") or "v2")
        rep["anomalies"] += tier_audit(P, rep.get("flow_version") or "v2")
        try:
            _debt = audit_debt(P)
            if _debt:
                rep["warnings"].append(_debt)
        except Exception:
            pass
    except Exception:
        pass

    try:
        _cfg = jload(os.path.join(P, "_config.json"), {}) or {}
        _p4 = p4s_issue(P, _cfg, rep.get("chain") or {}, rep["anomalies"])
        if _p4:
            rep["anomalies"].append(_p4)
    except Exception:
        pass
    try:
        _v = video_issue(P, jload(os.path.join(P, "_config.json"), {}) or {})
        if _v:
            rep["anomalies"].append(_v)
    except Exception:
        pass

    # 停点②绕过：分镜开始早于首轮资产确认
    sb_first, asset_last = storyboard_first_mtime(P), asset_last_mtime(P)
    if sb_first and _flow == "v3":
        # v3：场景源图/清理在分镜之后，asset_last 必然晚于分镜 → 不能拿它当闸；
        # 改用「用户确认首轮资产」的落盘时间做闸（2026-12-01 审计指出旧口径必误报）。
        _cm = [os.path.getmtime(f) for f in confirm_files(P) if os.path.exists(f)]
        _cm = max(_cm) if _cm else 0
        if _cm and sb_first < _cm - 120:
            rep["anomalies"].append((
                "跳步/绕过停点②",
                "最早分镜稿 %s 早于首轮资产确认 %s：v3 要求首轮资产（角色、道具与角色音色）全终态并经用户确认后才开全剧分镜"
                % (fmt_ts(sb_first), fmt_ts(_cm))))
        elif not _cm and asset_last and sb_first < asset_last - 120:
            rep["anomalies"].append((
                "跳步/绕过停点②",
                "最早分镜稿 %s 早于首轮资产最后动作 %s，且项目里没有首轮资产的用户确认记录"
                % (fmt_ts(sb_first), fmt_ts(asset_last))))
    elif sb_first and asset_last and sb_first < asset_last - 120:
        rep["anomalies"].append((
            "跳步/绕过停点②",
            "最早分镜稿 %s 早于资产最后动作 %s：v2.6 要求资产处理全部终态且用户确认后才开全剧分镜"
            % (fmt_ts(sb_first), fmt_ts(asset_last))))

    # 音色账：voices.json 空但有绑定/需求
    vj = jload(os.path.join(P, "07_音色", "voices.json"), {}) or {}
    bind = jload(os.path.join(P, "07_音色", "voice_bind.json"), {}) or {}
    need = vj.get("need") or [] if isinstance(vj, dict) else []
    voices = vj.get("voices") if isinstance(vj, dict) else None
    bind_ok = [k for k, v in bind.items() if isinstance(v, dict) and v.get("status") == "ok"] if isinstance(bind, dict) else []
    if (not voices) and (bind_ok or need):
        rep["warnings"].append((
            "音色账不符",
            "voices.json.voices 为空，但 voice_bind 有 %d 条 ok、need %d 个：⑤ 前 voices.py gate 会拦，先 record 补账"
            % (len(bind_ok), len(need))))

    # 资产段完整性：状态总数 vs 提示词数 vs 出图数（p3b 多状态漏跑的唯一可靠判据）
    # 2026-11-28 修正两处误报口径：
    #   ① 场景资产后置到流程④之后（scene_coverage.json 生成前），场景状态不计入“资产图未全”；
    #   ② 已 failed/隔离的状态属“资产处理终态”，不算“未终态”，只在资产问题清单里记账。
    try:
        asset_scan(P)
        status_data = jload(os.path.join(P, "_监控", "status.json"), {}) or {}
        sections = status_data.get("sections") or []
        rows = {}
        for sec in sections:
            key = sec.get("key")
            data = sec.get("data") or {}
            if key == "s1_prompts":
                items = data.get("chars") or []
            elif key in ("s2_char_assets", "s3_prop_assets"):
                items = data.get("items") or []
            else:
                continue
            for it in items:
                for st in it.get("states") or []:
                    sid = st.get("sid")
                    if sid:
                        rows[sid] = st
        if not rows:
            # 兜底：status.json 没解析出状态时，直接用 assets.json 的状态清单 + 提示词文件存在性计数
            try:
                _a = (jload(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []
                for it in _a:
                    for st in it.get("states") or []:
                        sid = st.get("sid") if isinstance(st, dict) else None
                        if not sid:
                            continue
                        pf = os.path.join(P, "02_提示词", str(sid) + ".md")
                        rows[sid] = {"sid": sid, "prompt": os.path.exists(pf)}
            except Exception:
                pass
        has_cov = os.path.exists(os.path.join(P, "01_总表", "空间档案", "scene_coverage.json"))
        # v3：场景源图是分镜后第二轮（②-S），场景状态永远不参与「资产图未全」判定
        if _flow == "v3" or not has_cov:
            rows = {sid: st for sid, st in rows.items() if not str(sid).startswith("S")}
        # 2026-12-07：45 号轻资产（龙套/群演）只出清理画报/群像，没有三件套，也不写逐状态
        # 02 提示词；reuse_of 状态按规定不出图。两者都不参与「提示词缺 / 图片缺」判定。
        _light_rows = light_sids(P)
        _reuse_rows = reuse_sids(P)
        if _light_rows or _reuse_rows:
            rows = {sid: st for sid, st in rows.items()
                    if sid not in _light_rows and sid not in _reuse_rows}
        failed = set()
        for jf in glob.glob(os.path.join(P, "_jobs", "*.json")):
            try:
                doc = jload(jf, {}) or {}
                for j in doc.get("jobs") or []:
                    if j.get("state") == "failed":
                        failed.add(j.get("sid"))
            except Exception:
                continue
        for iss in (jload(os.path.join(P, "_审查", "出图问题.json"), []) or []):
            if isinstance(iss, dict) and iss.get("sid"):
                failed.add(iss.get("sid"))
        states_n = len(rows)
        prompts_n = sum(1 for st in rows.values() if st.get("prompt"))
        missing = [sid for sid, st in rows.items()
                   if sid not in failed and not any((st.get("images") or {}).values())]
        images_n = states_n - len(missing)
        if states_n and prompts_n < states_n:
            _gap = "状态 %d 个、提示词 %d 个、缺 %d 个" % (states_n, prompts_n, states_n - prompts_n)
            _mins = rep.get("minutes_since_change")
            _busy = _mins is not None and _mins <= 10
            if _busy:
                # 2026-11-30 修正：提示词正在写（项目近 10 分钟仍在动）不算错误，不占“必须处理”
                rep["warnings"].append((
                    "资产段进行中",
                    _gap + " → wb 近 %d 分钟仍在写提示词，属正常推进；停超过 10 分钟仍未补齐再报" % round(_mins),
                    "asset-spec", "info"))
            else:
                rep["anomalies"].append((
                    "资产段未完成（多状态提示词缺）",
                    _gap + " → p3b 多状态图出不来（先补提示词+核对，再编译 p3b）",
                    "asset-spec", "action"))
        elif missing and (c.get("分镜稿") or 0) > 0:
            _desc = "状态 %d 个、已出图 %d 张、未终态 %d 个；分镜已开始但资产阶段未终态（应先补 p3b 再继续）" % (states_n, images_n, len(missing))
            _has_cf = any(os.path.exists(f) for f in confirm_files(P))
            if _flow == "v3" and _has_cf:
                # v3：用户已确认首轮资产（可能只授权了部分批次/集），其余状态属已授权范围外，
                # 不再算 P0；等点名或下一批。2026-12-01 修（合欢宗只授权 EP01/02 角色资产）。
                rep["warnings"].append(("资产图未全（已确认范围外）",
                                        _desc + "；用户已确认首轮资产，未出状态属授权范围外", "asset-spec", "info"))
            else:
                rep["anomalies"].append((
                    "资产图未全（多状态）", _desc, "asset-spec", "action"))
    except Exception:
        pass

    # 45 号轻资产（龙套/群演）：只出清理画报/群像，走 _jobs/light.json。没编作业或没出图，
    # 视频参考会缺；这条不进「三件套」判定，单独报。
    try:
        _light = light_sids(P)
        if _light:
            lp = os.path.join(P, "_jobs", "light.json")
            if not os.path.isfile(lp):
                rep["warnings"].append((
                    "轻资产未编作业",
                    "assets.json 里有 %d 个龙套/群演状态，但没有 _jobs/light.json：按 45 号先跑 build_light_jobs.py --phase poster/clean（清理版才是最终资产）"
                    % len(_light), "asset-spec", "info"))
            else:
                _ld = jload(lp, {}) or {}
                _jobs_l = [j for j in (_ld.get("jobs") or []) if isinstance(j, dict)]
                _pend = [j for j in _jobs_l if j.get("state") not in ("done", "purged", "failed", "skipped")]
                _fail = [j for j in _jobs_l if j.get("state") == "failed"]
                if _fail:
                    rep["anomalies"].append(("轻资产失败未处理",
                                             "龙套/群演 %d 条作业 failed（%s）：按 v3 失败分档处理，不自行重出"
                                             % (len(_fail), "、".join(str(j.get("job_id") or j.get("sid")) for j in _fail[:5])),
                                             "asset-spec", "action"))
                elif _pend:
                    rep["warnings"].append(("轻资产未出",
                                            "龙套/群演 %d 条作业未终态（%s）：清理版画报/群像没出，视频挂参考会缺"
                                            % (len(_pend), "、".join(str(j.get("job_id") or j.get("sid")) for j in _pend[:5])),
                                            "asset-spec", "action"))
    except Exception:
        pass

    # 提示词改过但核对没重核（轻量 mtime 守护；sha 口径与 review.py 不同，不用整文件 sha，避免假阳性）
    try:
        for pf in glob.glob(os.path.join(P, "02_提示词", "*.md")):
            sid = os.path.splitext(os.path.basename(pf))[0]
            rf = os.path.join(P, "02_提示词", "_核对", sid + ".json")
            if not os.path.exists(rf):
                continue
            if os.path.getmtime(rf) + 60 < os.path.getmtime(pf):
                rep["warnings"].append(("提示词改过未重核",
                                          "%s：核对结论比提示词旧，改提示词后必须重跑 review" % sid))
    except Exception:
        pass

    # 决策留痕 / 资产问题汇总
    dr = os.path.join(P, "_jobs", "决策记录.md")
    progressed = c["封存"] > 0 or c["分组"] > 0 or any((v.get("done") or 0) > 0 for v in js.values())
    if progressed and not os.path.exists(dr):
        rep["warnings"].append((
            "决策留痕缺失",
            "_jobs/决策记录.md 不存在：流程要求每个自主决策一行留痕（时间｜问题｜选项｜选定｜理由｜影响范围），停点②的资产问题与音色试听也应可查"))

    rep["jobs"] = js
    pend = sum(v.get("pending", 0) + v.get("submitted", 0) for v in js.values())
    rep["pending_jobs"] = pend

    # 画布布局 mode 自动修复（免费动作）：blocks → rows，防止新节点与旧图错位
    try:
        lp = os.path.join(P, "_jobs", "_layout.json")
        if os.path.exists(lp):
            ld = jload(lp, {}) or {}
            if ld.get("mode") == "blocks":
                ld["mode"] = "rows"
                with io.open(lp, "w", encoding="utf-8") as fh:
                    json.dump(ld, fh, ensure_ascii=False, indent=1)
                rep["info"].append("已自动把 _jobs/_layout.json 的 mode 由 blocks 改回 rows")
    except Exception:
        pass

    aud = audit(P, _skill)
    rep["audit"] = aud
    # 2026-12-07：v3 audit_run 对龙套/群演的旧口径报错已过滤，这里给一条可见提示
    try:
        if aud.get("filtered_light"):
            rep["info"].append("audit_run 有 %d 条报错只落在龙套/群演首状态提示词上：45 号轻资产设计在 01_总表/轻资产设计.json、没有逐状态 02，属 v3 audit_run 旧口径，不判项目" % int(aud.get("filtered_light") or 0))
    except Exception:
        pass
    _mins2 = rep.get("minutes_since_change")
    _busy2 = _mins2 is not None and _mins2 <= 10
    if _busy2 and (aud.get("errors") or []):
        # 2026-11-30 修正：项目近 10 分钟仍在动时，audit 缺项属“正在做”，不占“必须处理”
        rep["warnings"] += [("audit_run ⚠（推进中）", x, "audit", "info") for x in (aud.get("errors") or [])]
    else:
        rep["anomalies"] += [("audit_run ✗", x) for x in (aud.get("errors") or [])]
    rep["warnings"] += [("audit_run ⚠", x, "audit", "info") for x in (aud.get("warnings") or [])]

    # 资产段没到停点②：核对未过、资产图没出时，不能让链路判定“无缺口”，
    # 否则监工以为已收工，wb 停在非停点也看不出来
    if not rep.get("next_step"):
        audit_pending = aud.get("warnings") or []
        jobs_map = c.get("资产作业") or {}
        unfinished = [(k, v) for k, v in jobs_map.items() if (v.get("done") or 0) < (v.get("total") or 0)]
        if c.get("提示词") and (not jobs_map or unfinished):
            if audit_pending:
                rep["next_step"] = "③ 资产提示词核对未过（%d 条）且资产图未全 → 补核对后补出图" % len(audit_pending)
            elif unfinished:
                summary = "、".join("%s %s/%s" % (k, v.get("done") or 0, v.get("total") or 0) for k, v in unfinished)
                rep["next_step"] = "③ 资产图未全（%s）→ 处理失败/跳过状态后补出图" % summary
            else:
                rep["next_step"] = "③ 资产提示词已核对，资产图未出（0 张）→ 试跑 p2/p3a/p3b 出图"
    # 资产缺口待推进（2026-12-04 口径对齐 v3）：v3 只有两个停点，花积分是「报数字同一轮继续」，
    # 不许把「要不要重出」升成用户决策点。这里只报缺口与按 v3 失败分档该做什么，动作仍是推执行侧。
    _mins_gap = rep.get("minutes_since_change") or 0
    if rep.get("next_step") and "资产图未全" in str(rep.get("next_step")) and _mins_gap > 10:
        gap = []
        for jf in glob.glob(os.path.join(P, "_jobs", "*.json")):
            d = jload(jf, {}) or {}
            for job in (d.get("jobs") or []):
                sid = job.get("sid")
                if not sid:
                    continue
                state = job.get("state")
                out = job.get("out") or job.get("out_file")
                exists = bool(out) and os.path.exists(os.path.join(P, out))
                if state in ("failed", "skipped") or (state == "done" and out and not exists):
                    if sid not in gap:
                        gap.append(sid)
        if gap:
            rep["anomalies"].append(("资产缺口待推进",
                                     "%d 张未出图：%s。按 v3 失败分档继续推（非角色重跑同一节点最多 2 次；审核拦截先原样 1 次、再改写，非角色最多 5 轮；角色资产失败不 retry、只记录并隔离依赖），花积分先报数字、同一轮继续，不等用户拍板。" % (len(gap), "、".join(gap[:8])),
                                     "asset-gap", "action"))

    # 资产段做完但音色账空：下一阶段是 ③c 音色，不能让 next 空着（否则停摆监控失效）
    # 2026-11-30 修正：空壳项目（assets.json 缺失/提示词 0）不能算“资产做完”，否则新项目一上来就显示跳到音色
    asset_started = (
        os.path.exists(os.path.join(P, "01_总表", "assets.json"))
        or (c.get("提示词") or 0) > 0
        or bool(c.get("资产作业"))
    )
    if not rep.get("next_step") and not c.get("音色") and (c.get("分镜稿") or 0) == 0:
        if not asset_started:
            rep["next_step"] = "① 资产提取（assets.json 缺失且提示词 0 条）→ 先按 v3 ① 提取总表，别把空项目当资产完成"
            rep["warnings"].append((
                "资产段未开始",
                "01_总表/assets.json 不存在、02_提示词 0 条、_jobs 无资产作业：这是刚建目录的空壳项目，"
                "不是“资产已过”；先跑流程①提取（分段并发 → 主会话合并统一编号）",
                "asset-spec", "info"))
        else:
            # 2026-11-30 修正：资产段已有缺口（提示词缺/首状态缺）时不能跳到 ③c 音色
            asset_gap = any(("资产段" in str(x[0]) or "audit_run" in str(x[0])) for x in (rep.get("anomalies") or [])) \
                or any(("资产段进行中" in str(x[0]) or "推进中" in str(x[0])) for x in (rep.get("warnings") or []))
            if asset_gap:
                try:
                    _assets = (jload(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []
                    _n_states = sum(len(a.get("states") or []) for a in _assets)
                except Exception:
                    _assets, _n_states = [], 0
                rep["next_step"] = ("③ 资产提示词（%d 资产 / %d 状态，提示词 %d 条）→ 先补首状态提示词并过 check_prompts，再核对"
                                    % (len(_assets), _n_states, c.get("提示词") or 0))
            else:
                rep["next_step"] = "③c 音色（voices.json 空）→ 绑定/试听音色后进 ④ 分镜"
    # 资产段+音色都完了但分镜还没开始：下一阶段是 ④ 分镜
    if not rep.get("next_step") and not (c.get("分镜稿") or 0) and (c.get("音色") or c.get("资产作业")):
        rep["next_step"] = "④ 分镜（尚未开始）→ 按 v3 派工单出导演稿并封存"

    # 该重试没重试 / 作业状态没回写
    fails = run_log_fails(P)
    if fails:
        job_state = {}
        for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
            d = jload(f) or {}
            if not isinstance(d, dict):
                continue
            for j in (d.get("jobs") or []):
                if j.get("sid"):
                    job_state[j["sid"]] = j.get("state")
        res_out = {}
        for f in glob.glob(os.path.join(P, "_jobs", "*_result.json")):
            d = jload(f, {}) or {}
            if isinstance(d, dict):
                for k, v in d.items():
                    if isinstance(v, dict) and v.get("out"):
                        res_out[k] = v["out"]
        job_out = {}
        for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
            d = jload(f) or {}
            if not isinstance(d, dict):
                continue
            for j in (d.get("jobs") or []):
                if j.get("sid") and j.get("out"):
                    job_out[j["sid"]] = j["out"]

        def has_image(sid):
            for src in (res_out.get(sid), job_out.get(sid)):
                if src and os.path.exists(os.path.join(P, src.replace("/", os.sep))):
                    return True
            return False

        # 2026-12-01：v3 规定角色资产失败不 retry（记录原始错误、隔离依赖）。
        # 2026-12-04：审核拦截单独分档——视频不重试、删节点重建；图片/音色原样 1 次 + 改写最多 5 轮。
        job_type = {}
        for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
            d = jload(f) or {}
            if not isinstance(d, dict):
                continue
            for j in (d.get("jobs") or []):
                if j.get("sid"):
                    job_type[j["sid"]] = j.get("type") or ""

        REVIEW_RX = re.compile(r"policy|review|审核|违规|REVIEW_REJECTED|censor|portrait", re.I)
        # 2026-12-04 对齐 v3：额度/算力不足是「停批不重试」硬规则（SKILL.md·失败分类表；错误码 1200000136），
        # 不能报成「失败未处理、按 2 次重跑」，否则会让执行侧继续花钱。
        QUOTA_RX = re.compile(r"1200000136|resource|quota|算力|余额|额度|insufficient|exceeded.*(?:credit|budget)", re.I)
        is_video = lambda s: bool(re.match(r"^(?:EP\d+-)?G\d+$", str(s).strip(), re.I))

        retry, char_hold, recovered = {}, {}, []
        review_img, review_video, quota = {}, {}, {}
        for lg, sid, reason in fails:
            if has_image(sid):
                recovered.append(sid)
            elif QUOTA_RX.search(str(reason)):
                quota.setdefault(sid, reason)
            elif _flow == "v3" and job_type.get(sid) == "char":
                char_hold.setdefault(sid, reason)
            elif _flow == "v3" and REVIEW_RX.search(str(reason)):
                if is_video(sid):
                    review_video.setdefault(sid, reason)
                else:
                    review_img.setdefault(sid, reason)
            else:
                retry.setdefault(sid, reason)
        if quota:
            rep["anomalies"].append(
                ("额度不足·停批",
                 "run.log 报额度/算力不足（%s）：v3 规定不重试、不自动提预算，停付费项并报告；"
                 "本条**不要**按失败重跑处理" % "、".join("%s(%s)" % (k, v) for k, v in sorted(quota.items()))))
        if retry:
            rule = ("按 v3 重跑同一节点，最多提交 2 次（首次 + 1 次重跑）"
                    if _flow == "v3" else "按「没生成成功必须自动重试」重跑同一节点")
            rep["anomalies"].append(
                ("失败未处理", "run.log 失败且盘上没有图，%s：%s" % (rule, "、".join("%s(%s)" % (k, v) for k, v in retry.items()))))
        if review_img:
            rep["anomalies"].append(
                ("审核拦截未改写", "run.log 审核失败且盘上没有图（%s）：按 v3 先原样重提 1 次，仍拦截走「审核拦截改写」，非角色最多 5 轮（未成年/性/极端血腥 2 轮）；角色资产转子任务、只改语法不设上限"
                 % "、".join("%s(%s)" % (k, v) for k, v in sorted(review_img.items()))))
        if review_video:
            rep["anomalies"].append(
                ("视频审核未重建", "run.log 视频审核失败（%s）：v3 2026-12-03 用户令——不重试、不降画质、不拆尾段，删节点用 build_video_nodes --only Gxx 重建后重提"
                 % "、".join("%s(%s)" % (k, v) for k, v in sorted(review_video.items()))))
        if char_hold:
            rep["info"].append(
                "run.log 失败且盘上没有图的角色资产 %d 条（%s）：v3 规定角色资产失败不 retry，记录原始错误并隔离依赖，不催重跑"
                % (len(char_hold), "、".join(sorted(char_hold)[:6])))
        if recovered:
            rep["info"].append("run.log 失败记录里 %d 条已有图（%s…），属状态未回写"
                               % (len(set(recovered)), "、".join(sorted(set(recovered))[:5])))

    # pending 但结果文件已在盘上 → 状态没回写，先 reclaim，别重复出图
    res_keys = {}
    for f in glob.glob(os.path.join(P, "_jobs", "*_result.json")):
        d = jload(f, {}) or {}
        if isinstance(d, dict):
            for k, v in d.items():
                if isinstance(v, dict) and v.get("out"):
                    res_keys[k] = v["out"]
    stale_pend = []
    for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
        d = jload(f) or {}
        if not isinstance(d, dict):
            continue
        for j in (d.get("jobs") or []):
            sid = j.get("sid")
            if j.get("state") in ("pending", "submitted") and sid in res_keys:
                if os.path.exists(os.path.join(P, res_keys[sid].replace("/", os.sep))):
                    stale_pend.append(sid)
    if stale_pend:
        rep["info"].append("%d 条作业仍标 pending 但结果文件已在盘上（%s…）：先 reclaim 认领，别重复出图"
                           % (len(stale_pend), "、".join(stale_pend[:5])))

    miss = result_missing(P)
    if miss:
        rep["anomalies"].append(("结果缺文件", "%d 条 result 记录指向的文件不存在：%s"
                                 % (len(miss), ", ".join("%s/%s" % (k, o) for k, _, o in miss[:3]))))

    # 停滞判定（2026-12-03：先看监工台派给这个项目的 DSH 会话，活跃就不算停摆）
    _dsh_runners = dsh_runner_active(P, 10)
    rep["dsh_runners"] = _dsh_runners
    if rep["minutes_since_change"] is not None and rep["minutes_since_change"] > 15 and (pend or nxt or rep.get("next_step")):
        if _dsh_runners:
            rep["info"].append("本台派给此项目的会话 %d 个近 10 分钟有活动（%s）：不算停摆"
                               % (len(_dsh_runners),
                                  "、".join("%s %d 分钟前" % ((r.get("kind") or "任务"), r.get("minutes") or 0) for r in _dsh_runners[:3])))
        else:
            rep["anomalies"].append(("停摆", "作业/链路还有未完成项，但 _jobs 与分镜目录 %d 分钟没有更新"
                                     % round(rep["minutes_since_change"])))
    if c["scene_coverage"] and c["p3g清理终稿"] == 0:
        rep["warnings"].append(("场景段断点", "coverage 已有但还没有一张 p3g 清理终稿：源图或清理没往下走"))

    probes = board_probes(P)
    rep["board"] = probes
    if probes.get("count"):
        rep["anomalies"].append((
            "画布未入台账",
            "画布上有 %d 个非 C/P/S 编号的图片节点（%s…）：探针/试排产物，没进 03_设定图 台账；按现行规格核对（角色画报 16:9、场景终稿 21:9、合图短边≥1000），别混进正式资产"
            % (probes["count"], "、".join(probes.get("probes") or [])),
            "board-probes",
            "action",
        ))
    spec = asset_spec_problems(P)
    rep["asset_spec"] = spec
    if spec:
        rep["anomalies"].append((
            "资产图规格不符",
            "%d 张资产图尺寸不对（按 v3 2026-12-07 规格：角色画报/龙套清理 16:9、面部 21:9、三视图 4:3、场景终稿/群像 21:9、合图短边≥1000）：%s"
            % (len(spec), "；".join(spec[:4])),
            "asset-spec",
            "action",
        ))

    # 监工开关：关闭的项目不巡检、不自动处理、不报问题
    watch = read_watch(P)
    if not watch.get("enabled", True):
        rep["watch"] = False
        rep["anomalies"] = []
        rep["warnings"] = []
        rep["next_step"] = None
        rep["info"] = ["监工已暂停（用户关闭）：该项目不巡检、不自动处理；恢复请点「激活监工」。"] + rep["info"]
        return rep
    rep["watch"] = True

    # 用户手动停止 = 硬边界：清掉一切可执行结论，监工不接手
    us = detect_user_stop(P, sessions, latest)
    if us:
        rep["user_stop"] = us
        rep["info"] = ["用户已手动停止任务：监工不接手、不重跑、不 nudge。" + (us.get("note") or "")] + rep["info"]
        rep["warnings"] = []
        rep["anomalies"] = []
        rep["next_step"] = None
    else:
        rep["anomalies"] = classify_issues(rep["anomalies"])
        rep["warnings"] = classify_issues(rep["warnings"])
        active_recent = any((s.get("minutes_ago") or 1e9) <= 10 for s in (sessions or []))
        wb_busy = bool(active_recent and (rep.get("minutes_since_change") or 1e9) < 20)
        update_issue_state(rep, P, wb_busy)
        log_asset_audit(P, rep)
    if not rep.get("next_step"):
        # 兜底（2026-12-01）：任何项目都要有 next_step，返回 None 会让面板/报告出现空白
        try:
            _n_st = 0
            _a2 = (jload(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []
            # 2026-12-07：龙套/群演（45 号轻资产）与 reuse_of 状态不写逐状态提示词，不计入分母
            _skip = light_sids(P) | set(reuse_sids(P).keys())
            _n_st = sum(len([s for s in (a.get("states") or [])
                             if isinstance(s, dict) and s.get("sid") not in _skip])
                        for a in _a2)
            _n_pr = len([f for f in glob.glob(os.path.join(P, "02_提示词", "*.md"))
                         if os.path.splitext(os.path.basename(f))[0] not in _skip])
        except Exception:
            _n_st, _n_pr = 0, 0
        if _n_st and _n_pr < _n_st:
            rep["next_step"] = "③ 资产提示词（%d 状态，提示词 %d 条）→ 先补提示词并过 check_prompts" % (_n_st, _n_pr)
        elif _n_st:
            rep["next_step"] = "③c 音色 / ④ 分镜 → 资产提示词已齐，按 v3 继续"
        else:
            rep["next_step"] = "① 资产提取 → 先建总表"

    return rep


def pick_projects(arg=None):
    if arg:
        return [os.path.abspath(arg)] if os.path.isdir(arg) else []
    out = []
    if not os.path.isdir(PROJ_ROOT):
        return out
    forgotten = read_forgotten()
    for d in glob.glob(os.path.join(PROJ_ROOT, "*")):
        if not os.path.isdir(d):
            continue
        if os.path.basename(d).startswith("_"):
            continue
        if os.path.normcase(os.path.normpath(d)) in forgotten:
            continue
        if not os.path.exists(os.path.join(d, "_config.json")):
            continue
        mt = newest_mtime(d)
        if not mt:
            continue
        age_h = (time.time() - mt) / 3600
        pend = any(jobs_pending(f) for f in glob.glob(os.path.join(d, "_jobs", "*.json")))
        if age_h <= 12 or (pend and age_h <= 24):
            out.append(os.path.abspath(d))
    # 额外根：子目录项目（_售卖验收 等）
    seen = {os.path.normcase(os.path.abspath(x)) for x in out}
    for root in extra_roots():
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith("_") and not d.startswith(".")]
            depth = dirpath[len(root):].count(os.sep)
            if depth > 2:
                dirs[:] = []
                continue
            if "_config.json" not in files:
                continue
            try:
                names = os.listdir(dirpath)
            except Exception:
                continue
            if not any(marker in names for marker in MANJU_MARKERS):
                continue
            # 与顶层同一口径：只收在制项目（近 12h 有改动，或近 24h 有 pending）
            mt = newest_mtime(dirpath)
            age_h = (time.time() - mt) / 3600 if mt else 999
            pend = any(jobs_pending(f) for f in glob.glob(os.path.join(dirpath, "_jobs", "*.json")))
            if not (age_h <= 12 or (pend and age_h <= 24)):
                continue
            key = os.path.normcase(os.path.abspath(dirpath))
            if key not in seen:
                seen.add(key)
                out.append(os.path.abspath(dirpath))
    out.sort(key=newest_mtime, reverse=True)
    return out


def sess_judgement(sessions, projects):
    """无活跃会话 + 项目有缺口 → 无人推进。"""
    active = [s for s in sessions.get("sessions", []) if (s.get("minutes_ago") or 1e9) <= 15]
    flagged = []
    for p in projects:
        if p["minutes_since_change"] is not None and p["minutes_since_change"] > 15 and p["next_step"]:
            if not active:
                flagged.append((p["project"], "近 15 分钟没有 wb 会话活动，项目停在「%s」之前" % p["next_step"]))
    return active, flagged


def render(res, align_info):
    L = []
    L.append("# 监工巡检  %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    L.append("")
    L.append("## 版本对齐")
    if align_info:
        if align_info.get("drift") or align_info.get("missing") or align_info.get("new_files"):
            L.append("- ⚠ 与快照（%s，%s）不一致：漂移 %d，缺失 %d，新增 %d"
                     % (align_info.get("snapshot_version"), align_info.get("snapshot_aligned_at"),
                        len(align_info.get("drift") or []), len(align_info.get("missing") or []),
                        len(align_info.get("new_files") or [])))
            for x in (align_info.get("drift") or [])[:8]:
                L.append("  - 变了：%s" % x)
            for x in (align_info.get("new_files") or [])[:8]:
                L.append("  - 新增：%s" % x)
            L.append("  - 处理：重读 SKILL 四节并更新 references/流程对齐，然后重生成对齐快照")
        else:
            L.append("- ✅ 与快照一致（%s，核对 %d 个文件）"
                     % (align_info.get("snapshot_version"), align_info.get("checked")))
    L.append("")
    s = res.get("sessions") or {}
    L.append("## wb 会话")
    if s.get("error"):
        L.append("- 读库失败：%s（跳过会话层，只报项目层）" % s["error"])
    for x in (s.get("sessions") or [])[:6]:
        tag = "RUN" if (x.get("minutes_ago") or 1e9) <= 15 else "idle"
        L.append("- [%s] %s | %s | %s（%s 分钟前）"
                 % (tag, (x.get("id") or "")[:8], (x.get("title") or "")[:34],
                    x.get("last_active"), x.get("minutes_ago")))
    if res.get("untouched"):
        for name, why in res["untouched"]:
            L.append("- ⚠ 无人推进：%s——%s" % (name, why))
    L.append("")
    for p in res.get("projects") or []:
        L.append("## 项目：%s" % p["project"])
        c = p["chain"]
        L.append("- 链路（v3）：分镜 %d / 封存 %d / 台词审核 %d / 分组 %d / 场景coverage %s / 清理终稿 %d / 视频节点 %d / 成片 %d"
                 % (c["分镜稿"], c["封存"], c["台词审核"], c["分组"],
                    "有" if c["scene_coverage"] else "无", c["p3g清理终稿"], c["视频节点"], c["成片mp4"]))
        if p.get("watch") is False:
            L.append("- ⏸ **监工已暂停**（用户关闭）：不巡检、不自动处理")
        if p.get("user_stop"):
            L.append("- ⛔ **用户已手动停止**：%s（监工不接手、不重跑；要恢复请解除标记）"
                     % (p["user_stop"].get("note") or p["user_stop"].get("source")))
        if p.get("next_step"):
            L.append("- 下一步该做：**%s**" % p["next_step"])
        else:
            L.append("- 链路完整（或尚未开始分镜段）")
        L.append("- 作业：%s；最后改动 %s（%s 分钟前）"
                 % (", ".join("%s %s" % (k, v) for k, v in (p.get("jobs") or {}).items()) or "无",
                    p.get("last_change"), round(p.get("minutes_since_change") or 0)))
        if p.get("anomalies"):
            L.append("- 必须处理：")
            for item in p["anomalies"]:
                tag = item[3] if len(item) > 3 else "action"
                extra = ""
                if len(item) > 4 and isinstance(item[4], dict) and item[4].get("auto_due"):
                    extra = "（排队中：wb 正在推进，等它停）" if item[4].get("blocked_by") == "wb-running" else "（上轮未处理，本轮自动处理）"
                L.append("  - ✗ [%s][%s] %s%s" % (tag, item[0], item[1], extra))
        if p.get("warnings"):
            L.append("- 提醒：")
            for item in p["warnings"]:
                tag = item[3] if len(item) > 3 else "action"
                extra = ""
                if len(item) > 4 and isinstance(item[4], dict) and item[4].get("auto_due"):
                    extra = "（排队中：wb 正在推进，等它停）" if item[4].get("blocked_by") == "wb-running" else "（上轮未处理，本轮自动处理）"
                L.append("  - ⚠ [%s][%s] %s%s" % (tag, item[0], item[1], extra))
        if p.get("info"):
            for d in p["info"]:
                L.append("  - · %s" % d)
        L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--skill", default=None)
    ap.add_argument("--align", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--mark-issue", default="", help="把某条问题标成 handled（写 issue-state.json）")
    ap.add_argument("--issue-project", default="", help="配合 --mark-issue 指定项目路径")
    ap.add_argument("--status", default="handled")
    ap.add_argument("--resync", action="store_true", help="扫描技能目录，重建对齐快照与自动流程对齐文档")
    a = ap.parse_args()
    if a.resync:
        # 2026-12-01：监工台「同步监工标准」不带 --skill 时，v2 与 v3 两档一起重扫，
        # 否则 v3 技能更新后桌面按钮永远只重建 v2 快照。带 --project 时按项目流程版本选。
        if a.skill:
            targets = [a.skill]
        elif a.project and os.path.isdir(a.project):
            targets = [skill_for_project(a.project)]
        else:
            targets = [default_skill()]
            if os.path.isdir(V3_SKILL) and os.path.normcase(V3_SKILL) not in [os.path.normcase(t) for t in targets]:
                targets.append(V3_SKILL)
        outs = [resync_snapshot(t) for t in targets]
        if len(outs) == 1:
            out = outs[0]
        else:
            out = {
                "ok": all(o.get("ok") for o in outs),
                "version": " + ".join(o.get("version") or "?" for o in outs),
                "aligned_at": outs[0].get("aligned_at"),
                "checked": sum(o.get("checked") or 0 for o in outs),
                "source": [o.get("source") for o in outs],
                "doc": [o.get("doc") for o in outs],
                "profiles": outs,
            }
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    if a.mark_issue:
        key = mark_issue(a.issue_project, a.mark_issue, a.status)
        print(json.dumps({"ok": bool(key), "key": key}, ensure_ascii=False))
        return 0 if key else 1
    skill = a.skill or default_skill()
    # 2026-12-01：判定/对齐用的技能跟着项目流程版本走，v3 项目不得再拿 v2 快照报“对齐 v2.7”
    if a.project and os.path.isdir(a.project):
        skill = skill_for_project(a.project, skill)

    al = align(skill)
    if a.align:
        if a.skill or (a.project and os.path.isdir(a.project)):
            als = [al]
        else:
            _targets = [skill]
            if os.path.isdir(V3_SKILL) and os.path.normcase(V3_SKILL) != os.path.normcase(skill):
                _targets.append(V3_SKILL)
            als = [align(t) for t in _targets]
        if len(als) == 1:
            al = als[0]
        else:
            al = dict(als[0])
            al["profiles"] = als
            al["drift"] = sorted({x for an in als for x in (an.get("drift") or [])})
            al["missing"] = sorted({x for an in als for x in (an.get("missing") or [])})
            al["new_files"] = sorted({x for an in als for x in (an.get("new_files") or [])})
        if a.json:
            print(json.dumps(al, ensure_ascii=False, indent=1))
        else:
            print("对齐基准：%s" % al["base"])
            print("快照：%s（%s），核对 %d 个文件" % (al["snapshot_version"], al["snapshot_aligned_at"], al["checked"]))
            print("漂移 %d / 缺失 %d / 新增 %d" % (len(al["drift"]), len(al["missing"]), len(al["new_files"])))
            for x in al["drift"]:
                print("  变了：" + x)
            for x in al["missing"]:
                print("  缺失：" + x)
            for x in al["new_files"]:
                print("  新增：" + x)
            if not (al["drift"] or al["missing"] or al["new_files"]):
                print("  ✅ 一致")
        return 0

    # 每轮先核验正在运行的 manju-v3 版本：漂移就自动 resync 再判（2026-11-28 用户令）
    auto = {"auto_resynced": False, "drift_before": list(al.get("drift") or [])}
    if al.get("drift") or al.get("missing") or al.get("new_files"):
        try:
            rs = resync_snapshot(skill)
            al2 = align(skill)
            auto = {"auto_resynced": True, "resync": rs,
                    "drift_before": auto["drift_before"], "drift_after": al2.get("drift")}
            al = al2
        except Exception as e:
            auto = {"auto_resynced": False, "error": str(e), "drift_before": auto["drift_before"]}

    sessions = wb_sessions()
    projs = pick_projects(a.project)
    reports = [project_report(p, skill, sessions.get("sessions")) for p in projs]
    active, untouched = sess_judgement(sessions, reports)
    res = {"align": al, "auto_resync": auto, "sessions": sessions, "projects": reports,
           "active_sessions": [x["id"] for x in active], "untouched": untouched}
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    else:
        print(render(res, al))
    bad = any(p["anomalies"] for p in reports) or untouched
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
