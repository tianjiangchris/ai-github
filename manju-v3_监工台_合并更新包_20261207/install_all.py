#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""manju-v3 + 监工台 合并更新器。

一次跑完两件事：
  1) 把 payload/manju-v3 装到  ~/.workbuddy/skills/manju-v3（旧版先备份成 zip）
     payload/voice-director 有的话一并装到 ~/.workbuddy/skills/voice-director
  2) 装监工台技能与插件到 ~/.dsh。Windows 仍调 install.ps1；
     macOS / Linux 调 install_jianshi.py（不调用 PowerShell）
  3) 跑一遍关键自测（v3 lint / 门禁自测 / 分档回归；监工 selftest / 对齐）

用法：
  python3 -I -B -X utf8 install_all.py --yes
macOS 也可以双击 安装更新-macOS.command。
可选：
  --home <目录>        目标用户目录（默认用户主目录），自测用
  --check              只体检、不改动
  --no-plugins         只装技能，不动 DSH 插件（插件自己另行安装）
  --no-selftest        跳过自测
  --dry-run            只打印计划
"""
import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = os.path.join(ROOT, "payload")
WB_SKILLS = (("manju-v3", "manju-v3"), ("voice-director", "voice-director"))
JIANSHI = "manju-v2-jianshi"
PKG_LABEL = "manju-v3(2026-12-07) + 监工台 1.3.6（合并包，含 macOS）"


def step(text):
    print("\n== " + text + " ==", flush=True)


def info(text):
    print("  " + text, flush=True)


def ok(text):
    print("  [OK] " + text, flush=True)


def warn(text):
    print("  [!]  " + text, flush=True)


def run(cmd, cwd=None, env=None):
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900)
    except Exception as e:  # noqa: BLE001
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def backup_dir(path, backup_root):
    """把现有目录压成 zip 备份，返回备份路径（不存在返回空串）。"""
    if not os.path.isdir(path):
        return ""
    os.makedirs(backup_root, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    base = os.path.join(backup_root, "%s-%s" % (os.path.basename(path), ts))
    shutil.make_archive(base, "zip", root_dir=os.path.dirname(path),
                        base_dir=os.path.basename(path))
    return base + ".zip"


def install_tree(src, dst, backup_root, label):
    bak = backup_dir(dst, backup_root)
    if bak:
        ok("%s 旧版已备份 -> %s" % (label, bak))
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    ok("%s 已安装 -> %s" % (label, dst))
    return bak


def _jianshi_fallback(dsh, reason, extra=None):
    warn(reason + "，改用兜底：只拷监工台技能（插件需要另行安装）")
    src = os.path.join(ROOT, "skills", JIANSHI)
    dst = os.path.join(dsh, "skills", JIANSHI)
    blob = {"fallback": True}
    if extra:
        blob.update(extra)
    if os.path.isdir(src):
        blob["backup"] = install_tree(src, dst, os.path.join(dsh, "_skill_backups"), "监工台技能（兜底）")
        return blob
    blob["skipped"] = True
    blob["reason"] = reason
    return blob


def install_jianshi(home, dry, no_plugins):
    """Windows 调 install.ps1；macOS / Linux 调 install_jianshi.py。失败则只拷技能。"""
    dsh = os.path.join(home, ".dsh")
    if not os.path.isdir(dsh):
        warn("找不到 DSH 目录 %s：只装 v3，监工台跳过。先装/登录一次 DSH 再重跑本包。" % dsh)
        return {"skipped": True, "reason": "no .dsh"}
    if no_plugins:
        src = os.path.join(ROOT, "skills", JIANSHI)
        dst = os.path.join(dsh, "skills", JIANSHI)
        if not os.path.isdir(src):
            return {"skipped": True, "reason": "no skill in package"}
        bak = install_tree(src, dst, os.path.join(dsh, "_skill_backups"), "监工台技能（--no-plugins）")
        return {"skillOnly": True, "backup": bak}
    if sys.platform == "win32" and shutil.which("powershell") and os.path.isfile(os.path.join(ROOT, "install.ps1")):
        ps = os.path.join(ROOT, "install.ps1")
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps,
               "-PackageRoot", ROOT, "-DshHome", dsh, "-Yes"]
        if dry:
            cmd.append("-DryRun")
        r = run(cmd)
        out = (r.stdout or "") + (r.stderr or "")
        print(out.rstrip())
        blob = {}
        for marker, end in (("---JIANSHI-INSTALL-JSON---", "---END---"),
                            ("---JIANSHI-UPDATE-JSON---", "---END---")):
            if marker in out:
                try:
                    raw = out.split(marker, 1)[1].split(end, 1)[0]
                    blob = json.loads(raw)
                    break
                except Exception:
                    blob = {}
        # install.ps1 在「没装过插件、放到 extensions 待接」时会返回 2，但 JSON ok=true，属成功
        if blob.get("ok") is True:
            return blob
        return _jianshi_fallback(dsh, "install.ps1 没给出 ok=true（返回 %d）" % r.returncode,
                                 {"rc": r.returncode, "raw": blob})
    py = os.path.join(ROOT, "install_jianshi.py")
    if not os.path.isfile(py):
        return _jianshi_fallback(dsh, "包里缺 install_jianshi.py")
    info("当前系统不用 PowerShell，改用 install_jianshi.py")
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    jianshi_mod = importlib.import_module("install_jianshi")
    blob = jianshi_mod.install(Path(ROOT), Path(dsh), dry=dry)
    if blob.get("ok") is True:
        fresh = blob.get("freshInstall") or []
        if fresh:
            info("有插件是第一次安装，需要在 DSH 里接上：先 @local/dsh-manju-monitor，再 @local/dsh-manju-jianshi")
        return blob
    return _jianshi_fallback(dsh, "install_jianshi.py 没给出 ok=true", {"raw": blob})


def verify(home, python_exe):
    step("自测验证")
    v3 = os.path.join(home, ".workbuddy", "skills", "manju-v3")
    js = os.path.join(home, ".dsh", "skills", JIANSHI)
    env = dict(os.environ)
    env["MANJU_V3_SKILL"] = v3
    checks = [
        ("v3 lint_rules", os.path.join(v3, "scripts", "lint_rules.py"), v3, ["-I", "-X", "utf8"]),
        ("v3 selftest_gates", os.path.join(v3, "scripts", "selftest_gates.py"), v3, ["-I", "-X", "utf8"]),
        ("v3 分档回归", os.path.join(v3, "_tests", "test_tier_gates.py"), v3, ["-I", "-X", "utf8"]),
        ("监工 selftest", os.path.join(js, "scripts", "selftest.py"), js, ["-I"]),
        ("监工 --align", os.path.join(js, "scripts", "jianshi.py"), js, ["-I"]),
    ]
    results = {}
    for name, script, cwd, flags in checks:
        if not os.path.isfile(script):
            results[name] = "missing"
            warn("%s：脚本不存在（跳过）" % name)
            continue
        cmd = [python_exe] + flags + [script]
        if name == "监工 --align":
            cmd.append("--align")
        r = run(cmd, cwd=cwd, env=env)
        tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-1:] or [""]
        results[name] = {"rc": r.returncode, "last": tail[0][:200]}
        if r.returncode == 0:
            ok("%s：通过（%s）" % (name, tail[0][:120]))
        else:
            warn("%s：返回 %d（%s）" % (name, r.returncode, tail[0][:160]))
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default="")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-plugins", action="store_true")
    ap.add_argument("--no-selftest", action="store_true")
    a = ap.parse_args()

    home = os.path.abspath(a.home or os.environ.get("USERPROFILE") or os.path.expanduser("~"))
    result = {"ok": False, "package": PKG_LABEL, "home": home, "check": bool(a.check),
              "v3": "", "voice": "", "jianshi": {}, "backups": [], "selftests": {}, "notes": []}

    print("=" * 66)
    print(" " + PKG_LABEL)
    print(" 目标用户目录：" + home)
    print(" 包目录：" + ROOT)
    print("=" * 66)

    if not os.path.isdir(PAYLOAD):
        print("[X] 包里缺 payload 目录：压缩包没解压完整，重新解压整个包再跑。")
        return 1

    # ---- 1) manju-v3（+ voice-director） ----
    step("安装 manju-v3")
    if not os.path.isdir(os.path.join(PAYLOAD, "manju-v3")):
        print("[X] payload 里没有 manju-v3，包不完整。")
        return 1
    for src_name, dst_name in WB_SKILLS:
        src = os.path.join(PAYLOAD, src_name)
        if not os.path.isdir(src):
            if src_name == "voice-director":
                info("包里没有 voice-director（可跳过）")
                continue
            print("[X] 缺 payload/" + src_name)
            return 1
        dst = os.path.join(home, ".workbuddy", "skills", dst_name)
        backups = os.path.join(home, ".workbuddy", "_skill_backups")
        if a.check:
            state = "已装" if os.path.isdir(dst) else "未装"
            info("%s：%s（%s）" % (src_name, state, dst))
            result["v3" if src_name == "manju-v3" else "voice"] = {"status": state, "path": dst}
            continue
        if a.dry_run:
            info("计划安装 %s -> %s" % (src_name, dst))
            continue
        bak = install_tree(src, dst, backups, src_name)
        if bak:
            result["backups"].append(bak)
        if src_name == "manju-v3":
            result["v3"] = dst
        else:
            result["voice"] = dst

    # ---- 2) 监工台技能 + 插件 ----
    step("安装监工台（技能 + 插件）")
    if a.check:
        js = os.path.join(home, ".dsh", "skills", JIANSHI)
        info("监工台：%s（%s）" % ("已装" if os.path.isdir(js) else "未装", js))
        result["jianshi"] = {"status": "installed" if os.path.isdir(js) else "missing"}
    else:
        result["jianshi"] = install_jianshi(home, bool(a.dry_run), a.no_plugins)

    # ---- 3) 自测 ----
    if not a.check and not a.dry_run and not a.no_selftest:
        result["selftests"] = verify(home, sys.executable)
        failed = [k for k, v in result["selftests"].items()
                  if isinstance(v, dict) and v.get("rc") not in (0, None)]
        if failed:
            result["notes"].append("自测未全过：" + "、".join(failed))
    elif a.check:
        info("体检模式：不改动、不跑自测")

    result["ok"] = bool(result["v3"]) and (a.check or not result["notes"])
    print("\n" + "=" * 66)
    if result["ok"]:
        print("[OK] 合并更新完成：" + PKG_LABEL)
    else:
        print("[X] 更新没完成，看上面的 [!] 行；v3 或自测有问题。")
    print("=" * 66)
    v3ver = ""
    try:
        v3ver = open(os.path.join(home, ".workbuddy", "skills", "manju-v3", "SKILL.md"),
                     encoding="utf-8").read(400).splitlines()[0]
    except Exception:
        pass
    result["v3_skill_head"] = v3ver[:120]
    print("---MANJU-COMBO-INSTALL-JSON---" + json.dumps(result, ensure_ascii=False) + "---END---")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
