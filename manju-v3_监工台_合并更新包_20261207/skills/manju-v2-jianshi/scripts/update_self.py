#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""监工台自更新（macOS / Linux，Windows 仍用 update_self.ps1）。

找到分发包或解压用户给的 zip，比版本，再调用同目录的 install_jianshi.py。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

MARKER = "---JIANSHI-UPDATE-JSON---"
END_MARKER = "---END---"


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8")


def parse_ver(text: str) -> tuple:
    parts = []
    for piece in str(text or "").strip().split("."):
        if piece.isdigit():
            parts.append(int(piece))
        else:
            break
    return tuple(parts)


def version_of(root: Path) -> str:
    version_file = root / "VERSION.txt"
    if version_file.is_file():
        lines = read_text(version_file).splitlines()
        if lines and lines[0].strip():
            return lines[0].strip()
    pkg = root / "plugins" / "dsh-manju-jianshi" / "package.json"
    if pkg.is_file():
        try:
            return str(json.loads(read_text(pkg)).get("version") or "").strip()
        except json.JSONDecodeError:
            return ""
    return ""


def looks_like_package(root: Path) -> bool:
    return (
        (root / "skills" / "manju-v2-jianshi" / "SKILL.md").is_file()
        and (root / "plugins" / "dsh-manju-jianshi" / "index.js").is_file()
        and ((root / "install_jianshi.py").is_file() or (root / "install.ps1").is_file() or (root / "install_all.py").is_file())
    )


def emit(payload: dict) -> dict:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    print(f"{MARKER}{text}{END_MARKER}")
    return payload


def search_roots(home: Path) -> list[Path]:
    roots = [
        home / "Desktop",
        home / "Downloads",
        home / ".dsh" / "update-packages",
    ]
    if os.name == "nt":
        roots.extend([Path("D:/"), Path("C:/Users") / os.environ.get("USERNAME", "") / "Desktop"])
    return [path for path in roots if path.is_dir()]


def find_best(home: Path) -> Path | None:
    found: list[tuple[tuple, Path]] = []
    for base in search_roots(home):
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for child in children:
            if child.name.startswith("."):
                continue
            if child.is_dir() and looks_like_package(child):
                found.append((parse_ver(version_of(child)), child))
            elif child.is_file() and child.suffix.lower() == ".zip":
                found.append((parse_ver(child.stem), child))
    if not found:
        return None
    found.sort(key=lambda item: item[0])
    return found[-1][1]


def unzip(zip_path: Path, home: Path) -> Path:
    staging = home / ".dsh" / "update-packages" / "_staging" / re.sub(r"[^\w.\-]+", "_", zip_path.stem)
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(staging)
    if looks_like_package(staging):
        return staging
    dirs = [p for p in staging.iterdir() if p.is_dir() and looks_like_package(p)]
    if len(dirs) == 1:
        return dirs[0]
    raise FileNotFoundError(f"压缩包里没有监工台分发包：{zip_path}")


def current_version(dsh: Path) -> str:
    for path in (
        dsh / "skills" / "manju-v2-jianshi" / "VERSION",
        dsh / "plugin-data" / "dsh-manju-jianshi" / "last-update.json",
    ):
        if not path.is_file():
            continue
        if path.suffix == ".json":
            try:
                return str(json.loads(read_text(path)).get("version") or "").strip()
            except json.JSONDecodeError:
                continue
        line = read_text(path).splitlines()
        if line and line[0].strip():
            return line[0].strip()
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用分发包更新已安装的监工台")
    parser.add_argument("--package", default="", help="zip 或已解压的分发包目录")
    parser.add_argument("--home", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else Path.home()
    dsh = home / ".dsh"
    given = Path(args.package).expanduser() if args.package else None
    try:
        if given and given.is_file() and given.suffix.lower() == ".zip":
            package = unzip(given, home)
        elif given and given.is_dir():
            package = given.resolve()
        else:
            found = find_best(home)
            if found is None:
                emit({"ok": False, "action": "missing", "warnings": ["找不到监工台分发包。把包放到桌面、下载或 ~/.dsh/update-packages，或传入 --package。"]})
                return 1
            package = unzip(found, home) if found.suffix.lower() == ".zip" else found
        if not looks_like_package(package):
            emit({"ok": False, "action": "missing", "warnings": [f"目录不是监工台分发包：{package}"]})
            return 1
    except (OSError, zipfile.BadZipFile, FileNotFoundError) as exc:
        emit({"ok": False, "action": "missing", "warnings": [str(exc)]})
        return 1

    new_ver = version_of(package)
    old_ver = current_version(dsh)
    if args.check or (old_ver and parse_ver(new_ver) <= parse_ver(old_ver) and not args.force):
        emit({
            "ok": True,
            "action": "already-latest" if old_ver and parse_ver(new_ver) <= parse_ver(old_ver) else "check",
            "from": old_ver,
            "to": new_ver,
            "package": str(package),
            "needsReload": False,
        })
        return 0

    installer = package / "install_jianshi.py"
    if not installer.is_file():
        emit({"ok": False, "action": "missing", "warnings": [f"分发包没有 install_jianshi.py：{package}"]})
        return 1
    sys.path.insert(0, str(package))
    import install_jianshi  # noqa: E402

    result = install_jianshi.install(package, dsh)
    result["action"] = "updated"
    result["from"] = old_ver
    result["to"] = new_ver
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
