#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ref_audit.py — 链式参考审计（只读，独立于 jianshi.py 主判定）。

检测 wb 的「链式参考」：某条作业的 refs 指向同一资产状态（sid）的上一版图/旧尝试，
而不是该状态的基准图（p2 设定图 / p3a 精修基准 / 场景基准）。v7 参考 v6、v8 参考 v7
这类「把上一版缺陷当基准」的写法会在这里报出。

用法：
  python ref_audit.py --project "D:\\漫剧项目\\<剧名>"
  python ref_audit.py --project "D:\\漫剧项目\\<剧名>" --json
  python ref_audit.py --project "<P>" --verbose   # 同时打印判定为合规的同资产参考边

输出（--json）：
  {"project": "...", "checked": <可判定参考边数>,
   "findings": [{"job","g","sid","ref","ref_sid","ref_file","reason"}],
   "scanned": {"files","jobs","refs","unresolved_refs"}}

判定口径（最小可落地版）：
  - 参考边能映射到 _jobs 里某条作业的节点/输出文件时，按阶段判：
      p3a 精修    只许挂「同 sid 的 p2 设定图」；
      p3b/p3c 多状态 只许挂「同资产基准状态 <base>-1 的 p2/p3a 版本」；
      p3g 清理    只许挂它声明的 source 节点（同 sid 上游源图）；
      p2 设定图   只许挂源平面图/素材，不许挂作业节点。
  - 同 sid 指向非首版 / 同资产指向非基准状态 / 版本倒挂 → 记「链式参考」。
  - 参考文件名带 -vN/_vN（N>=2）→ 记「旧版参考」。
  - refs 指向 _jobs 之外的画布手操作节点（如临时 v5/v6 节点）无法判定，计入
    scanned.unresolved_refs；按 SKILL「参考来源审计」第 4 条，这属于不可审环节，
    需要 wb 把该环节写进作业台账才能审。

只读：不写项目文件、不改 jianshi.py、不下发 wb。退出码恒 0（--project 不存在时 2）。
"""
import argparse
import glob
import io
import json
import os
import re

try:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    import sys

SCHEMA = "manju-mcp-jobs/v1"
PHASE_RANK = {"p2": 1, "p2b": 1, "p2x": 1, "p3a": 2, "p3x": 2, "p3b": 3, "p3c": 3, "p3g": 4}
SID_RE = re.compile(r"^([A-Za-z]{1,3}\d{1,4})-(\d{1,3})$")
SID_SEARCH_RE = re.compile(r"([A-Za-z]{1,3}\d{1,4})-(\d{1,3})")
VER_RE = re.compile(r"(?i)(?:^|[^0-9a-z])(?:v|ver)(\d{1,3})(?=[^0-9]|$)")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                     r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
IMG_EXT_RE = re.compile(r"(?i)\.(png|jpe?g|webp|bmp)$")


# ---------------------------------------------------------------- 小工具
def _s(v):
    return "" if v is None else str(v)


def _norm_path(p):
    return _s(p).replace("\\", "/").strip()


def _base_name(p):
    p = _norm_path(p)
    return p.rsplit("/", 1)[-1]


def _parse_sid(sid):
    """C001-3 -> ('C001', 3)；解析不了返回 (None, None)。"""
    m = SID_RE.match(_s(sid).strip())
    if not m:
        return None, None
    return m.group(1), int(m.group(2))


def _sid_in_text(text):
    m = SID_SEARCH_RE.search(_s(text))
    return m.group(0) if m else None


def _version_of(text):
    """文件名里的版本号：_v6 / -v6 / ·v6 → 6；没有返回 None。"""
    if not text:
        return None
    m = VER_RE.search(_s(text))
    return int(m.group(1)) if m else None


def _phase_of(file_name):
    """p2.json/p3a.json/p3b.json/p3g.json/trial_p3a.json -> 阶段名；其它 -> 'video'。"""
    stem = _s(file_name).lower()
    m = re.match(r"^(?:trial[_-])?(p\d{1,2}[a-z]?)(?:[._-]|$)", stem)
    return m.group(1) if m else "video"


def _read_json(path, default):
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _norm_refs(raw):
    refs = raw.get("refs")
    if not refs:
        for key in ("left", "refs_left", "ref_images", "reference_images", "refs_list"):
            if raw.get(key):
                refs = raw.get(key)
                break
    if isinstance(refs, dict):
        refs = [refs]
    return refs if isinstance(refs, list) else []


# ---------------------------------------------------------------- 读作业
def load_jobs(project):
    """读 <P>/_jobs/*.json 里 schema=manju-mcp-jobs/v1 的作业。返回 (jobs, files)。"""
    jobs_dir = os.path.join(project, "_jobs")
    jobs, files = [], []
    if not os.path.isdir(jobs_dir):
        return jobs, files
    for path in sorted(glob.glob(os.path.join(jobs_dir, "*.json"))):
        stem = os.path.basename(path)
        if re.search(r"\.bak", stem, re.I):
            continue
        data = _read_json(path, None)
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            continue
        items = data.get("jobs")
        if not isinstance(items, list) or not items:
            continue
        phase = _phase_of(stem)
        for idx, raw in enumerate(items):
            if not isinstance(raw, dict):
                continue
            nid = raw.get("node_id") or raw.get("node") or raw.get("task_id")
            if isinstance(nid, dict):
                nid = nid.get("node_id") or nid.get("id")
            out = raw.get("out") or raw.get("out_file") or raw.get("file")
            sid = raw.get("sid") or raw.get("rid")
            if not sid and (raw.get("type") or raw.get("asset")):
                # 作业台账没写 sid 时，从 job_id/name/out 里反推（视频作业没有 type，不反推）
                sid = _sid_in_text(" ".join(_s(raw.get(k)) for k in
                                            ("job_id", "name", "rid", "out", "out_file")))
            if not sid:
                sid = _sid_in_text(raw.get("job_id"))
            base, state_no = _parse_sid(sid)
            rec = {
                "file": stem,
                "phase": phase,
                "idx": idx,
                "job_id": _s(raw.get("job_id") or raw.get("rid") or raw.get("name")
                             or ("%s#%d" % (stem, idx))),
                "name": _s(raw.get("name")),
                "sid": _s(sid) or None,
                "base": base,
                "state_no": state_no,
                "node_id": _s(nid) or None,
                "out": _norm_path(out) or None,
                "g": raw.get("g"),
                "status": raw.get("state") or raw.get("status"),
                "source_node_id": _s(raw.get("source_node_id")) or None,
                "source_job_id": _s(raw.get("source_job_id")) or None,
                "refs": _norm_refs(raw),
            }
            jobs.append(rec)
        files.append((stem, phase, len(items)))
    return jobs, files


# ---------------------------------------------------------------- 引用解析
def _maps(jobs):
    node2job, out2job = {}, {}
    by_sid, by_phase_sid = {}, {}
    for rec in jobs:
        if rec["node_id"]:
            node2job.setdefault(rec["node_id"].lower(), rec)
        if rec["out"]:
            out2job.setdefault(_norm_path(rec["out"]).lower(), rec)
            out2job.setdefault(_base_name(rec["out"]).lower(), rec)
        if rec["sid"]:
            by_sid.setdefault(rec["sid"], []).append(rec)
            by_phase_sid.setdefault((rec["phase"], rec["sid"]), []).append(rec)
    sid_first = {}
    for sid, recs in by_sid.items():
        cands = [r for r in recs if r["phase"] != "p3g"] or recs
        sid_first[sid] = min(cands, key=lambda r: (PHASE_RANK.get(r["phase"], 8),
                                                   r["file"], r["idx"]))
    return {"node2job": node2job, "out2job": out2job,
            "by_sid": by_sid, "by_phase_sid": by_phase_sid, "sid_first": sid_first}


def resolve_ref(ref, maps):
    """把一条 ref（dict / uuid / 文件路径 / 'p3a:C001-1' 名称）解析成作业记录。

    返回 dict：raw, node_id, label, file_hint, sid_hint, phase_hint, target。
    """
    node_id = label = file_hint = sid_hint = phase_hint = None
    if isinstance(ref, dict):
        node_id = ref.get("node_id") or ref.get("node") or ref.get("id") or ref.get("uuid")
        label = ref.get("name") or ref.get("label") or ref.get("title")
        file_hint = ref.get("file") or ref.get("path") or ref.get("out") or ref.get("image")
        sid_hint = ref.get("sid")
    else:
        s = _s(ref).strip()
        if not s:
            return None
        if UUID_RE.match(s):
            node_id = s
        elif IMG_EXT_RE.search(s) or ("/" in s) or ("\\" in s):
            file_hint = s
        else:
            label = s

    target = None
    if node_id:
        target = maps["node2job"].get(_s(node_id).lower())
    if target is None and file_hint:
        target = maps["out2job"].get(_norm_path(file_hint).lower())
        if target is None:
            target = maps["out2job"].get(_base_name(file_hint).lower())
    if target is None and label:
        m = re.match(r"^\s*([A-Za-z0-9]+)\s*[:：]\s*(.+)$", _s(label))
        if m:
            prefix, rest = m.group(1), m.group(2)
            if prefix.lower() in PHASE_RANK:
                phase_hint = prefix.lower()
            rest = rest.split("@", 1)[0]
            sid_hint = sid_hint or _sid_in_text(rest)
            if phase_hint and sid_hint:
                target = (maps["by_phase_sid"].get((phase_hint, sid_hint)) or [None])[0]
    if sid_hint is None:
        sid_hint = _sid_in_text(file_hint) or _sid_in_text(label)
    if sid_hint is None and target is not None:
        sid_hint = target["sid"]

    return {
        "raw": ref,
        "node_id": _s(node_id) or None,
        "label": _s(label) or None,
        "file_hint": _norm_path(file_hint) or None,
        "sid_hint": sid_hint,
        "phase_hint": phase_hint,
        "target": target,
    }


def _ref_repr(resolved):
    if resolved is None:
        return ""
    for key in ("node_id", "file_hint", "label"):
        if resolved.get(key):
            return _s(resolved[key])
    if isinstance(resolved.get("raw"), (str, int, float)):
        return _s(resolved["raw"])
    return json.dumps(resolved.get("raw"), ensure_ascii=False)


# ---------------------------------------------------------------- 判定
def judge(job, target):
    """返回 (verdict, rule)：verdict ∈ {'chain','allowed',None}。"""
    if target is None or target is job:
        return None, None
    js, ts = job["sid"], target["sid"]
    if not js or not ts:
        return None, None
    jb, _jn = _parse_sid(js)
    tb, _tn = _parse_sid(ts)
    if not jb or not tb or jb != tb:
        return None, None  # 跨资产参考不在「链式参考」判定范围

    jp, tp = job["phase"], target["phase"]
    jr, tr = PHASE_RANK.get(jp, 9), PHASE_RANK.get(tp, 9)
    base_tag = "%s-1" % jb

    if jp == "p3g":
        src_node = _s(job["source_node_id"]).lower()
        if src_node and src_node == _s(target["node_id"]).lower():
            return "allowed", "p3g 清理挂的是作业声明的 source 节点"
        if job["source_job_id"] and job["source_job_id"] == target["job_id"]:
            return "allowed", "p3g 清理挂的是作业声明的 source 作业"
        if ts == js and tr < jr:
            return "allowed", "p3g 清理挂同 sid 上游源图"
        if ts != js:
            return "chain", ("链式参考：清理作业引用了同资产另一状态 %s（%s），不是声明的源节点 %s"
                             % (ts, tp, job["source_node_id"] or "未记录"))
        return "chain", "链式参考：清理作业引用了同 sid 的非声明版本 %s（%s）" % (target["job_id"], tp)

    if jp in ("p2", "p2b"):
        # 2026-12-07：场景 p2b 补充机位/斜俯 的法定参考就是本状态基准图或 p3g 清理母版
        # （2026-12-06 起后续状态/补视角直接 Seedream 出 21:9 终稿）。角色 p2b 不存在。
        if jb.startswith("S") and ts == js and tp in ("p2", "p3b", "p3g"):
            return "allowed", "场景补充机位挂本状态基准图/清理母版（v3 法定参考）"
        return "chain", ("链式参考：设定图作业引用了作业节点 %s（%s），应挂源平面图/素材"
                         % (target["job_id"], tp))

    if jp == "p2x":
        # 2026-12-06：完全换装新画报以首状态大头三视图（p3a 面部）为唯一面部参考
        if ts == base_tag and tp in ("p3a", "p3x") and tr < 9:
            return "allowed", "完全换装新画报挂首状态大头三视图（46/45 号路由）"
        return "chain", "链式参考：p2x 新画报引用了 %s（%s），法定参考是首状态大头三视图" % (ts, tp)

    if jp in ("p3a", "p3x"):
        if jp == "p3x" and ts == js and tp == "p2x":
            return "allowed", "p3x 全身三视图挂本状态新画报（法定）"
        if jp == "p3x" and ts == base_tag and tp in ("p2x", "p3a"):
            return "allowed", "p3x 面部两参考＝新画报＋首状态大头三视图（法定）"
        if tp in ("p2", "p2b") and ts == js:
            return "allowed", "p3a/p3x 精修挂同 sid 设定图/新画报"
        if ts == js:
            return "chain", ("链式参考：精修作业引用了同 sid 的上一版/后阶段 %s（%s），首版应为该 sid 的设定图"
                             % (target["job_id"], tp))
        return "chain", ("链式参考：精修作业引用了同资产另一状态 %s（%s），应挂本状态 %s 的设定图"
                         % (ts, tp, js))

    if jp in ("p3b", "p3c"):
        if ts == base_tag and tp in ("p2", "p2b", "p3a") and tr < jr:
            return "allowed", "多状态挂 %s 的基准状态 %s（%s）" % (jb, base_tag, tp)
        # 2026-12-06：完全换装状态的基准可以是更早的完全换装状态，不一定是 -1
        if jb.startswith("C") and tp in ("p2x", "p3x", "p3a") and tr < jr and ts != js:
            return "allowed", "多状态挂该装造的基准状态 %s（完全换装基准，%s）" % (ts, tp)
        # 2026-12-06：场景后续状态以 p3g 清理母版为参考图1（同 sid、后阶段）
        if jb.startswith("S") and ts == js and tp == "p3g":
            return "allowed", "场景后续状态挂本空间清理母版（v3 法定参考）"
        if ts == js:
            return "chain", ("链式参考：多状态作业引用了同 sid 的上一版 %s（%s），不是本状态首版"
                             % (target["job_id"], tp))
        return "chain", ("链式参考：多状态作业引用了同资产另一状态 %s（%s），基准应为 %s"
                         % (ts, tp, base_tag))

    return None, None


def _augment_reason(reason, job, target, resolved, maps):
    extra = []
    file_for_ver = None
    if resolved is not None:
        file_for_ver = resolved.get("file_hint")
    if not file_for_ver and target is not None:
        file_for_ver = target.get("out")
    ver = _version_of(file_for_ver)
    if ver and ver >= 2:
        extra.append("参考文件名带 v%d 版本号" % ver)
    outs = []
    for rec in maps["by_phase_sid"].get((job["phase"], job["sid"]), []):
        if rec.get("out") and rec["out"] not in outs:
            outs.append(rec["out"])
    if len(outs) >= 2:
        extra.append("同阶段同 sid 已有 %d 份版本图（%s）"
                     % (len(outs), "、".join(_base_name(o) for o in outs[:4])))
    if extra:
        reason = reason + "；" + "；".join(extra)
    return reason


def _finding(job, resolved, reason):
    target = resolved.get("target") if resolved else None
    return {
        "job": job["job_id"],
        "g": job["g"],
        "sid": job["sid"],
        "ref": _ref_repr(resolved),
        "ref_sid": (target["sid"] if target else resolved.get("sid_hint")),
        "ref_file": (target.get("out") if target else None) or resolved.get("file_hint"),
        "reason": reason,
    }


# ---------------------------------------------------------------- 主分析
def audit(project):
    """只读审计一个项目，返回 {project, checked, findings, scanned}。"""
    project = _s(project).rstrip("\\/")
    jobs, files = load_jobs(project)
    maps = _maps(jobs)
    findings, allowed, unresolved = [], [], 0
    checked = 0
    skipped = 0
    seen = set()
    job_phase = {j["job_id"]: j["phase"] for j in jobs}

    for job in jobs:
        for ref in job["refs"]:
            resolved = resolve_ref(ref, maps)
            if resolved is None:
                continue
            target = resolved["target"]
            if target is not None:
                verdict, rule = judge(job, target)
                if verdict is None:
                    skipped += 1
                    continue
                checked += 1
                if verdict == "allowed":
                    allowed.append({"job": job["job_id"], "ref": _ref_repr(resolved),
                                    "rule": rule})
                    # 允许的参考边里若文件名带 -vN/_vN（N>=2）也算旧版参考
                    ver = _version_of(resolved.get("file_hint") or target.get("out"))
                    if not (ver and ver >= 2):
                        continue
                    reason = ("旧版参考：参考文件 %s 带 v%d 版本号，不是基准图"
                              % (_base_name(resolved.get("file_hint") or target.get("out")),
                                 ver))
                else:
                    reason = _augment_reason(rule, job, target, resolved, maps)
            else:
                # 画布手操作节点：查文件名/引用名里的版本号，能判「旧版参考」就报，否则记不可判
                fh = resolved.get("file_hint")
                label = resolved.get("label")
                sid_hint = resolved.get("sid_hint")
                fsid_base = None
                if sid_hint:
                    fsid_base, _ = _parse_sid(sid_hint)
                same_asset = bool(fsid_base and job["base"] and fsid_base == job["base"])
                ver_text = fh or label
                ver = _version_of(ver_text) if same_asset else None
                if same_asset and ver and ver >= 2:
                    reason = ("旧版参考：参考%s %s 带 v%d 版本号，不是基准图"
                              % ("文件" if fh else "引用名",
                                 _base_name(ver_text) if fh else ver_text, ver))
                else:
                    unresolved += 1
                    continue

            key = (job["job_id"], _ref_repr(resolved))
            if key in seen:
                continue
            seen.add(key)
            findings.append(_finding(job, resolved, reason))

    findings.sort(key=lambda f: (PHASE_RANK.get(job_phase.get(f["job"]), 9),
                                 _s(f["sid"]), _s(f["job"])))
    return {
        "project": project,
        "checked": checked,
        "findings": findings,
        "scanned": {
            "files": len(files),
            "jobs": len(jobs),
            "refs": sum(len(j["refs"]) for j in jobs),
            "unresolved_refs": unresolved,
            "skipped_refs": skipped,
        },
        "allowed": allowed,
        "files": files,
    }


# ---------------------------------------------------------------- 输出
def render(result, verbose=False):
    scanned = result["scanned"]
    lines = ["链式参考审计（只读）", "项目：" + result["project"]]
    if scanned["files"] == 0:
        lines.append("未找到 _jobs/ 或没有 manju-mcp-jobs/v1 作业文件；findings=0（不报错）")
        return "\n".join(lines)
    lines.append("作业文件：%d 个（%s）" % (
        scanned["files"], "、".join(f[0] for f in result.get("files") or [])))
    lines.append("作业：%d 条；参考边：%d 条；可判定：%d 条；不适用：%d 条；未入台账/外部参考：%d 条" % (
        scanned["jobs"], scanned["refs"], result["checked"],
        scanned.get("skipped_refs", 0), scanned["unresolved_refs"]))
    lines.append("findings：%d 条" % len(result["findings"]))
    if not result["findings"]:
        lines.append("  未发现链式参考。")
    for i, f in enumerate(result["findings"], 1):
        lines.append("[%d] job=%s  g=%s  sid=%s" % (
            i, f["job"], "-" if f["g"] is None else f["g"], f["sid"]))
        lines.append("    ref=%s（ref_sid=%s，ref_file=%s）" % (
            f["ref"], f["ref_sid"] or "-", f["ref_file"] or "-"))
        lines.append("    原因：" + f["reason"])
    if verbose:
        lines.append("合规的同资产参考边：%d 条" % len(result.get("allowed") or []))
        for a in result.get("allowed") or []:
            lines.append("  ✓ %s -> %s（%s）" % (a["job"], a["ref"], a["rule"]))
    if scanned["unresolved_refs"]:
        lines.append("提示：%d 条参考指向作业台账外的节点（源平面图/音色节点/画布手操作），"
                     "按 SKILL「参考来源审计」第 4 条属不可审环节；"
                     "要审需 wb 把该环节写进 _jobs 作业台账。" % scanned["unresolved_refs"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="链式参考审计（只读）：检查作业 refs 是否指向同 sid 的上一版图，而不是基准图。")
    parser.add_argument("--project", required=True,
                        help="漫剧项目目录（含 _jobs/）；也可直接给 _jobs 目录")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--verbose", action="store_true",
                        help="同时列出判定为合规的同资产参考边（人读模式）")
    args = parser.parse_args(argv)

    project = _s(args.project).rstrip("\\/")
    if not project:
        parser.error("--project 不能为空")
    if os.path.basename(project).lower() == "_jobs":
        project = os.path.dirname(project)
    if not os.path.isdir(project):
        import sys as _sys
        _sys.stderr.write("项目目录不存在：%s\n" % project)
        return 2

    result = audit(project)
    if args.json:
        payload = {k: result[k] for k in ("project", "checked", "findings", "scanned")}
        print(json.dumps(payload, ensure_ascii=False, indent=1, default=str))
    else:
        print(render(result, verbose=args.verbose))
    return 0


if __name__ == "__main__":
    sys.exit(main())
