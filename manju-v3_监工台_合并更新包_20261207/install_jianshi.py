#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""监工台跨平台安装器。

Windows 上 install_all.py 仍优先调用 install.ps1。
macOS / Linux 走这里：装技能、原地或新装插件、写 AGENTS.md 规则、备份。
不改用户的漫剧项目文件。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

MARKER = "---JIANSHI-INSTALL-JSON---"
END_MARKER = "---END---"
BLOCK_START = "<!-- manju-jianshi-update:start -->"
BLOCK_END = "<!-- manju-jianshi-update:end -->"
PLUGIN_ORDER = ("dsh-manju-monitor", "dsh-manju-jianshi")
SKIP_DIR_NAMES = {"__pycache__"}
KEEP_EXTRA_SUFFIXES = (".bak", ".bug", ".func", ".ok")


def script_dir() -> Path:
    return Path(__file__).resolve().parent


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8")


def package_version(root: Path) -> str:
    version_file = root / "VERSION.txt"
    if version_file.is_file():
        line = read_text(version_file).splitlines()
        if line and line[0].strip():
            return line[0].strip()
    pkg = root / "plugins" / "dsh-manju-jianshi" / "package.json"
    if pkg.is_file():
        try:
            return str(json.loads(read_text(pkg)).get("version") or "").strip()
        except json.JSONDecodeError:
            return ""
    return ""


def dependency_path(profile_dir: Path, dep_name: str) -> Path | None:
    pkg_file = profile_dir / "package.json"
    if pkg_file.is_file():
        try:
            pkg = json.loads(read_text(pkg_file))
        except json.JSONDecodeError:
            pkg = {}
        deps = pkg.get("dependencies") if isinstance(pkg, dict) else None
        val = deps.get(dep_name) if isinstance(deps, dict) else None
        if isinstance(val, str):
            match = re.match(r"^(?:link|file):(.+)$", val.strip())
            if match:
                target = Path(match.group(1).strip())
                if not target.is_absolute():
                    target = profile_dir / target
                if target.exists():
                    return target.resolve()
    parts = dep_name.split("/")
    linked = profile_dir.joinpath("node_modules", *parts)
    if linked.exists():
        return linked.resolve()
    return None


def pick_profile(dsh: Path, explicit: str) -> tuple[Path | None, str]:
    profiles = dsh / "profiles"
    names = sorted(p.name for p in profiles.iterdir() if p.is_dir()) if profiles.is_dir() else []
    if explicit:
        chosen = profiles / explicit
        if not chosen.is_dir():
            raise FileNotFoundError(f"找不到 profile：{chosen}")
        return chosen, explicit
    ordered = ["desktop"] + [name for name in names if name != "desktop"]
    for name in ordered:
        if name not in names:
            continue
        profile_dir = profiles / name
        if dependency_path(profile_dir, "@local/dsh-manju-jianshi"):
            return profile_dir, name
    if "desktop" in names:
        return profiles / "desktop", "desktop"
    if names:
        return profiles / names[0], names[0]
    return None, ""


def should_skip(rel: Path) -> bool:
    return any(part in SKIP_DIR_NAMES or part.endswith(".pyc") for part in rel.parts)


def copy_tree(src: Path, dst: Path, dry: bool) -> int:
    count = 0
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        if should_skip(rel):
            continue
        target = dst / rel
        if path.is_dir():
            if not dry:
                target.mkdir(parents=True, exist_ok=True)
            continue
        count += 1
        if dry:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return count


def sync_tree(src: Path, dst: Path, dry: bool) -> int:
    copied = copy_tree(src, dst, dry)
    keep = set()
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        if should_skip(rel) or path.is_dir():
            continue
        keep.add(rel.as_posix())
    if dst.is_dir():
        for path in list(dst.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(dst)
            if rel.as_posix() in keep or should_skip(rel):
                continue
            if path.suffix.lower() in KEEP_EXTRA_SUFFIXES or path.name.endswith(".bak"):
                continue
            if not dry:
                path.unlink()
    return copied


def backup_dir(src: Path, dest: Path, dry: bool) -> None:
    if not src.exists() or dry:
        return
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, copy_function=shutil.copyfile, dirs_exist_ok=True)


def agents_block(skill_dst: Path) -> str:
    ps1 = skill_dst / "scripts" / "update_self.ps1"
    py = skill_dst / "scripts" / "update_self.py"
    return (
        f"{BLOCK_START}\n"
        "## 监工台更新（分发包）\n\n"
        "当用户说「帮我更新这个技能」「更新监工台」「升级监工台」时，按下面做，不要当普通巡检：\n\n"
        "1. Windows：`powershell -NoProfile -ExecutionPolicy Bypass -File "
        f"\"{ps1}\"`。macOS：`python3 \"{py}\"`。"
        "用户拖进来的是压缩包或文件夹就加 `--package \"<路径>\"`（Windows 用 `-PackagePath`）。\n"
        "2. 脚本会打印 `---JIANSHI-UPDATE-JSON---`。`needsReload=true` 时，用 plugin_manager 找到 "
        "`@local/dsh-manju-jianshi` 和 `@local/dsh-manju-monitor`，先 enabled=false 再 enabled=true；"
        "重载失败就让用户重启 DSH。\n"
        "3. 报告只写：旧版本 → 新版本、备份路径、技能是否已换、插件要不要重启。提醒用户新开一个会话再用。\n"
        "4. 只替换技能与插件文件，不改用户项目文件，不重出图。找不到分发包就明说，不要编版本号。\n\n"
        f"{BLOCK_END}\n"
    )


def upsert_agents(agents_path: Path, block: str, dry: bool) -> None:
    existing = read_text(agents_path) if agents_path.is_file() else ""
    pattern = re.compile(re.escape(BLOCK_START) + r".*?" + re.escape(BLOCK_END) + r"\r?\n?", re.S)
    if pattern.search(existing):
        updated = pattern.sub(block, existing, count=1)
    else:
        sep = "" if not existing or existing.endswith("\n") else "\n"
        updated = existing + sep + "\n" + block
    if not dry:
        agents_path.parent.mkdir(parents=True, exist_ok=True)
        agents_path.write_text(updated, encoding="utf-8", newline="\n")


def check_syntax(skill_dst: Path) -> list[str]:
    warnings = []
    scripts = skill_dst / "scripts"
    if not scripts.is_dir():
        return ["技能 scripts 目录不存在"]
    for path in scripts.glob("*.py"):
        try:
            ast.parse(read_text(path), filename=str(path))
        except SyntaxError as exc:
            warnings.append(f"语法错误 {path.name}：{exc}")
    return warnings


def emit(payload: dict) -> dict:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    print(f"{MARKER}{text}{END_MARKER}")
    return payload


def install(
    root: Path,
    dsh: Path,
    *,
    dry: bool = False,
    profile: str = "",
    no_agents: bool = False,
) -> dict:
    warnings: list[str] = []
    log: list[str] = []
    version = package_version(root)
    skill_src = root / "skills" / "manju-v2-jianshi"
    if not skill_src.is_dir() or not (root / "plugins" / "dsh-manju-jianshi" / "index.js").is_file():
        return emit({
            "ok": False,
            "version": version,
            "warnings": [f"不是监工台分发包：{root}"],
            "logTail": "",
        })
    if not dsh.is_dir():
        return emit({
            "ok": False,
            "version": version,
            "warnings": [f"找不到 DSH 主目录 {dsh}。先在这台机器登录一次 DSH。"],
            "logTail": "",
        })

    try:
        profile_dir, profile_name = pick_profile(dsh, profile)
    except FileNotFoundError as exc:
        return emit({"ok": False, "version": version, "warnings": [str(exc)], "logTail": ""})

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_root = dsh / "_backups" / "jianshi-update" / stamp
    suffix = 0
    while backup_root.exists():
        suffix += 1
        backup_root = dsh / "_backups" / "jianshi-update" / f"{stamp}-{suffix}"
    skill_dst = dsh / "skills" / "manju-v2-jianshi"
    fresh: list[dict] = []
    plugins: dict[str, str] = {}

    if not dry:
        backup_root.mkdir(parents=True, exist_ok=True)
    backup_dir(skill_dst, backup_root / "skills" / "manju-v2-jianshi", dry)
    sync_tree(skill_src, skill_dst, dry)
    if not dry:
        (skill_dst / "VERSION").write_text(f"{version}\n{datetime.now().strftime('%Y-%m-%d')}\n", encoding="utf-8")
    log.append(f"skill -> {skill_dst}")

    for name in PLUGIN_ORDER:
        src = root / "plugins" / name
        dep = f"@local/{name}"
        resolved = dependency_path(profile_dir, dep) if profile_dir else None
        fresh_install = resolved is None
        if fresh_install:
            dest = dsh / "extensions" / f"dsh-manju-jianshi-{version}" / "plugins" / name
            fresh.append({"name": dep, "dir": str(dest)})
            log.append(f"fresh {dep} -> {dest}")
        else:
            dest = resolved
            log.append(f"in-place {dep} -> {dest}")
        backup_dir(dest, backup_root / "plugins" / name, dry)
        if src.resolve() != dest.resolve():
            sync_tree(src, dest, dry)
        else:
            log.append(f"skip self-copy {dep}")
        plugins[dep] = str(dest)

    if not no_agents:
        upsert_agents(dsh / "AGENTS.md", agents_block(skill_dst), dry)
        log.append(f"agents -> {dsh / 'AGENTS.md'}")
    if not dry:
        (dsh / "update-packages").mkdir(parents=True, exist_ok=True)

    if not dry:
        warnings.extend(check_syntax(skill_dst))
        report_dir = dsh / "plugin-data" / "dsh-manju-jianshi"
        report_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "version": version,
            "installedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "profile": profile_name,
            "backup": str(backup_root),
            "plugins": plugins,
            "freshInstall": fresh,
            "warnings": warnings,
            "installer": "install_jianshi.py",
        }
        (report_dir / "last-update.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    return emit({
        "ok": not warnings,
        "needsReload": True,
        "version": version,
        "profile": profile_name,
        "backup": str(backup_root),
        "plugins": plugins,
        "freshInstall": fresh,
        "warnings": warnings,
        "dryRun": dry,
        "logTail": "\n".join(log[-12:]),
    })


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="安装监工台技能和插件（macOS / Linux / Windows）")
    parser.add_argument("--home", default="", help="覆盖用户主目录，测试用")
    parser.add_argument("--dsh", default="", help="覆盖 ~/.dsh")
    parser.add_argument("--package", default="", help="分发包目录，默认本脚本所在目录")
    parser.add_argument("--profile", default="", help="指定 profile 名")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-agents", action="store_true")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else Path.home()
    dsh = Path(args.dsh).expanduser() if args.dsh else home / ".dsh"
    root = Path(args.package).expanduser().resolve() if args.package else script_dir()
    result = install(
        root,
        dsh,
        dry=args.dry_run,
        profile=args.profile,
        no_agents=args.no_agents,
    )
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
