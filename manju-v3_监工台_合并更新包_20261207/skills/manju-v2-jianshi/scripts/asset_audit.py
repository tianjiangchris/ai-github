# -*- coding: utf-8 -*-
"""资产图审核轮：列出未审图、生成审核批次、提交审核结果、维护审核状态。

用法（在任意会话里跑）：
  python asset_audit.py --project "<项目路径>" --build-batches "<目录>" --size 8
  python asset_audit.py --project "<项目路径>" --new --limit 12 --json-out <文件>
  python asset_audit.py --project "<项目路径>" --commit --input <审核结果.json>
  python asset_audit.py --project "<项目路径>" --init-state
  python asset_audit.py --project "<项目路径>" --status

审核结果 JSON 结构：
  {"issues":[{"sid","phase","level","issue","evidence","fix_hint","confidence"}],
   "checked_images":[<本次看过的图片绝对路径>]}

等级/阶段口径（2026-12-04 对齐 v3）：`_审查/出图问题.json` 是 v3 `review.py img-note` 建的账本，
写进清单时 level 一律落成 v3 的「重/轻」，phase 落成 v3 阶段码（p2/p3a/p3b/p3g/p2b/p4s）。
监工内部 P0/P1/P2 只作定位码（可选传 "--level P0"，会映射成「重」并另存 `p` 字段）。

注意：本脚本只读图片/提示词/作业，只写 _审查/出图问题.json、_审查/审核状态.json。
不重出图、不改提示词、不改作业。
"""
import os, io, json, argparse, datetime, re

PHASES = ("03_设定图", "04_精修", "05_多状态")
IMPORT_EXT = (".png", ".jpg", ".jpeg", ".webp")
STATE_REL = os.path.join("_审查", "审核状态.json")
ISSUES_REL = os.path.join("_审查", "出图问题.json")
# 等级口径对齐 v3（2026-12-04）：`_审查/出图问题.json` 是 v3 `review.py img-note` 建的账本，
# 等级只有「重/轻」（v3 `img-report` 的「程度」列直接打印这两个字，全在制项目实测也是这两个字）。
# 监工旧口径 P0/P1/P2 保留作定位码（写进 `p` 字段），落进清单时一律换成 v3 等级：
# 流程层违规（P0 断点 / P1 参数错 / P2 提示词冲突）都算「重」。
V3_LEVELS = {"重": 0, "轻": 1}
LEVEL_MAP = {"P0": "重", "P1": "重", "P2": "重", "重": "重", "轻": "轻"}
# 目录名 → v3 阶段码（p2 / p3a / p3b），写进清单时用阶段码，与 v3 img-note 同口径。
PHASE_TOKEN = {"03_设定图": "p2", "04_精修": "p3a", "05_多状态": "p3b"}
TOKEN2DIR = {v: k for k, v in PHASE_TOKEN.items()}


def norm_phase(x):
    """阶段名归一成 v3 阶段码：03_设定图/04_精修/05_多状态 与 p2/p3a/p3b 都认。"""
    x = str(x or "").strip()
    if x in PHASE_TOKEN:
        return PHASE_TOKEN[x]
    if x in TOKEN2DIR:
        return x
    return x


EXPECT = {
    # 2026-12-07 对齐 v3 现版（45 号分级 / 43-44 号面部模板 / 37 号三视图 / 20 号合图上下拼）：
    # 画报正文不再由子任务写，由 v3 assemble_poster.py 按 40 号骨架从原文卡+清单拼；
    # 监工只判「结构/件数/画幅/路由」这些客观项，版式措辞、面部占比、素不素以 v3 模板与门禁为准。
    ("03_设定图", "C"): "角色设定画报（p2 设计稿）：横版 16:9、浅灰白底；四个元素——左上角色名、左侧约三分之一大幅半身肖像、右侧正/侧/背三视图全身（等距横排、脚底同线）。无拼音、无短句、无色卡、无细节格、无底部小图、无分格线。旧版多格/色卡/底部小图不算错。检查：同一人、同一套造型；服装配色、发型、面部锚点、配饰与提示词一致；count=1（2026-12-06 起画报只出一张）。",
    ("03_设定图", "P"): "道具设定图：横版16:9 电影感静物，单张、物件完整居中；无文字/水印；形制与剧本/总表一致。",
    ("03_设定图", "S"): "场景设定图（p2 首状态基准机位／p2b 补充机位）：p2 基准 16:9（Image 2.6 Pro、防脏段），p2b 补充机位与斜俯 21:9（Seedream 5.5 直出终稿，2026-12-06 起）；单张空间照、无人物（剧本要求除外）；透视/家具/光源/时段与提示词一致。",
    ("04_精修", "C"): "角色两段式资产图（首状态 p3a / 完全换装 p3x）：① 面部 21:9 三格（正脸 / 90°侧脸 / 背后；43/44 号整份模板原样取用，监工不逐字判模板句，只判三格结构与同一人；2026-12-06 起大头穿衣、不再裸肩）；② 无头全身三视图 4:3（37 号固定模板、纯白底、一个朝向、无人台）；③ 资产合图＝上头部三格＋下全身三视图竖拼（2026-12-07 起；旧横版 5990×2445 属历史产物不算错）。检查：三件同一个人、同一套装造；合图是否由这两张拼成（不是另出剧情单图）；16:9 剧情单图不是本阶段形态。",
    ("04_精修", "P"): "道具精修图：单张、无文字，形制继承 -1。",
    ("04_精修", "S"): "场景精修图：单张、无文字。",
    ("05_多状态", "C"): "角色多状态资产图（两段式）：默认 B＝无头全身三视图 4:3（纯白底、一个朝向、无人台、只取这一套装扮）＋资产合图（头部三格可复用该装造基准状态 F ＋ B，上下拼）；head_only 状态（只改脸/头发）按两件套：21:9 头部三格＋合图；reuse_of 状态按映射复用，不单独出图。检查：脸是否与基准状态同一人（复用 F 时）；服装/发型是否换成本状态描述（把 -1 的服装带过来算错）；状态痕迹是否落地；16:9 剧情单图不是本阶段形态。",
    ("05_多状态", "P"): "道具状态图：单张，形制继承 -1，只改状态；无文字/水印。",
    ("05_多状态", "S"): "场景状态图（p3b 后续状态终稿）：单张空间照、Seedream 5.5 / 2K / 21:9（2026-12-06 起，不再走 Image 与 p3g）；参考图1＝该空间 p3g 清理母版；只改状态（时段/损毁等），固定结构不变；无人物（除非剧本要求）。",
}
# 45 号轻资产档（龙套/群演）：只出清理画报/群像，没有三视图/合图/面部三格
EXPECT_LIGHT = ("龙套/群演清理版（45 号 2.3/2.4）：龙套＝单张清理画报（原画报→Seedream 5.5 / 2K / 16:9，"
                "只留这一张）；群演＝单张清理群像（群像画报 21:9 → Seedream 5.5 / 3K / 21:9）。"
                "本档不出三视图、不出合图、不出面部三格。检查：是清理版而不是另出一张新设计；"
                "人物/服装/配色/背景/光线与参考图一致；群像里没有两张脸一样（服装可以一样）。")
JOB_FILES = {"03_设定图": ("p2.json", "p2x.json", "trial_p2.json"),
             "04_精修": ("p3a.json", "p3x.json", "light.json", "trial_p3a.json"),
             "05_多状态": ("p3b.json", "p3c.json", "trial_p3b.json")}
LIGHT_TIERS = ("龙套", "群演")


def asset_table(project):
    """v3 资产总表 01_总表/assets.json 的角色档位。"""
    d = read_json(os.path.join(project, "01_总表", "assets.json"), {})
    return [a for a in ((d or {}).get("assets") or []) if isinstance(a, dict)]


def tier_of(project, sid, table=None):
    table = table if table is not None else asset_table(project)
    cid = str(sid).split("-")[0]
    for a in table:
        if str(a.get("id") or "") == cid:
            return str(a.get("tier") or "").strip()
    return ""


def expected_for(project, phase, stem, table=None):
    """按阶段 / 档位 / 文件名给审图期望。45 号轻资产与 p2x/p3x 产物都落 03/04，需要分档。"""
    if stem.startswith("_原画报_"):
        return "原画报（龙套/群演临时件）：清理版的参考图，清理完成并 purge 后删；不判规格、不进视频。"
    base, _, suffix = stem.partition("_")
    if suffix.isdigit():
        return "count=2 旧产物（2026-12-06 用户令画报只出一张，count=1）：只作历史留档，不判规格；确认视频节点没挂它。"
    tier = tier_of(project, base or stem, table)
    if phase == "04_精修" and suffix in ("画报资产", "群像资产"):
        return EXPECT_LIGHT
    if phase == "04_精修" and base and base[0] == "C" and tier in LIGHT_TIERS:
        return EXPECT_LIGHT
    txt = EXPECT.get((phase, (base or "?")[0]), "")
    if (phase, (base or "?")[0]) == ("03_设定图", "C") and tier in LIGHT_TIERS:
        return "龙套/群演不在 03_设定图 出画报（45 号：原画报与清理版都落 04_精修）；这里出现即流程落位不对。"
    if (phase, (base or "?")[0]) == ("04_精修", "C"):
        if tier == "配角":
            txt += " 配角档（45 号 2.2）：画报 medium/2K/16:9（每角色只一张，换装不出新画报）；首图大头 3K/21:9；全身三视图 2K/4:3；合图上半固定用首图大头，换装后发型对不上属已接受代价。"
        else:
            txt = txt + " 主角及主要配角档（45 号 2.1）：画报 high/2K/16:9，完全换装出新画报（p2x）再出 p3x 两参考两段式，全套保留。"
    return txt


def read_json(path, default):
    try:
        # utf-8-sig：兼容带 BOM 的 JSON（PowerShell `Set-Content -Encoding UTF8` 会写 BOM；
        # 2026-12-04 实测带 BOM 时旧写法静默返回 default，审核结果整批丢失）
        return json.load(io.open(path, encoding="utf-8-sig"))
    except Exception:
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, indent=1))


def load_jobs(project, phase):
    jobs = {}
    for name in JOB_FILES.get(phase, ()):
        data = read_json(os.path.join(project, "_jobs", name), {})
        for job in data.get("jobs") or []:
            out = (job.get("out") or "").replace("\\", "/")
            if out:
                jobs[out] = job
    return jobs


def load_table(project):
    rows = {}
    path = os.path.join(project, "01_总表", "资产总表.md")
    if not os.path.isfile(path):
        return rows
    try:
        for line in io.open(path, encoding="utf-8"):
            m = re.match(r"^\|\s*([A-Z]\d{3}-\d+)\s*\|", line)
            if m:
                rows[m.group(1)] = line.strip()
    except Exception:
        pass
    return rows


def ref_for(project, phase, sid):
    asset = sid.split("-")[0]
    if phase == "04_精修":
        # 完全换装状态（p3x）以新画报为参考；其余状态以该角色首状态画报/基准合图为参考
        for rel, cand in (("03_设定图", sid + ".png"), ("03_设定图", asset + "-1.png"),
                          ("04_精修", asset + "-1_资产合图.png")):
            p = os.path.join(project, rel, cand)
            if os.path.isfile(p):
                return p
        return ""
    if phase == "05_多状态":
        for rel, cand in (("04_精修", asset + "-1_资产合图.png"), ("04_精修", asset + "-1.png"),
                          ("03_设定图", asset + "-1.png")):
            p = os.path.join(project, rel, cand)
            if os.path.isfile(p):
                return p
    return ""


def scan(project):
    table = load_table(project)
    assets = asset_table(project)
    items = []
    for phase in PHASES:
        folder = os.path.join(project, phase)
        if not os.path.isdir(folder):
            continue
        jobs = load_jobs(project, phase)
        for name in sorted(os.listdir(folder)):
            if not name.lower().endswith(IMPORT_EXT):
                continue
            stem = os.path.splitext(name)[0]
            sid = stem
            image = os.path.join(folder, name)
            rel = phase + "/" + name
            job = jobs.get(rel, {})
            items.append({
                "sid": sid,
                "type": sid[0] if sid else "?",
                "tier": tier_of(project, stem.partition("_")[0] or stem, assets),
                "phase": phase,
                "phase_token": PHASE_TOKEN.get(phase, phase),
                "image": image,
                "rel": rel,
                "mtime": int(os.path.getmtime(image)),
                "size": os.path.getsize(image),
                "prompt": os.path.join(project, "02_提示词", sid + ".md"),
                "job_prompt": (job.get("prompt") or ""),
                "table_row": table.get(sid, ""),
                "expected": expected_for(project, phase, stem, assets),
                "ref_image": ref_for(project, phase, stem.partition("_")[0] or stem),
            })
    return items


def load_state(project):
    state = read_json(os.path.join(project, STATE_REL), {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("schema", "manju-asset-audit/1")
    state.setdefault("images", {})
    return state


def is_audited(state, item):
    rec = state["images"].get(item["rel"])
    return bool(rec and rec.get("mtime") == item["mtime"] and rec.get("size") == item["size"])


def now_text():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--build-batches")
    ap.add_argument("--size", type=int, default=8)
    ap.add_argument("--new", action="store_true")
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--json-out")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--input")
    ap.add_argument("--init-state", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    project = os.path.abspath(args.project)
    state = load_state(project)
    items = scan(project)

    if args.status:
        audited = sum(1 for it in items if is_audited(state, it))
        issues = read_json(os.path.join(project, ISSUES_REL), [])
        print(json.dumps({
            "project": project, "images": len(items), "audited": audited,
            "pending": len(items) - audited, "issues": len(issues) if isinstance(issues, list) else -1,
            "updated_at": state.get("updated_at", ""),
        }, ensure_ascii=False, indent=1))
        return

    if args.init_state:
        for it in items:
            state["images"][it["rel"]] = {"mtime": it["mtime"], "size": it["size"], "audited_at": now_text()}
        state["updated_at"] = now_text()
        write_json(os.path.join(project, STATE_REL), state)
        print("marked audited:", len(items))
        return

    if args.build_batches:
        outdir = os.path.abspath(args.build_batches)
        os.makedirs(outdir, exist_ok=True)
        pending = [it for it in items if not is_audited(state, it)]
        batches = []
        for n in range(0, len(pending), max(1, args.size)):
            chunk = pending[n:n + max(1, args.size)]
            bid = "v2-%02d" % (len(batches) + 1)
            payload = {"batch": bid, "project": project, "items": chunk}
            path = os.path.join(outdir, bid + ".json")
            write_json(path, payload)
            batches.append({"id": bid, "file": path, "count": len(chunk), "sids": [x["sid"] for x in chunk]})
        write_json(os.path.join(outdir, "manifest.json"), batches)
        print(json.dumps({"pending": len(pending), "batches": batches}, ensure_ascii=False, indent=1))
        return

    if args.new:
        pending = [it for it in items if not is_audited(state, it)]
        take = pending[:max(0, args.limit)]
        payload = {"project": project, "total": len(items), "pending": len(pending),
                   "returned": len(take), "remaining": len(pending) - len(take), "items": take}
        if args.json_out:
            write_json(args.json_out, payload)
            print("wrote", args.json_out, "items:", len(take), "remaining:", payload["remaining"])
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=1))
        return

    if args.commit:
        if not args.input:
            raise SystemExit("--commit 需要 --input")
        result = read_json(args.input, {})
        if isinstance(result, list):
            result = {"issues": result}
        rows = result.get("issues") or []
        path = os.path.join(project, ISSUES_REL)
        existing = read_json(path, [])
        if not isinstance(existing, list):
            existing = []
        seen = {(x.get("sid"), norm_phase(x.get("phase")), LEVEL_MAP.get(str(x.get("level") or "").strip().upper()) or str(x.get("level") or ""),
                 str(x.get("issue"))[:40]) for x in existing if isinstance(x, dict)}
        added = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_level = str(row.get("level") or "重").strip()
            code = raw_level.upper() if raw_level.upper() in ("P0", "P1", "P2") else ""
            level = LEVEL_MAP.get(raw_level) or LEVEL_MAP.get(raw_level.upper()) or "重"
            rec = {
                "sid": str(row.get("sid") or "").strip(),
                # 写 v3 阶段码（p2/p3a/p3b），与 v3 `review.py img-note` 同口径
                "phase": norm_phase(row.get("phase")),
                "level": level,
                "issue": str(row.get("issue") or "").strip(),
                "evidence": str(row.get("evidence") or "").strip(),
                "fix_hint": str(row.get("fix_hint") or "").strip(),
                "confidence": str(row.get("confidence") or "medium").strip().lower(),
            }
            if code:
                rec["p"] = code
            if not rec["sid"] or not rec["issue"]:
                continue
            key = (rec["sid"], rec["phase"], rec["level"], rec["issue"][:40])
            if key in seen:
                continue
            seen.add(key)
            existing.append(rec)
            added += 1
        existing.sort(key=lambda x: (V3_LEVELS.get(LEVEL_MAP.get(str(x.get("level") or "").strip().upper()) or str(x.get("level") or ""), 9),
                                     str(x.get("p") or ""), str(x.get("phase")), str(x.get("sid"))))
        write_json(path, existing)
        marked = 0
        by_abs = {os.path.abspath(it["image"]): it for it in items}
        for image in result.get("checked_images") or []:
            it = by_abs.get(os.path.abspath(str(image)))
            if not it:
                continue
            state["images"][it["rel"]] = {"mtime": it["mtime"], "size": it["size"], "audited_at": now_text()}
            marked += 1
        # 兜底：结果里只给了 sid/phase 的情况（phase 写目录名或阶段码都认）
        if not marked:
            keys = {(str(row.get("sid")), norm_phase(row.get("phase"))) for row in rows if isinstance(row, dict)}
            for it in items:
                if (it["sid"], it.get("phase_token") or it["phase"]) in keys:
                    state["images"][it["rel"]] = {"mtime": it["mtime"], "size": it["size"], "audited_at": now_text()}
                    marked += 1
        state["updated_at"] = now_text()
        write_json(os.path.join(project, STATE_REL), state)
        print(json.dumps({"added_issues": added, "marked_audited": marked,
                          "total_issues": len(existing), "issues_file": path}, ensure_ascii=False, indent=1))
        return

    ap.print_help()


if __name__ == "__main__":
    main()
