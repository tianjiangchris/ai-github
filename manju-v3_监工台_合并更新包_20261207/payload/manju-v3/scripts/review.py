#!/usr/bin/env python3
"""核对子任务结论门禁。

核对子任务对每个提示词写一份 02_提示词/_核对/<sid>.json：
  {"sid": "C001-1", "verdict": "pass" | "fail",
   "prompt_sha": "<被核对时提示词文件的 sha1，用 review.py sha 取>",
   "issues": [{"item": "服装", "prompt": "红色连衣裙", "script": "EP1-1 原文：……", "fix": "…"}],
   "inferences": [{"claim": "<推断结论>", "confirmed": true,
                   "reason": "<核对者回原文复核后的理由：依据原句是否真的支撑结论、有没有反证>"}]}

本脚本检查：
  · 每个待出图状态都有核对结论、verdict=pass、核对时的提示词就是当前文件
    （提示词改过之后旧的 pass 自动失效，必须重新核对）
  · 提示词「原文出处」里每一条 [推断] 都在 inferences 里有一条 confirmed=true 且写了理由；
    条数对不上、有 confirmed=false、理由少于 15 字 → 不通过

用法：
  python review.py sha   --project <剧目录> --sid C001-1         # 打印当前提示词文件 sha1
  python review.py check --project <剧目录> --states first|rest|all|trial|...
  python review.py infer --project <剧目录> [--states all]       # 列出全部推断及核对结论（写阶段报告用）
  python review.py img-note   --project <剧目录> --sid C001-1 --phase p2 --issue "斗笠被上缘裁切" [--level 重|轻]
  python review.py img-report --project <剧目录>                 # 全部资产出完后交给用户的出图问题清单
  python review.py scene-visual --project <剧目录> --job <job_id> --verdict pass|fail --note "逐张像素审查结论"
  python review.py blocking-visual --project <剧目录> --job p4s:EP02:2-A --verdict pass|fail --note "…"
      李元袖站位图（p4s）逐张像素审查；只有 pass 的 ⑤ 才挂，fail 只登记不重出

出图审查只记录、不重出：img-note 写进 _审查/出图问题.json，重出与否由用户决定
（用户点名后才用 build_jobs.py --redo）。
"""
import argparse, glob, hashlib, io, json, os, re, sys
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_prompts import INFER_TAG, is_infer, iter_states, load_assets, norm, sections, source_lines  # noqa: E402
from state_reuse import is_reused  # noqa: E402

STATE_CHOICES = ["first", "rest", "all", "trial", "first-notrial", "rest-notrial"]


COPY_SEC = re.compile(r"\n*## 设定画报文案\n```[^\n]*\n.*?```\n?", re.S)


def sha(P, sid):
    """提示词文件 sha1；「设定画报文案」节不计入（只影响画报排版文字，不影响设定内容，改它不用重新核对）。"""
    f = os.path.join(P, "02_提示词", sid + ".md")
    if not os.path.isfile(f):
        return ""
    raw = io.open(f, "rb").read()
    text = raw.decode("utf-8")
    if not COPY_SEC.search(text):
        # 没有文案节的文件按原始字节算，跟加文案节之前的核对记录保持一致（含 CRLF 的旧文件也不会误判 DIFF）
        return hashlib.sha1(raw).hexdigest()
    return hashlib.sha1(COPY_SEC.sub("\n", text.replace("\r\n", "\n"), count=1).encode("utf-8")).hexdigest()


def infer_lines(P, sid):
    f = os.path.join(P, "02_提示词", sid + ".md")
    if not os.path.isfile(f):
        return []
    # 2026-12-05 修：出处行是「[推断] 结论 ｜依据：… ｜推理：…」一整行，核对 JSON 的 claim 存的是
    # 「结论」本身。原先整行返回，norm 后永远匹配不上 claim，全项目核对门禁恒红。
    return [INFER_TAG.sub("", q).split("｜")[0].strip() for q in source_lines(sections(io.open(f, encoding="utf-8").read()))
            if is_infer(q)]


def load_review(P, sid):
    f = os.path.join(P, "02_提示词", "_核对", sid + ".json")
    return json.load(io.open(f, encoding="utf-8")) if os.path.isfile(f) else None


def run(P, states):
    assets = load_assets(P)
    script = norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    errs, ok = [], 0
    for asset, st in iter_states(P, assets, states):
        if is_reused(st):
            continue
        sid = st["sid"]
        tag = f"{sid}（{asset['name']}·{st.get('label', '')}）"
        r = load_review(P, sid)
        if r is None:
            errs.append(f"{tag} 未核对")
            continue
        if r.get("prompt_sha") != sha(P, sid):
            errs.append(f"{tag} 提示词在核对后被改过，需重新核对")
            continue
        if r.get("verdict") != "pass":
            iss = "；".join(f"{i.get('item')}：提示词「{i.get('prompt')}」≠ 剧本「{i.get('script')}」"
                           for i in r.get("issues", [])[:3])
            errs.append(f"{tag} 核对不通过：{iss}")
            continue
        need = infer_lines(P, sid)
        got = r.get("inferences") or []
        by_claim = {norm(g.get("claim") or ""): g for g in got if norm(g.get("claim") or "")}
        missing_inf = [q for q in need if norm(q) not in by_claim]
        if missing_inf:
            errs.append(f"{tag} 有 {len(missing_inf)} 条推断没有按 claim 逐条确认：{'、'.join(q[:20] for q in missing_inf[:3])}")
            continue
        if asset["type"] == "char":
            # 2026-11-27 加：角色必须做服饰对账，每件衣服都要有剧本原句。
            # 没有这一节、或引用句在剧本里查不到，都算没核对（防止改写时把衣服换掉）
            cos = r.get("costume") or []
            if not cos:
                errs.append(f"{tag} 核对缺「costume」服饰对账：角色必须逐件列出服装并附剧本原句")
                continue
            bad_cos = []
            for c in cos:
                q = norm(c.get("script_quote") or "")
                if c.get("ok") is not True:
                    bad_cos.append(f"{c.get('item', '')[:12]}（核对标了不符）")
                elif len(q) < 4 or q not in script:
                    bad_cos.append(f"{c.get('item', '')[:12]}（依据句剧本查不到）")
            if bad_cos:
                errs.append(f"{tag} 服饰对账没过：{'、'.join(bad_cos)}")
                continue
        badinf = []
        for q in need:
            g = by_claim[norm(q)]
            if g.get("confirmed") is not True or len(norm(g.get("reason", ""))) < 15:
                badinf.append(q[:20])
        if badinf:
            errs.append(f"{tag} 推断未被确认为真或缺复核理由：{'、'.join(badinf)}")
            continue
        ok += 1
    print(f"内容核对（{states}）：通过 {ok}，未通过 {len(errs)}")
    for e in errs:
        print("  ✗ " + e)
    return 1 if errs else 0


def cmd_infer(P, states):
    assets = load_assets(P)
    n = 0
    print("| 状态 | 资产 | 推断（结论｜依据｜推理） | 核对确认 |\n|---|---|---|---|")
    for asset, st in iter_states(P, assets, states):
        lines = infer_lines(P, st["sid"])
        if not lines:
            continue
        r = load_review(P, st["sid"]) or {}
        conf = r.get("inferences") or []
        for i, q in enumerate(lines):
            c = conf[i] if i < len(conf) else {}
            mark = "✓ " + c.get("reason", "")[:40] if c.get("confirmed") is True else "✗ 未确认"
            print(f"| {st['sid']} | {asset['name']}·{st.get('label', '')} | {q.replace('|', '¦')} | {mark} |")
            n += 1
    print(f"\n共 {n} 条推断")
    return 0


def img_file(P):
    d = os.path.join(P, "_审查")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "出图问题.json")


def img_note(P, sid, phase, issue, level):
    f = img_file(P)
    data = json.load(io.open(f, encoding="utf-8")) if os.path.isfile(f) else []
    data.append({"sid": sid, "phase": phase, "level": level, "issue": issue})
    json.dump(data, io.open(f, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"已记录 {sid}·{phase}：{issue}（不重出，汇总后交用户决定）")
    return 0


def img_report(P):
    f = img_file(P)
    data = json.load(io.open(f, encoding="utf-8")) if os.path.isfile(f) else []
    terminal = []
    for path in sorted(glob.glob(os.path.join(P, "_jobs", "*.json"))):
        try:
            d = json.load(io.open(path, encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        for j in d.get("jobs", []):
            if j.get("state") in ("failed", "skipped"):
                terminal.append({"sid": j.get("sid") or j.get("job_id", ""),
                                 "phase": os.path.basename(path).removesuffix(".json"),
                                 "level": "重",
                                 "issue": f"{j.get('state')}：{j.get('error') or '未写错误'}"})
    print("| 状态 | 阶段 | 程度 | 问题 |\n|---|---|---|---|")
    for r in data + terminal:
        print(f"| {r['sid']} | {r['phase']} | {r['level']} | {r['issue']} |")
    print(f"\n共 {len(data) + len(terminal)} 条（人工记录 {len(data)}，作业终态 {len(terminal)}）。"
          "是否重出由用户决定；用户点名后：build_jobs.py --phase <阶段> --redo <状态号,…>")
    return 0


def scene_visual(P, job_id, verdict, note):
    """场景终稿像素审查登记（2026-12-03 起覆盖三类作业）：
    p3g 首状态清理终稿、p3b 后续状态终稿、p2b 补充机位终稿。后两类由 Seedream 5.5
    以首状态为参考直接出 2K，不再经 p3g，但同样要逐张看、逐条登记 pass/fail。"""
    if verdict not in ("pass", "fail") or not note.strip():
        sys.exit("scene-visual 需要 pass/fail 和非空 --note")
    f = None
    data = None
    job = None
    for candidate in ("p3g.json", "trial_p3g.json", "p3b.json", "trial_p3b.json",
                      "p2b.json", "trial_p2b.json"):
        path = os.path.join(P, "_jobs", candidate)
        if not os.path.isfile(path):
            continue
        loaded = json.load(io.open(path, encoding="utf-8"))
        found = next((j for j in loaded.get("jobs", []) if j.get("job_id") == job_id), None)
        if found:
            f, data, job = path, loaded, found
            break
    if not job or job.get("type") != "scene" or job.get("model") != "doubao-seedream-5-5":
        sys.exit(f"不是场景 Seedream 终稿作业（p3g/p3b/p2b）：{job_id}")
    if job.get("state") != "done" or not job.get("url"):
        sys.exit("仅允许对已完成且有结果 URL 的场景终稿作业登记像素审查")
    job["visual_verdict"] = verdict
    job["visual_note"] = note.strip()
    json.dump(data, io.open(f, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{job_id} 像素审查登记为 {verdict}；done 本身不代表验收通过")
    return 0


def blocking_visual(P, job_id, verdict, note):
    """站位图像素审查登记。看点：机位是不是站位文字写的那个；人物数、前后景、朝向、距离对不对；
    场景是否和参考图同一间房；有没有文字/箭头/网格；眼白、脸色。fail 只登记，不重出。"""
    if verdict not in ("pass", "fail") or not note.strip():
        sys.exit("blocking-visual 需要 pass/fail 和非空 --note")
    path = os.path.join(P, "_jobs", "p4s.json")
    if not os.path.isfile(path):
        sys.exit("没有 _jobs/p4s.json：先 build_jobs.py --phase p4s")
    data = json.load(io.open(path, encoding="utf-8"))
    job = next((j for j in data.get("jobs", []) if j.get("job_id") == job_id), None)
    if not job or job.get("kind") != "p4s":
        sys.exit(f"不是 p4s 作业：{job_id}")
    if job.get("state") != "done" or not job.get("url"):
        sys.exit("仅允许对已完成且有结果 URL 的 p4s 作业登记像素审查")
    job["visual_verdict"] = verdict
    job["visual_note"] = note.strip()
    json.dump(data, io.open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if verdict == "fail":
        img_note(P, job.get("sid") or job_id, "p4s", note.strip(), "重")
    print(f"{job_id} 像素审查登记为 {verdict}" + ("；⑤ 会挂这张图" if verdict == "pass" else "；⑤ 不挂，不重出，等用户点名"))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["sha", "check", "infer", "img-note", "img-report", "scene-visual",
                                    "blocking-visual"])
    ap.add_argument("--job", default="")
    ap.add_argument("--verdict", choices=["pass", "fail"])
    ap.add_argument("--note", default="")
    ap.add_argument("--phase", default="")
    ap.add_argument("--issue", default="")
    ap.add_argument("--level", default="轻", choices=["重", "轻"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--sid", default="")
    ap.add_argument("--states", default="first")
    a = ap.parse_args()
    if a.cmd == "sha":
        print(sha(a.project, a.sid))
        return 0
    if a.cmd == "img-note":
        if not (a.sid and a.phase and a.issue):
            sys.exit("img-note 需要 --sid --phase --issue")
        return img_note(a.project, a.sid, a.phase, a.issue, a.level)
    if a.cmd == "img-report":
        return img_report(a.project)
    if a.cmd == "scene-visual":
        if not (a.job and a.verdict and a.note):
            sys.exit("scene-visual 需要 --job --verdict --note")
        return scene_visual(a.project, a.job, a.verdict, a.note)
    if a.cmd == "blocking-visual":
        if not (a.job and a.verdict and a.note):
            sys.exit("blocking-visual 需要 --job --verdict --note")
        return blocking_visual(a.project, a.job, a.verdict, a.note)
    if a.cmd == "infer":
        return cmd_infer(a.project, a.states)
    return run(a.project, a.states)


if __name__ == "__main__":
    sys.exit(main())
