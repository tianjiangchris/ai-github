"""全剧视觉基调：审美基调词 + 全剧色板，写进 _config.json.look。

  python look.py set  --project $P --aesthetic 韩式审美 --colors "Black,White,Neutral Grey" --why "都市玄幻，3D"
  python look.py show --project $P
  python look.py list            # 列出词库「审美基调」表里能选的词

规则（11-25 用户定）：
- 审美基调每部剧一个，只能从 references/08_审美词库.md 第一节里选；英文取词库同一行
- 色板按剧定（英文颜色名，2–4 个）；Pale Pink 是肤色，固定追加，不用写，也去不掉
"""
import argparse, io, json, os, re, sys
sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")

REF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "references", "08_审美词库.md")
SKIN = "Pale Pink"


def aesthetics():
    text = io.open(REF, encoding="utf-8").read()
    sec = text.split("## 一、审美基调", 1)[1].split("\n## ", 1)[0].split("\n\n题材到", 1)[0]
    out = {}
    for line in sec.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] and cells[0] not in ("中文",) and not set(cells[0]) <= set("-: "):
            if re.search(r"[\u4e00-\u9fff]", cells[0]) and re.search(r"[A-Za-z]", cells[1]):
                out[cells[0]] = cells[1]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["set", "show", "list"])
    ap.add_argument("--project")
    ap.add_argument("--aesthetic")
    ap.add_argument("--colors", help="英文颜色名，逗号分隔，2–4 个；不含 Pale Pink（自动加）")
    ap.add_argument("--why", default="", help="选这个基调和色板的理由，写进配置给阶段报告用")
    a = ap.parse_args()
    table = aesthetics()
    if a.cmd == "list":
        for cn, en in table.items():
            print(f"{cn}\t{en}")
        return
    if not a.project:
        sys.exit("缺 --project")
    cp = os.path.join(a.project, "_config.json")
    cfg = json.load(io.open(cp, encoding="utf-8"))
    if a.cmd == "show":
        print(json.dumps(cfg.get("look"), ensure_ascii=False, indent=1))
        return
    if a.aesthetic not in table:
        sys.exit(f"⛔ 「{a.aesthetic}」不在词库审美基调表里，可选：{'、'.join(table)}")
    cols = [c.strip() for c in (a.colors or "").split(",") if c.strip() and c.strip().lower() != SKIN.lower()]
    if not 2 <= len(cols) <= 4:
        sys.exit("⛔ --colors 要 2–4 个英文颜色名（Pale Pink 自动加，不用写）")
    cfg["look"] = {"aesthetic": a.aesthetic, "aesthetic_en": table[a.aesthetic],
                   "colors": cols + [SKIN], "why": a.why}
    tmp = cp + ".tmp"
    json.dump(cfg, io.open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, cp)
    print(json.dumps(cfg["look"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
