# -*- coding: utf-8 -*-
"""缩略图工作进程（stdin/stdout 一行一条 JSON）。

为什么常驻：手机端一屏资产图动辄 10~30 张，每张都 spawn 一次 Python 要 300ms 起，
常驻一个进程按需转换，首屏之后全部命中磁盘缓存。

请求：{"id": 1, "src": "C:\\...\\a.png", "out": "C:\\...\\abc.jpg", "w": 480, "q": 72}
回复：{"id": 1, "ok": true, "w": 480, "h": 271, "bytes": 32111, "ms": 210}
错误：{"id": 1, "ok": false, "error": "..."}
探活：{"op": "ping"} -> {"ok": true, "pong": true, "pid": 123}
"""
import json
import os
import sys
import time

try:
    from PIL import Image
except Exception as exc:  # pragma: no cover - 缺 Pillow 时直接告诉调用方
    sys.stdout.write(json.dumps({"ok": False, "fatal": "Pillow 不可用：%s" % exc}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    raise SystemExit(1)

# 图片很大时 Pillow 的炸弹保护会误伤，这里按实际需要放宽
Image.MAX_IMAGE_PIXELS = 400 * 1000 * 1000

RESAMPLE = getattr(Image, "Resampling", Image).BILINEAR


def clamp(value, low, high, fallback):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def flatten(image):
    """带透明通道的图铺白底（资产图基本都是白底稿），保证能存 JPEG。"""
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (255, 255, 255))
        canvas.paste(rgba, mask=rgba.split()[-1])
        return canvas
    return image.convert("RGB")


def convert(req):
    started = time.time()
    src = req.get("src") or ""
    out = req.get("out") or ""
    if not src or not out:
        raise ValueError("缺少 src 或 out")
    width = clamp(req.get("w"), 64, 2048, 480)
    quality = clamp(req.get("q"), 40, 95, 72)

    with Image.open(src) as image:
        image = flatten(image)
        if image.width > width:
            height = max(1, round(image.height * width / image.width))
            image = image.resize((width, height), RESAMPLE)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = out + ".tmp-%d" % os.getpid()
        image.save(tmp, "JPEG", quality=quality, optimize=False, progressive=True)
        os.replace(tmp, out)
        size = os.path.getsize(out)
        return {
            "ok": True,
            "w": image.width,
            "h": image.height,
            "bytes": size,
            "ms": int((time.time() - started) * 1000),
        }


def main():
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            sys.stdout.write(json.dumps({"ok": False, "error": "bad json: %s" % exc}, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if req.get("op") == "ping":
            body = {"ok": True, "pong": True, "pid": os.getpid()}
        else:
            try:
                body = convert(req)
            except Exception as exc:
                body = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
            body["id"] = req.get("id")
        sys.stdout.write(json.dumps(body, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
