#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ref_audit_selftest.py — ref_audit.py 自测（只读：只在临时目录造样本）。

跑法：
  python ref_audit_selftest.py
  python ref_audit_selftest.py --real "D:\\漫剧项目\\<剧名>"

五段：
  1. 链式样本：同 sid 第二版 refs 指向同 sid 第一版 → 应报 1 条；
  2. 正常样本：p3a/p3b/p3g/video 都按基准图挂参考 → 应报 0 条；
  3. 旧版文件样本：ref 是 "-v6" 旧版文件路径或带版本号的引用名 → 应报 2 条（旧版参考）；
  4. 空目录：无 _jobs/ → findings=0、不报错；
  5. 真实项目：跑 D:\\漫剧项目\\修罗场：九位前女友找上门 → 不崩、给 findings 数。
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "ref_audit.py")
REAL_DEFAULT = r"D:\漫剧项目\修罗场：九位前女友找上门"


def make_job(job_id, sid=None, node=None, out=None, refs=None,
             typ="char", state="done", **kw):
    rec = {
        "job_id": job_id,
        "name": str(job_id).split(":", 1)[-1],
        "sid": sid,
        "node_id": node,
        "out": out,
        "refs": list(refs or []),
        "state": state,
        "type": typ,
    }
    rec.update(kw)
    return rec


def write_jobs(root, name, jobs):
    os.makedirs(os.path.join(root, "_jobs"), exist_ok=True)
    data = {"schema": "manju-mcp-jobs/v1", "kind": "image", "jobs": jobs}
    path = os.path.join(root, "_jobs", name)
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def run_audit(project, extra=None):
    cmd = [sys.executable, SCRIPT, "--project", project, "--json"]
    cmd += list(extra or [])
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")


def parse(proc):
    return json.loads(proc.stdout)


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + ((" — " + detail) if detail else ""))
    return bool(ok)


# ---------------------------------------------------------------- 样本
def build_chain_sample(root):
    """同 sid C001-1 的 p3a 第二版把第一版节点当参考 → 1 条链式参考。"""
    base = "11111111-1111-1111-1111-111111111111"
    v1 = "22222222-2222-2222-2222-222222222222"
    v2 = "33333333-3333-3333-3333-333333333333"
    write_jobs(root, "p2.json", [
        make_job("p2:C001-1", "C001-1", base, "03_设定图/C001-1.png"),
    ])
    write_jobs(root, "p3a.json", [
        make_job("p3a:C001-1", "C001-1", v1, "04_精修/C001-1_v1.png",
                 refs=[{"name": "p2:C001-1", "node_id": base}]),
        make_job("p3a:C001-1#redo", "C001-1", v2, "04_精修/C001-1_v2.png",
                 refs=[{"name": "p3a:C001-1", "node_id": v1}]),
    ])


def build_normal_sample(root):
    """各阶段都按基准图挂参考，另有 video 作业（无 sid，不适用）→ 0 条。"""
    base = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    sbase = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    p3a = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    p3b2 = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    sstate = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    vid = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    write_jobs(root, "p2.json", [
        make_job("p2:C001-1", "C001-1", base, "03_设定图/C001-1.png"),
        make_job("p2:S001-1", "S001-1", sbase, "03_设定图/S001_基准.png",
                 refs=[{"name": "平面图:S001-1",
                        "node_id": "99999999-9999-9999-9999-999999999999"}], typ="scene"),
    ])
    write_jobs(root, "p3a.json", [
        make_job("p3a:C001-1", "C001-1", p3a, "04_精修/C001-1·p3a.png",
                 refs=[{"name": "p2:C001-1", "node_id": base}]),
    ])
    write_jobs(root, "p3b.json", [
        make_job("p3b:C001-2", "C001-2", p3b2, "05_多状态/C001-2.png",
                 refs=[{"name": "p3a:C001-1", "node_id": p3a}]),
        make_job("p3b:S001-2", "S001-2", sstate, "05_多状态/S001-2.png",
                 refs=[{"name": "p2:S001-1", "node_id": sbase}], typ="scene"),
    ])
    write_jobs(root, "p3g.json", [
        make_job("p3g:p2:S001-1@primary:aaa", "S001-1", "12121212-1212-1212-1212-121212121212",
                 "03_设定图/_清理终稿/S001_基准_aaa_清理.png",
                 refs=[{"name": "Image源图:S001-1@primary", "node_id": sbase}],
                 typ="scene", source_node_id=sbase, source_job_id="p2:S001-1"),
        make_job("p3g:p3b:S001-2@primary:bbb", "S001-2", "34343434-3434-3434-3434-343434343434",
                 "03_设定图/_清理终稿/S001-2_bbb_清理.png",
                 refs=[{"name": "Image源图:S001-2@primary", "node_id": sstate}],
                 typ="scene", source_node_id=sstate, source_job_id="p3b:S001-2"),
    ])
    write_jobs(root, "ep01_video.json", [
        {"g": "G01", "name": "EP01-G01 1-1", "node": vid,
         "refs": [base, p3a, sbase], "state": "generated", "run": True},
    ])


def build_version_file_sample(root):
    """ref 是带 -v6 的旧版文件路径 / 引用名（作业台账里没有这个节点）→ 2 条旧版参考。"""
    base = "55555555-5555-5555-5555-555555555555"
    base2 = "77777777-7777-7777-7777-777777777777"
    write_jobs(root, "p2.json", [
        make_job("p2:C001-1", "C001-1", base, "03_设定图/C001-1.png"),
        make_job("p2:C002-1", "C002-1", base2, "03_设定图/C002-1.png"),
    ])
    write_jobs(root, "p3a.json", [
        make_job("p3a:C001-1", "C001-1", "66666666-6666-6666-6666-666666666666",
                 "04_精修/C001-1·p3a.png",
                 refs=[{"name": "旧版",
                        "file": "04_精修/C001-1_v6.png"}]),
        make_job("p3a:C002-1", "C002-1", "88888888-8888-8888-8888-888888888888",
                 "04_精修/C002-1·p3a.png",
                 refs=[{"name": "C002-1_v6"}]),
    ])


# ---------------------------------------------------------------- 测试
def test_chain(tmp):
    root = os.path.join(tmp, "chain")
    build_chain_sample(root)
    proc = run_audit(root)
    if proc.returncode != 0:
        return check("链式样本：脚本正常退出", False, proc.stderr.strip())
    data = parse(proc)
    findings = data["findings"]
    ok = True
    ok &= check("链式样本：报 1 条", len(findings) == 1, "实际 %d 条" % len(findings))
    if findings:
        f = findings[0]
        keys = {"job", "g", "sid", "ref", "ref_sid", "ref_file", "reason"}
        ok &= check("链式样本：finding 字段齐全", keys <= set(f))
        ok &= check("链式样本：sid=C001-1", f["sid"] == "C001-1", str(f.get("sid")))
        ok &= check("链式样本：ref 指向 v1 节点",
                    f["ref"] == "22222222-2222-2222-2222-222222222222", str(f.get("ref")))
        ok &= check("链式样本：ref_sid=C001-1", f["ref_sid"] == "C001-1", str(f.get("ref_sid")))
        ok &= check("链式样本：ref_file=v1 输出",
                    f["ref_file"] == "04_精修/C001-1_v1.png", str(f.get("ref_file")))
        ok &= check("链式样本：reason 含「链式」", "链式" in f["reason"], f["reason"])
        print("      样例：" + json.dumps(f, ensure_ascii=False))
    return ok


def test_normal(tmp):
    root = os.path.join(tmp, "normal")
    build_normal_sample(root)
    proc = run_audit(root)
    if proc.returncode != 0:
        return check("正常样本：脚本正常退出", False, proc.stderr.strip())
    data = parse(proc)
    ok = True
    ok &= check("正常样本：报 0 条", len(data["findings"]) == 0,
                json.dumps(data["findings"], ensure_ascii=False)[:300])
    ok &= check("正常样本：确实判过参考边（checked>0）", data["checked"] > 0,
                "checked=%d" % data["checked"])
    ok &= check("正常样本：video 参考不误报", data["scanned"]["skipped_refs"] > 0,
                "skipped_refs=%d" % data["scanned"]["skipped_refs"])
    return ok


def test_version_file(tmp):
    root = os.path.join(tmp, "version")
    build_version_file_sample(root)
    proc = run_audit(root)
    if proc.returncode != 0:
        return check("旧版文件样本：脚本正常退出", False, proc.stderr.strip())
    data = parse(proc)
    ok = check("旧版样本：报 2 条", len(data["findings"]) == 2,
               "实际 %d 条" % len(data["findings"]))
    reasons = " | ".join(f["reason"] for f in data["findings"])
    ok &= check("旧版样本：reason 都含 v6", reasons.count("v6") >= 2, reasons)
    for f in data["findings"]:
        print("      样例：" + json.dumps(f, ensure_ascii=False))
    return ok


def test_empty(tmp):
    root = os.path.join(tmp, "empty")
    os.makedirs(root)
    proc = run_audit(root)
    if proc.returncode != 0:
        return check("空目录样本：不报错", False, proc.stderr.strip())
    data = parse(proc)
    ok = check("空目录样本：findings=0 且不崩",
               data["findings"] == [] and data["scanned"]["files"] == 0,
               json.dumps(data["scanned"], ensure_ascii=False))
    return ok


def test_real(project):
    if not project or not os.path.isdir(project):
        print("SKIP  真实项目：目录不存在（%s）" % project)
        return True
    proc = run_audit(project)
    ok = check("真实项目：脚本不崩、退出码 0", proc.returncode == 0,
               (proc.stderr or "").strip()[:300])
    if proc.returncode != 0:
        return ok
    data = parse(proc)
    print("      真实项目：findings=%d，可判定参考边=%d，未入台账=%d，不适用=%d"
          % (len(data["findings"]), data["checked"],
             data["scanned"]["unresolved_refs"], data["scanned"]["skipped_refs"]))
    if data["findings"]:
        print("      样例：" + json.dumps(data["findings"][0], ensure_ascii=False))
    else:
        print("      样例：无（作业台账里未发现链式参考；画布手操作节点不可判，见 scanned.unresolved_refs）")
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="ref_audit.py 自测（临时目录造样本，只读）")
    parser.add_argument("--real", default=REAL_DEFAULT,
                        help="真实项目路径（默认 %s）" % REAL_DEFAULT)
    args = parser.parse_args(argv)

    if not os.path.isfile(SCRIPT):
        print("找不到 %s" % SCRIPT)
        return 1

    tmp = tempfile.mkdtemp(prefix="ref_audit_selftest_")
    results = []
    try:
        print("== 1/5 链式样本（应报 1 条） ==")
        results.append(test_chain(tmp))
        print("\n== 2/5 正常样本（应报 0 条） ==")
        results.append(test_normal(tmp))
        print("\n== 3/5 旧版文件/引用名样本（应报 2 条） ==")
        results.append(test_version_file(tmp))
        print("\n== 4/5 空目录样本（不报错） ==")
        results.append(test_empty(tmp))
        print("\n== 5/5 真实项目（不崩，给 findings 数） ==")
        results.append(test_real(args.real))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for r in results if r)
    print("\n合计：%d/%d 段通过" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
