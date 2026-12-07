#!/usr/bin/env python3
"""本地场景参考图库。只复制来源文件，不联网、不移动源文件。"""
import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
LIB = os.path.join(ROOT, "assets", "scene-library")
INDEX = os.path.join(LIB, "index.json")


def load_index():
    if not os.path.isfile(INDEX):
        return {"schema": "manju-scene-library/v1", "items": []}
    with io.open(INDEX, encoding="utf-8") as f:
        data = json.load(f)
    if data.get("schema") != "manju-scene-library/v1" or not isinstance(data.get("items"), list):
        raise ValueError("图库索引格式无效")
    return data


def save_index(data):
    tmp = INDEX + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, INDEX)


def tokens(values):
    return [x.strip() for v in values for x in v.replace("，", ",").split(",") if x.strip()]


def add(args):
    source = os.path.abspath(args.file)
    if not os.path.isfile(source):
        raise ValueError(f"找不到源图片：{source}")
    digest = hashlib.sha256()
    with open(source, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    sha = digest.hexdigest()
    data = load_index()
    for item in data["items"]:
        if item["sha256"] == sha:
            print(f"已去重：{item['id']} {item['file']}")
            return 0
    ext = os.path.splitext(source)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        raise ValueError("仅收录 PNG/JPG/WEBP/BMP 图片")
    item_id = "scene-" + sha[:16]
    dest_name = item_id + ext
    dest = os.path.join(LIB, dest_name)
    shutil.copy2(source, dest)
    item = {
        "id": item_id,
        "file": dest_name,
        "sha256": sha,
        "source_url": args.source_url,
        "authorization": args.authorization,
        "tags": tokens(args.tag),
        "view": args.view,
        "structure": args.structure,
        "limitations": args.limitation,
        "added_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    data["items"].append(item)
    try:
        save_index(data)
    except Exception:
        os.remove(dest)
        raise
    print(f"已收录：{item_id} {dest}")
    return 0


def search(args):
    data = load_index()
    terms = [x.casefold() for x in tokens(args.query)]
    found = []
    for item in data["items"]:
        haystack = " ".join([item.get("id", ""), item.get("source_url", ""), item.get("view", ""),
                              item.get("structure", ""), *item.get("tags", []), *item.get("limitations", [])]).casefold()
        if terms and not all(term in haystack for term in terms):
            continue
        if args.view and item.get("view") != args.view:
            continue
        if args.structure and args.structure.casefold() not in item.get("structure", "").casefold():
            continue
        found.append(item)
    print(json.dumps(found, ensure_ascii=False, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(description="管理 manju-v2 本地场景图库（离线）")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add", help="复制图片并记录来源与适用元数据")
    p.add_argument("--file", required=True)
    p.add_argument("--source-url", required=True, help="原始网页 URL；本工具不访问该地址")
    p.add_argument("--authorization", default="unknown", choices=("unknown", "licensed", "public-domain", "restricted"))
    p.add_argument("--tag", action="append", default=[])
    p.add_argument("--view", required=True, help="机位，如正面、左侧、车厢后排斜视")
    p.add_argument("--structure", required=True, help="空间结构摘要")
    p.add_argument("--limitation", action="append", default=[], help="适用限制，可重复")
    p.set_defaults(func=add)
    p = sub.add_parser("search", help="按标签、视角、结构或限制检索")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--view", default="")
    p.add_argument("--structure", default="")
    p.set_defaults(func=search)
    args = ap.parse_args()
    try:
        return args.func(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
