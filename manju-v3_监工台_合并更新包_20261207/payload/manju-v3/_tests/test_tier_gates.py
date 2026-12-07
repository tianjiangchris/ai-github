# -*- coding: utf-8 -*-
"""45 号分档门禁回归（2026-12-07）。

覆盖：pair.py init / review.py check / audit_run.py 对龙套·群演的跳过；
build_jobs.py 各阶段循环都有 is_light 闸门；tier 缺失时 audit_run 给提醒。

跑法：python -I -X utf8 _tests/test_tier_gates.py
"""
import io
import json
import os
import re
import subprocess
import sys
import tempfile

V3 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(V3, "scripts")
PY = sys.executable


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8").write(text)


def make_project(root, tiers=True):
    P = os.path.join(root, "剧")
    chars = [
        {"id": "C001", "name": "主角甲", "type": "char", "states": [{"sid": "C001-1", "beats": ["1-1"]}]},
        {"id": "C010", "name": "黄老师", "type": "char", "states": [{"sid": "C010-1", "beats": ["1-1"]}]},
        {"id": "C036", "name": "淮海学院学生", "type": "char", "states": [{"sid": "C036-1", "beats": ["2-1"]}]},
        {"id": "S001", "name": "客厅", "type": "scene", "states": [{"sid": "S001-1", "beats": ["1-1"]}]},
    ]
    if tiers:
        chars[0]["tier"] = "主角及主要配角"
        chars[1]["tier"] = "龙套"
        chars[2]["tier"] = "群演"
    write(os.path.join(P, "_config.json"), json.dumps({"title": "t", "theme": "仙侠", "style": "3d"}, ensure_ascii=False))
    write(os.path.join(P, "00_剧本.txt"), "1-1 日 内 客厅\n▲测试。\n")
    write(os.path.join(P, "01_总表", "assets.json"), json.dumps({"assets": chars}, ensure_ascii=False))
    write(os.path.join(P, "02_提示词", "C001-1.md"), "# C001-1 测试\n\n## 原文出处\n- ▲测试。\n")
    return P


def run(args, cwd=None):
    return subprocess.run([PY, "-I", "-X", "utf8"] + args, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", cwd=cwd or V3,
                          timeout=180)


results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


def main():
    root = tempfile.mkdtemp(prefix="tier-gates-")
    try:
        # 1) pair.py init：配对表不含轻资产
        P = make_project(root, tiers=True)
        r = run([os.path.join(SCRIPTS, "pair.py"), "init", "--project", P])
        pair_file = os.path.join(P, "01_总表", "配对.json")
        d = json.load(io.open(pair_file, encoding="utf-8")) if os.path.isfile(pair_file) else {}
        cids = set((d.get("chars") or {}).keys())
        sids = set((d.get("states") or {}).keys())
        check("pair.init 跳过龙套/群演", ("C001" in cids and "C010" not in cids and "C036" not in cids
                                      and "C010-1" not in sids and "C036-1" not in sids),
              "chars=%s states=%s" % (sorted(cids), sorted(sids)))
        check("pair.init 提示跳过数", "跳过 45 号轻资产" in (r.stdout or ""), (r.stdout or "")[-120:])

        # 2) review.py check --states first：不要求轻资产有 02 / 核对
        r2 = run([os.path.join(SCRIPTS, "review.py"), "check", "--project", P, "--states", "first"])
        out2 = (r2.stdout or "") + (r2.stderr or "")
        check("review.check 跳过龙套/群演", "C010-1" not in out2 and "C036-1" not in out2,
              "C010/C036 出现=%s" % ("C010-1" in out2 or "C036-1" in out2))
        check("review.check 仍查主角", "C001-1" in out2, out2[:120])

        # 3) audit_run：首状态提示词清单不含轻资产；有 tier 时不报「分档未做」
        r3 = run([os.path.join(SCRIPTS, "audit_run.py"), "--project", P, "--json"])
        try:
            a3 = json.loads(r3.stdout or "{}")
        except Exception:
            a3 = {}
        blob = json.dumps(a3, ensure_ascii=False)
        check("audit_run 首状态清单跳过轻资产", "C010-1" not in blob and "C036-1" not in blob, blob[:160])
        check("audit_run 有 tier 不报分档未做", "45 号分档未做" not in blob, "")

        # 4) 无 tier：audit_run 必须提醒「45 号分档未做」
        P2 = make_project(os.path.join(root, "无tier"), tiers=False)
        r4 = run([os.path.join(SCRIPTS, "audit_run.py"), "--project", P2, "--json"])
        check("audit_run 无 tier 给提醒", "45 号分档未做" in (r4.stdout or ""), (r4.stdout or "")[:160])

        # 5) build_jobs：六个阶段循环都有 is_light 闸门（防止以后改回去给轻资产编作业）
        src = io.open(os.path.join(SCRIPTS, "build_jobs.py"), encoding="utf-8").read()
        has_helper = "def is_light(" in src
        n_gates = len(re.findall(r"if is_light\(x\)", src))
        check("build_jobs 有 is_light 且各阶段都挂了闸门", has_helper and n_gates >= 6,
              "helper=%s gates=%d" % (has_helper, n_gates))

        # 6) check_prompts.iter_states 跳过轻资产（review 与 check_prompts 共用）
        sys.path.insert(0, SCRIPTS)
        import check_prompts  # noqa: E402
        assets = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
        got = {s["sid"] for _a, s in check_prompts.iter_states(P, assets, "first")}
        check("iter_states 跳过轻资产", "C001-1" in got and "C010-1" not in got and "C036-1" not in got,
              "got=%s" % sorted(got))
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)

    failed = 0
    for name, ok, detail in results:
        print(("PASS " if ok else "FAIL ") + name + ("  -> " + detail if detail and not ok else ""))
        if not ok:
            failed += 1
    print("合计 %d 条，失败 %d 条" % (len(results), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
