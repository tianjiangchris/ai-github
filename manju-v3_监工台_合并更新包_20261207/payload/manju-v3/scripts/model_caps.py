#!/usr/bin/env python3
"""模型能力实查：把 libtv 的 tool_spec 收敛成「选模型 / 定参数」要用的几个字段。

为什么需要
----------
不同模型的参数面差得很远：Kling 3.0 没有 ratio，resolution 是 std/pro；MiniMax H3 是
`768P/2K`；Wan 3.0 的枚举写成大写 `480P/720P/1080P`；图像那边 MJ 系根本没 quality。
所以「画质档」不能写死成 low/high/xhigh，必须按**用户选中的那个模型**的枚举来给，
调用时也要把枚举里的**原始字符串**原样传下去（大小写敏感）。

本脚本只读：查 supportModels 与单个模型的 schema，不创建节点、不烧额度。
结果缓存到 `<本skill>/.model_caps_cache.json`（默认 24 小时），避免每次开工都拉一遍。

用法
  python model_caps.py --list image            # 可选图像模型清单（含画质/分辨率摘要）
  python model_caps.py --list video            # 可选视频模型清单
  python model_caps.py --caps "Seedance 2.5"   # 单个模型的能力 JSON
  python model_caps.py --ask "Seedance 2.5"    # 开工提问用：画质可选值 + 时长范围
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(SKILL_DIR, ".model_caps_cache.json")
TTL = 24 * 3600

QUALITY_ORDER = ["low", "medium", "high", "xhigh", "max", "std", "pro", "auto"]
RES_ORDER = ["1k", "2k", "4k", "480p", "540p", "720p", "768p", "1080p"]
SIZE_RE = re.compile(r"^\d+(?:\.\d+)?\s*(?:k|p)$", re.I)


def _run(args):
    p = subprocess.run(["libtv"] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "").strip()[:400])
    return json.loads(p.stdout)


def _load_cache():
    if not os.path.isfile(CACHE):
        return {}
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(d):
    try:
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def enum_values(field):
    """枚举字段可能是 ['720p', ...] 或 [{'value': '720p', 'displayName': '720P'}, ...]。"""
    out = []
    for x in (field or {}).get("enum") or []:
        if isinstance(x, dict):
            out.append(str(x.get("value")))
        else:
            out.append(str(x))
    return out


def _sort_key(v, order):
    lv = v.lower()
    return order.index(lv) if lv in order else len(order)


def split_ladders(quality_vals, resolution_vals):
    """把模型的两个字段拆成「画质阶梯」与「尺寸阶梯」。

    各模型写法不统一（2026-10-18 实查）：
      Lib Image 2.5 Pro   quality=[low…max]        resolution=[1K,2K,4K]
      General image Pro   quality=[1K,2K,4K]       resolution=无
      Genesis F.3         quality=[auto,1k,2k,4k]  resolution=无
    规则：尺寸样（数字+K / 数字+P）进尺寸阶梯，其余进画质阶梯；
    尺寸优先取 resolution 字段，该字段没有尺寸样值时才回落到 quality 字段。
    """
    q_words = [v for v in quality_vals if not SIZE_RE.match(v)]
    q_sizes = [v for v in quality_vals if SIZE_RE.match(v)]
    r_sizes = [v for v in resolution_vals if SIZE_RE.match(v)]
    r_words = [v for v in resolution_vals if not SIZE_RE.match(v)]

    quality_field = "quality" if q_words else None
    quality_ladder = sorted(q_words, key=lambda v: _sort_key(v, QUALITY_ORDER))

    if r_sizes or r_words:
        size_field, size_ladder = "resolution", (r_sizes + r_words)
    elif q_sizes:
        size_field, size_ladder = "quality", q_sizes
    else:
        size_field, size_ladder = None, []
    size_ladder = sorted(size_ladder, key=lambda v: _sort_key(v, RES_ORDER))
    return quality_field, quality_ladder, size_field, size_ladder


def caps_of(model, force=False):
    """取单个模型的能力；名字或 key 都行。失败返回 {'error': ...}。"""
    cache = _load_cache()
    key = str(model).strip()
    hit = cache.get(key)
    if hit and not force and (time.time() - hit.get("_cached_at", 0) < TTL):
        return hit

    try:
        d = _run(["model", key])
    except Exception as e:
        return {"error": str(e), "model": key}

    schema = d.get("schema") or {}
    props = schema.get("properties") or {}
    settings = (schema.get("config") or {}).get("settings") or {}
    mode = props.get("modeType") or {}
    modes = {}
    for k, v in (mode.get("items") or {}).items():
        if isinstance(v, list) and len(v) >= 2:
            modes[k] = {"min": v[0], "max": v[1]}
        elif isinstance(v, dict):
            modes[k] = v

    if isinstance(settings, dict):
        flat = {m for v in settings.values() if isinstance(v, list) for m in v}
    elif isinstance(settings, list):
        flat = {str(x) for x in settings}
    else:
        flat = set()

    q_vals, r_vals = enum_values(props.get("quality")), enum_values(props.get("resolution"))
    q_field, q_ladder, s_field, s_ladder = split_ladders(q_vals, r_vals)

    # `libtv model` 偶尔把 modelName 回成 modelKey（如 lib-image-2.5-s）。
    # CLI 的 `-s model` 只认展示名 → 回查 supportModels 拿真名，避免下游传 key 失败。
    mkey = d.get("modelKey") or schema.get("modelKey") or key
    mname = d.get("modelName") or schema.get("modelName") or key
    if mname == mkey:
        try:
            kind = d.get("modality") or schema.get("modality") or ""
            for r in list_models(kind or "image"):
                if r["key"] == mkey and r["name"]:
                    mname = r["name"]
                    break
        except Exception:
            pass

    out = {
        "model": key,
        "modelKey": mkey,
        "modelName": mname,
        "modality": d.get("modality") or schema.get("modality"),
        "params": sorted(props.keys()),
        "quality": enum_values(props.get("quality")),
        "resolution": enum_values(props.get("resolution")),
        "quality_field": q_field,
        "quality_ladder": q_ladder,
        "size_field": s_field,
        "size_ladder": s_ladder,
        "ratio": enum_values(props.get("ratio")),
        "modeTypes": modes,
        "settings": sorted(flat),
        "duration": ({k: (props["duration"] or {}).get(k)
                      for k in ("min", "max", "step", "default")}
                     if isinstance(props.get("duration"), dict) else {}),
        "imageMax": ((props.get("modeType") or {}).get("mixed2videoConfig") or {}).get("imageMax"),
        "_cached_at": time.time(),
    }
    out["quality"].sort(key=lambda v: _sort_key(v, QUALITY_ORDER))
    out["resolution"].sort(key=lambda v: _sort_key(v, RES_ORDER))
    cache[key] = out
    _save_cache(cache)
    return out


def list_models(kind):
    d = _run(["model", "search", "-t", kind])
    out = []
    for m in d.get("matches") or []:
        out.append({"key": m.get("modelKey"), "name": m.get("modelName"),
                    "vip": m.get("vip"), "desc": m.get("description") or "",
                    "estimated": m.get("estimatedTime") or ""})
    return out


def match_value(value, allowed):
    """把用户/配置里的值对到枚举里的原始字符串（大小写、K/k、P/p 不敏感）。"""
    if not allowed:
        return None
    v = str(value).strip().lower()
    for a in allowed:
        if a.lower() == v:
            return a
    # 720p vs 720P vs 720
    for a in allowed:
        if a.lower().rstrip("p") == v.rstrip("p"):
            return a
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", choices=["image", "video"], help="列出该类型的可选模型")
    ap.add_argument("--caps", help="查单个模型能力（名字或 key）")
    ap.add_argument("--ask", help="给开工提问用：打印该模型的画质可选值与时长范围（紧凑 JSON）")
    ap.add_argument("--force", action="store_true", help="忽略缓存")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.ask:
        c = caps_of(a.ask, a.force)
        if "error" in c:
            print(json.dumps(c, ensure_ascii=False, indent=1))
            return 1
        print(json.dumps({
            "model": c["modelName"], "modelKey": c["modelKey"],
            "size_field": c["size_field"], "size_ladder": c["size_ladder"],
            "duration": c["duration"], "ratio": c["ratio"],
            "modeTypes": c["modeTypes"], "imageMax": c.get("imageMax"),
        }, ensure_ascii=False, indent=1))
        return 0

    if a.caps:
        c = caps_of(a.caps, a.force)
        print(json.dumps(c, ensure_ascii=False, indent=1))
        return 0 if "error" not in c else 1

    if a.list:
        rows = list_models(a.list)
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        print(f"{a.list} 模型 {len(rows)} 个：")
        for r in rows:
            c = caps_of(r["key"], a.force)
            q = "/".join(c.get("quality") or []) or "—"
            rs = "/".join(c.get("resolution") or []) or "—"
            vip = "会员" if r["vip"] else "通用"
            print(f"  {r['name']:<24} {r['key']:<26} [{vip}] quality={q} res={rs}")
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
