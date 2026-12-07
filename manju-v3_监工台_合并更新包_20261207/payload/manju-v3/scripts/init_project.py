#!/usr/bin/env python3
"""建项目目录 + 落盘剧本 + 写开工五问的答案。

用法：
  python init_project.py --root "D:/漫剧项目" --title "剧名" --script "剧本.docx|.txt|.md" \
      --style real|3d --aspect 9:16|16:9 --video-resolution 720p|1080p \
      [--pack-mode 20-30|10-15] [--tier-mode premium|standard|downmarket] [--video-model "Seedance 2.5"] [--video-sound on|off] [--video-count 1]

产出：<root>/<剧名>/
  _config.json        开工五问 + 写死的模型
  00_剧本.txt         剧本纯文本（后续所有「原文出处」都对照这一份）
  01_总表/  02_提示词/  03_设定图/  04_精修/  05_多状态/  06_分镜/  _jobs/
"""
import argparse, hashlib, io, json, os, re, shutil, subprocess, sys, zipfile
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")

MODELS = {
    # 2026-12-06 P7：画报定 Lib Image 2.6 Pro、一次两张（40 号参数节）；非画报作业在 build_jobs 里强制单张
    "t2i":    {"model": "lib-image-2.6-s", "name": "Lib Image 2.6 Pro",
               "params": {"quality": "high", "resolution": "2K", "ratio": "16:9", "count": 1}},
    "refine": {"model": "doubao-seedream-5-0-pro", "name": "Seedream 5.0 Pro",
               "params": {"quality": "2K", "ratio": "16:9", "count": 1}},
}
S = os.path.dirname(os.path.abspath(__file__))
DIRS = ["01_总表", "01_总表/设计", "02_提示词", "03_设定图", "04_精修", "05_多状态", "06_分镜", "_jobs"]


def video_caps(model):
    """实查视频模型的参数面；查不到就返回 None（不挡建项目，只跳过校验）。"""
    try:
        p = subprocess.run([sys.executable, "-I", os.path.join(S, "model_caps.py"), "--ask", model],
                           capture_output=True, text=True, encoding="utf-8")
        if p.returncode != 0:
            return None
        return json.loads(p.stdout)
    except Exception:
        return None


def pick(allowed, value):
    """把用户给的值对到模型枚举里的原始字符串（720p / 720P 都认）。"""
    for a in allowed or []:
        if str(a).lower() == str(value).strip().lower():
            return a
    for a in allowed or []:
        if str(a).lower().rstrip("p") == str(value).strip().lower().rstrip("p"):
            return a
    return None


def read_script(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        x = zipfile.ZipFile(path).read("word/document.xml").decode("utf8")
        paras = re.findall(r"<w:p\b[^>]*>.*?</w:p>", x, re.S)
        return "\n".join("".join(re.findall(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>", p)) for p in paras)
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return io.open(path, encoding=enc).read()
        except UnicodeDecodeError:
            continue
    sys.exit(f"读不出剧本编码：{path}")


def style_line(style, aspect):
    """流程⑤每个节点 prompt 首行的媒介句；用户可在 _config.json 里改"""
    frame = "9:16竖屏" if aspect == "9:16" else "16:9横屏"
    if style == "3d":
        return (frame + "。高精度三维写实渲染，人物与场景均为三维模型、按实景比例建模，"
                "皮肤次表面透光，毛发根根分明，织物有纤维纹理，金属与玉石反射真实；"
                "离线渲染的物理光照，光线在皮肤与布料上有真实的反弹与衰减；"
                "球面电影镜头，浅景深。")
    return frame + "，真人写实电影质感，球面电影定焦，胶片颗粒细腻，自然光无补光感。"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--theme", default="", help="题材名，如「仙侠、修真、古风」；缺省留空，由流程①判定后写入")
    ap.add_argument("--script", required=True)
    ap.add_argument("--style", required=True, choices=["real", "3d"])
    ap.add_argument("--aspect", required=True, choices=["9:16", "16:9"])
    ap.add_argument("--pack-mode", default="20-30", choices=["20-30", "10-15"],
                    help="装箱档：20-30=每组折算后 20–30s；10-15=每组折算后 10–15s")
    ap.add_argument("--tier-mode", default=None, choices=["premium", "standard", "downmarket"],
                    help="档位模式：premium=全剧卡前；standard=1–10 卡前、11 起卡后；downmarket=全剧卡后；缺省保留原值，新项目按 premium")
    ap.add_argument("--video-model", default="Seedance 2.5", help="视频模型展示名，缺省 Seedance 2.5")
    ap.add_argument("--video-resolution", required=True,
                    help="视频画质，必须取该模型实查枚举里的原串（如 480p / 720p / 1080p）")
    ap.add_argument("--video-sound", default="on", choices=["on", "off"], help="生成音频开关，缺省 on")
    ap.add_argument("--video-count", type=int, default=1, help="每组生成条数，缺省 1")
    ap.add_argument("--force", action="store_true", help="剧本换过时重新锁定（之后所有出处与核对都要重做）")
    a = ap.parse_args()

    caps = video_caps(a.video_model)
    if caps:
        ladder = caps.get("size_ladder") or []
        if ladder:
            res = pick(ladder, a.video_resolution)
            if not res:
                sys.exit(f"⛔ 「{a.video_model}」没有 {a.video_resolution} 这一档，可选：{' / '.join(ladder)}")
            a.video_resolution = res
        if not str(caps.get("modelKey") or ""):
            sys.exit(f"⛔ 查不到视频模型「{a.video_model}」")
    else:
        print(f"⚠ 没能实查「{a.video_model}」的参数面，按给定值写入，不做校验")

    proj = os.path.join(a.root, a.title)
    for d in DIRS:
        os.makedirs(os.path.join(proj, d), exist_ok=True)
    text = read_script(a.script)
    if len(text.strip()) < 200:
        sys.exit("剧本正文不足 200 字，疑似读取失败，停止")
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    cfg_path = os.path.join(proj, "_config.json")
    old = json.load(io.open(cfg_path, encoding="utf-8")) if os.path.exists(cfg_path) else {}
    if old.get("script_sha256") and old["script_sha256"] != sha and not a.force:
        sys.exit("⛔ 这个项目已经锁定了另一份剧本。换剧本会让总表出处、提示词、核对结论全部失效；"
                 "确定要换就加 --force，然后从流程①重做")
    io.open(os.path.join(proj, "00_剧本.txt"), "w", encoding="utf-8", newline="").write(text)
    shutil.copy2(a.script, os.path.join(proj, "00_剧本原件" + os.path.splitext(a.script)[1]))

    cfg = {"title": a.title, "style": a.style, "aspect": a.aspect,
           "asset_ratio": "16:9", "models": MODELS, "genre": None, "theme": a.theme or None,
           "storyboard_constraints": ["不设单集时长上限，严格按剧本完整拆镜；时长由后期剪辑处理"],
           "tier_mode": a.tier_mode or old.get("tier_mode") or "premium",
           "video": {"model": (caps or {}).get("modelKey") or a.video_model,
                     "name": (caps or {}).get("model") or a.video_model,
                     "resolution": a.video_resolution,
                     "ratio": a.aspect, "enableSound": a.video_sound,
                     "count": a.video_count, "modeType": "mixed2video",
                     "pack_mode": a.pack_mode,
                     "duration_policy": ("折算后逐组 20–30s" if a.pack_mode == "20-30"
                                         else "折算后逐组 10–15s") + "（分镜秒数×0.7）",
                     "style_line": style_line(a.style, a.aspect)},
           "stage": "init", "budget_images": None}
    if (old.get("video") or {}).get("style_line"):   # 用户改过的风格串不覆盖
        cfg["video"]["style_line"] = old["video"]["style_line"]
    # 重跑只更新三问与模型，保留进度类字段（题材、试跑名单、画布 ID、预算等）
    for k, v in old.items():
        if k not in ("title", "style", "aspect", "asset_ratio", "models", "video", "tier_mode"):
            cfg[k] = v
    if a.theme:                      # 重跑时显式给了题材才覆盖
        cfg["theme"] = a.theme
    cfg.pop("scene_cleanup", None)          # 2026-12-06 开关移除：老项目重跑时顺手清掉
    cfg.pop("allow_uncleaned_scene", None)
    cfg["script_sha256"] = sha
    json.dump(cfg, io.open(cfg_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(proj)
    print(f"剧本 {len(text)} 字；风格={a.style} 画幅={a.aspect}；"
          f"视频={cfg['video']['name']} {a.video_resolution} 声音={a.video_sound}；"
          "场景清理=首状态扩 21:9，必做")


if __name__ == "__main__":
    main()
