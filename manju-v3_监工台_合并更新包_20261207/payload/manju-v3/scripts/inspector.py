#!/usr/bin/env python3
"""人物资产核查：机器预检 + 视觉核对清单 + 结果汇总。

只做「把该查什么摆出来、把结果记下来、把不过的挑出来」，不做自动判图。
视觉项由图看的人（或视觉模型）按清单逐项回答，`record` 写回。

用法：
  python -I -X utf8 scripts/inspector.py checklist --project "<项目>" --sid C002-2
  python -I -X utf8 scripts/inspector.py record    --project "<项目>" --sid C002-2 --item 开衩位置 --verdict fail --note "..."
  python -I -X utf8 scripts/inspector.py report    --project "<项目>"
  python -I -X utf8 scripts/inspector.py precheck  --project "<项目>" [--chars 名1,名2]

产出：
  _审查/核查/<sid>.md     检查表（机器预检结果 + 视觉项 + 应然原文）
  _审查/核查/<sid>.json   逐项结论
  _审查/核查报告.md        汇总
"""
import argparse
import io
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_tension as CT

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

# 视觉核对项：顺序即检查顺序，key 用于 record
VISUAL = [
    ("开衩位置", "开在哪一侧（画面左/右）、最高点到哪、是不是只有一处、三格是否同高同侧", ["开衩", "开叉"]),
    ("配饰位置", "choker／耳饰／套袖／发饰／腰饰是否都在该在的位置，有没有缺件或多出", ["choker", "套袖", "发圈", "耳饰", "耳垂", "珍珠", "腰饰", "戒指", "手镯"]),
    ("配饰大小", "宽度与比例是否与设定一致（如 choker 两指宽、红钻米粒大），有没有放大或缩小", ["两指宽", "方形切面", "米粒", "四爪", "镶"]),
    ("头发前后", "头发在前还是在后、长度到哪、有没有遮住该露的肩背或背带", ["头发", "发长", "发尾", "鬓", "碎发"]),
    ("特殊痕迹", "颈根压痕／伤口／疤／血迹的位置、新旧、范围是否与状态一致", ["压痕", "痕", "伤", "血"]),
    ("三面逻辑", "正面→侧面→背面的接缝、肩带、门襟、开衩能否接上；与画报是否同一套", ["背面", "肩带", "门襟", "接缝"]),
    ("有无多头", "颈托以上有没有头、脸、五官、头发、颈柱；三格都要看", [],
     "颈托以上不得出现头、脸、五官、头发、发髻、碎发与颈柱；三格都要看，一格有就不通过。"),
    ("全身肤色", "除颈托外，全身露出的皮肤是否同一自然肤色；有没有青灰、塑料、色块、断层", [],
     "颈托以下所有露出的皮肤是同一个自然肤色：有体温、有细微肤色差、骨点处略深；不得青灰、发白、塑料感、色块、断层；与画报和面部资产露出的皮肤同色同调。"),
    ("露肤与张力", "三格之间、与画报之间露出的面积与性张力是否同一档；有没有一格更露或更收", ["空着", "露", "裸", "敞"]),
    ("体型一致", "与首状态、参考图是否同一体型；有没有因为裸露或换装变壮、变瘦、变薄", ["体型", "头身", "腰臀", "高瘦", "曲线"],
     "与首状态和参考图同一体型：骨点、肩宽、腰线、腿长比例不变；裸露面积变大时不加肌肉量、不收薄，换厚衣时也不显壮。"),
    ("姿态符合状态", "站姿/悬停/倒地/奔跑是否与状态名和剧本一致；三格是否同一姿态", ["姿态", "离地", "悬空", "膝"],
     "姿态按状态名与剧本执行：写悬停就离地、写站姿就落地；三格是同一个姿态原地转身，不出现某格换姿势。"),
    ("定稿保留", "检查表 C 列出的每一项（新流程：身形档位、形制、标注件、剧情锚点；旧流程：可解关、正在失败、落点）是否在图里仍可见", [],
     "清单 / 定稿写明的形制、开口、扣件状态、布料受力、痕迹与明暗都在；中性姿态不能把衣服修回扣合、平整、无压痕。"),
    # 2026-12-06 P7：身形验收六项（待完成计划 P2 / 40 号第六节）。画报与无头三视图都查；正面格判前三项，侧面格判第四项
    ("体量", "正面格：胸段是不是整个正面最宽的一段、比胯宽", [],
     "胸段是正面最宽的一段，宽过胯。不通过的样子：整体缩小一圈，胸和胯一样宽或更窄。"),
    ("形状", "正面格与肖像：是不是一整团软的体积、一道连续的高光", [],
     "一整团软体积，高光是连续的一道。不通过的样子：两个硬球、两个分开的高光点、布像一层壳扣在身上。"),
    ("上缘", "侧面格与肖像：锁骨往下到胸的那段是不是凸的斜坡", [],
     "从锁骨往下是一段凸出来的斜坡。不通过的样子：锁骨下面先凹进去一块空当再鼓起来。"),
    ("侧面", "侧面格：胸的轮廓是不是上下两段弧线", [],
     "侧面轮廓是上下两段弧线接起来。不通过的样子：尖锥形，从一个点往外戳。"),
    ("腰胯", "正面格与背面格：腰往里收、胯往外出，前大腿略往前，整体连成 S", [],
     "腰往里收、胯往外出、前大腿略往前，侧面连成 S 线。不通过的样子：腰到胯是两根直线，上下一样宽。"),
    ("布料张力", "胸、腰、胯三处：布是不是被拉紧、有能数出来的受力痕", [],
     "布被身体拉紧，胸下、腰侧、胯骨处有能一条条数出来的受力痕。不通过的样子：读成宽松或刚好合身，布面平整没有拉痕。"),
]

SKIN_WORDS = ("面部与颈部", "同色同明度", "全身露出的皮肤", "颈托以下所有露出的部分都是活人的皮肤")
NO_HEAD_NEG = ("头部", "面部", "五官")


def jload(p, default=None):
    if not os.path.isfile(p):
        return default
    return json.load(io.open(p, encoding="utf-8"))


def pair_body(P, sid):
    d = jload(os.path.join(P, "01_总表", "配对.json"), {}) or {}
    cid = sid.split("-")[0]
    for b in ((d.get("chars") or {}).get(cid, {}) or {}).get("bodies", []):
        if b.get("state") == sid or b.get("prompt_state") == sid:
            return b
    return {}


def body_txt(P, sid):
    for name in (f"{sid}_三视图_4x3.txt", f"{sid}_多状态三视图_4x3.txt"):
        p = os.path.join(P, "_jobs", "assets", name)
        if os.path.isfile(p):
            return io.open(p, encoding="utf-8").read()
    return ""


def md_text(P, sid):
    p = os.path.join(P, "02_提示词", f"{sid}.md")
    return io.open(p, encoding="utf-8").read() if os.path.isfile(p) else ""


def sentences_about(text, kws, limit=4):
    """从「关键视觉特征」段里挑出含关键词的句子，作为应然引用。"""
    if not kws:
        return []
    sec = text
    m = re.search(r"##\s*关键视觉特征\s*\n(.*?)\n##", text, re.S)
    if m:
        sec = m.group(1)
    out = []
    for ln in re.split(r"[。\n]", sec):
        ln = ln.strip(" -—·")
        if ln and any(k in ln for k in kws):
            out.append(ln + "。")
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- 机器预检
def precheck_one(P, sid):
    b = pair_body(P, sid)
    txt = body_txt(P, sid)
    md = md_text(P, sid)
    items = []
    # 2026-12-06：复用状态（reuse_of）不单独出图，三件套查基准状态，这里不拦
    reuse = (b or {}).get("reuse_of") or ""
    if not reuse:
        try:
            import json as _j
            doc = _j.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
            for a in doc.get("assets") or []:
                for s in a.get("states") or []:
                    if s.get("sid") == sid:
                        reuse = s.get("reuse_of") or ""
        except Exception:  # noqa: BLE001
            pass
    if reuse:
        items.append({"name": "复用状态", "ok": True, "detail": f"复用 {reuse} 的资产图，不单独出图"})
        return items

    def add(name, ok, detail):
        items.append({"name": name, "ok": ok, "detail": detail})

    # 1 文件
    need = []
    for v in ("正面", "背面"):
        if ((b.get("wing") or {}).get("spread")):
            need.append(f"04_精修/{sid}_展翼_{v}.png")
    need.append(f"04_精修/{sid}_三视图.png")
    miss = [x for x in need if not os.path.isfile(os.path.join(P, x))]
    add("图件齐全", not miss, "缺 " + "、".join(miss) if miss else f"{len(need)} 张齐")

    if not txt:
        add("三视图提示词", False, f"缺 _jobs/assets/{sid}_三视图_4x3.txt 或 {sid}_多状态三视图_4x3.txt，先跑 asset_prompts")
        return items

    # 1-b 设计定稿与保留块：p3a/p3b 不能把已定结构复位
    derrs = CT.design_errs(P, sid)
    add("原文卡/清单" if CT.is_new(P, sid) else "设计定稿", not derrs,
        "通过" if not derrs else "；".join(derrs[:3]) + ("…" if len(derrs) > 3 else ""))
    expected = CT.preservation_block(P, sid)
    if expected:
        anchors = CT.expectation_lines(P, sid)
        missing = [x for x in anchors if x not in txt]
        add("定稿保留块", "【角色资产定稿保留】" in txt and not missing,
            "已进资产提示词" if "【角色资产定稿保留】" in txt and not missing
            else f"缺保留块或锚点 {missing[:2]}")

    # 2026-12-06：三视图改套 37 号固定模板以后，下面五条要按模板原文查；
    # 固定模板把服装结构整体交给画报参考图，开衩/背面本来就不在正文里写。
    fixed_tpl = "不用解剖学左右" in txt and "颈部截面" in txt

    # 2 开衩侧别与配对表一致
    slit = b.get("slit_screen", "") or ""
    if fixed_tpl:
        add("开衩声明", True, "固定模板：开衩由画报参考图决定，正文不写（37 号）")
    elif slit in ("无", "", None):
        # 没有配对表时不锁侧别：只要提示词自己交代了开衩的存在或不存在即可
        ok = ("开衩" in txt) or ("没有开衩" in txt) or ("无开衩" in txt)
        add("开衩声明", ok, "提示词已自行交代开衩（无配对表，不锁侧别）" if ok else "提示词未交代开衩，模型会自己加")
    else:
        ok = f"画面{slit}侧前侧缝" in txt
        add("开衩侧别", ok, f"设定画面{slit}侧 → 提示词" + ("一致" if ok else "不一致或缺失"))

    # 3 左右基准
    ok = ("不用解剖学左右" in txt) if fixed_tpl else ("一律指画面左右" in txt)
    add("左右基准", ok, "有画面基准句" if ok else "缺左右基准句，单侧件会翻边")

    # 4 无头
    ok_head = "头部不在画面内" in txt
    ok_neg = all(w in txt for w in NO_HEAD_NEG)
    add("无头约束", ok_head and ok_neg, ("正文与负面都有" if ok_head and ok_neg else
                                     ("正文有、负面缺" if ok_head else "正文缺「头部不在画面内」")))

    # 5 颈根收口（2026-12-06：固定模板用中性色颈托封口，实测用户判「这一版完美」，按模板原文查）
    if fixed_tpl:
        ok = "中性色颈托收口" in txt
        add("颈根收口", ok, "固定模板：中性色颈托封口（37 号）" if ok else "固定模板缺颈托封口句")
    else:
        ok = ("颈根以皮肤自然收口" in txt) or ("颈根处直接以皮肤收口" in txt) or ("立领直接立到画幅上边缘" in txt)
        add("颈根收口", ok, "有" if ok else "缺，颈根可能长出头、白色颈柱或假人封口")

    # 6 全身肤色
    hits = [w for w in SKIN_WORDS if w in txt]
    add("全身肤色", bool(hits), "命中：" + "、".join(hits) if hits else "缺「颈托以下同一肤色」类表述")

    # 7 同一套穿法
    ok = ("同一个角色的标准站姿的三个全身视图" in txt) if fixed_tpl else ("【同一套穿法】" in txt)
    add("三格同穿法", ok, "有" if ok else "缺，某格可能滑落或换穿法")

    # 8 背面正面陈述
    if fixed_tpl:
        ok = "参考图只校对服装结构与比例" in txt
        add("背面正面陈述", ok, "固定模板：背面结构整体照参考图画报，正文不复述（37 号）" if ok else "固定模板缺「参考图只校对」一句")
    else:
        ok = "背面只允许出现" in txt and ("皮肤" in txt or "只允许出现" in txt)
        add("背面正面陈述", ok, "有" if ok else "缺，" + "只写「空着」会长出交叉带")

    # 9 配饰清单可核（把 md 里的配饰句带出来给人对照）
    deco = sentences_about(md, ["choker", "耳", "套袖", "发圈", "腰", "配饰"], limit=3)
    add("配饰清单", bool(deco), "；".join(deco) if deco else "md 里没写出配饰，无法核对")

    # 10 展翼图
    if ((b.get("wing") or {}).get("spread")):
        wf = os.path.join(P, "_jobs", "assets", f"{sid}_展翼_正面_21x9.txt")
        wb = os.path.join(P, "_jobs", "assets", f"{sid}_展翼_背面_21x9.txt")
        add("展翼提示词", os.path.isfile(wf) and os.path.isfile(wb),
            "正背两份齐" if os.path.isfile(wf) and os.path.isfile(wb) else "缺，跑 --wing both")

    return items


# ---------------------------------------------------------------- 命令
def cmd_precheck(a):
    P = os.path.abspath(a.project)
    assets = jload(os.path.join(P, "01_总表", "assets.json"), {"assets": []})
    names = {x.strip() for x in (a.chars or "").split(",") if x.strip()}
    rows = []
    for item in assets.get("assets", []):
        if item.get("type") != "char":
            continue
        if names and item.get("name") not in names:
            continue
        for st in item.get("states", []):
            sid = st.get("sid")
            if not sid:
                continue
            rows.append((sid, st.get("label", ""), precheck_one(P, sid)))

    print(f"\n机器预检：{len(rows)} 个状态\n")
    bad = 0
    for sid, label, items in rows:
        fails = [i for i in items if not i["ok"]]
        head = "✓" if not fails else "✗"
        print(f"  {head} {sid} {label}")
        for i in fails:
            print(f"      ✗ {i['name']}：{i['detail']}")
            bad += 1
    print(f"\n共 {bad} 项不通过\n")
    sys.exit(1 if bad else 0)


def cmd_checklist(a):
    P = os.path.abspath(a.project)
    sid = a.sid
    b = pair_body(P, sid)
    md = md_text(P, sid)
    items = precheck_one(P, sid)

    out_dir = os.path.join(P, "_审查", "核查")
    os.makedirs(out_dir, exist_ok=True)
    lines = [f"# {sid} 核查表", "",
             f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}",
             f"- 装造：{b.get('id', '?')} {b.get('label', '')}",
             f"- 开衩：{b.get('slit_screen', '无')}｜展翼：{'有' if (b.get('wing') or {}).get('spread') else '无'}",
             "", "## A 机器预检", "", "| 项 | 结果 | 说明 |", "|---|---|---|"]
    for i in items:
        lines.append(f"| {i['name']} | {'✓' if i['ok'] else '✗'} | {i['detail']} |")

    lines += ["", "## B 视觉核对", "", "逐项看图，把结论写回：`inspector.py record --sid %s --item <项> --verdict pass|fail --note \"...\"`" % sid, ""]
    for idx, item in enumerate(VISUAL, 1):
        name, how, kws = item[0], item[1], item[2]
        fixed = item[3] if len(item) > 3 else ""
        expect = sentences_about(md, kws, limit=3)
        lines.append(f"### B{idx} {name}")
        lines.append(f"- 怎么查：{how}")
        if fixed:
            lines.append(f"- 标准：{fixed}")
        if name == "开衩位置":
            slit = b.get("slit_screen", "无")
            if slit in ("无", "", None):
                lines.append("- 设定：这套**没有开衩**，裙摆/裤腿应为完整一片")
            else:
                lines.append(f"- 设定：画面**{slit}**侧前侧缝，最高点{b.get('slit_high', '大腿根部')}，只有一处")
        if expect:
            lines.append("- 设定原文：")
            for e in expect:
                lines.append(f"  - {e}")
        elif name != "开衩位置" and not fixed:
            lines.append("- 设定原文：（本状态 md 未写，按剧本与画报判）")
        lines.append("")

    expect = CT.expectation_lines(P, sid)
    new = CT.is_new(P, sid)
    lines += ["", "## C 清单逐项核对" if new else "## C 定稿锚点逐项核对", "",
              ("逐项看图，确认清单里的身形档位、形制、标注件、剧情锚点都画出来了；" if new
               else "逐项看图，确认锚点在指定视图里可见、失败仍在进行；")
              + "用 `record` 写回，项名照抄下面的序号。", ""]
    if expect:
        for i, item in enumerate(expect, 1):
            lines.append(f"### C{i} {item}")
            lines.append(f"- 写回：`inspector.py record --sid {sid} --item \"C{i} {'清单项' if new else '定稿锚点'}\" --verdict pass|fail --note \"...\"`")
            lines.append("")
    else:
        lines += ["本状态清单没有可核对项，或设计定稿为 B 节跳过。" if new else "本状态设计定稿为 B 节跳过，或尚无定稿锚点。", ""]
    derrs = CT.design_errs(P, sid)
    if derrs:
        lines += ["### 原文卡/清单门禁未过" if new else "### 设计定稿未过", ""] + [f"- {e}" for e in derrs] + [""]

    fp = os.path.join(out_dir, f"{sid}.md")
    io.open(fp, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    print(f"✓ {os.path.relpath(fp, P)}")
    fails = [i for i in items if not i["ok"]]
    if fails:
        print(f"  预检 {len(fails)} 项不通过：" + "、".join(i["name"] for i in fails))


def cmd_record(a):
    P = os.path.abspath(a.project)
    out_dir = os.path.join(P, "02_提示词", "_核查") if False else os.path.join(P, "_审查", "核查")
    os.makedirs(out_dir, exist_ok=True)
    fp = os.path.join(out_dir, f"{a.sid}.json")
    d = jload(fp, {"sid": a.sid, "items": {}}) or {"sid": a.sid, "items": {}}
    d["items"][a.item] = {"verdict": a.verdict, "note": a.note or ""}
    d["checked_at"] = f"{datetime.now():%Y-%m-%d %H:%M}"
    io.open(fp, "w", encoding="utf-8", newline="\n").write(
        json.dumps(d, ensure_ascii=False, indent=1))
    ok = sum(1 for v in d["items"].values() if v["verdict"] == "pass")
    bad = sum(1 for v in d["items"].values() if v["verdict"] == "fail")
    print(f"✓ {a.sid} · {a.item} → {a.verdict}（当前 {ok} pass / {bad} fail）")


def cmd_report(a):
    P = os.path.abspath(a.project)
    d = os.path.join(P, "_审查", "核查")
    files = sorted(f for f in os.listdir(d) if f.endswith(".json")) if os.path.isdir(d) else []
    lines = ["# 人物资产核查报告", "", f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}", ""]
    if not files:
        lines.append("尚无核查记录。先跑 `inspector.py checklist` 出表，看图后 `record` 写回。")
    else:
        lines += ["| 状态 | pass | fail | 未查 | 失败项 |", "|---|---|---|---|---|"]
        for f in files:
            x = jload(os.path.join(d, f), {})
            items = x.get("items") or {}
            ok = sum(1 for v in items.values() if v["verdict"] == "pass")
            bad = [k for k, v in items.items() if v["verdict"] == "fail"]
            unchecked = len(VISUAL) - len(items)
            lines.append(f"| {x.get('sid', f)} | {ok} | {len(bad)} | {max(0, unchecked)} | {'、'.join(bad) or '—'} |")
    fp = os.path.join(P, "_审查", "核查报告.md")
    io.open(fp, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    print(f"✓ {os.path.relpath(fp, P)}")


def cmd_handoff(a):
    """交付交接：每个状态采用哪一版、剩什么瑕疵、有没有卡审未出图。"""
    P = os.path.abspath(a.project)
    pairs = jload(os.path.join(P, "01_总表", "配对.json"), {}) or {}
    chk_dir = os.path.join(P, "_审查", "核查")
    rows = []
    for cid, c in (pairs.get("chars") or {}).items():
        for b in c.get("bodies", []):
            sid = b.get("state") or b.get("prompt_state")
            if not sid:
                continue
            fp = b.get("file") or f"04_精修/{sid}_三视图.png"
            have = os.path.isfile(os.path.join(P, fp))
            chk = jload(os.path.join(chk_dir, f"{sid}.json"), {}) or {}
            fails = [f"{k}：{v.get('note','')}" for k, v in (chk.get("items") or {}).items() if v.get("verdict") == "fail"]
            m = re.search(r"_重出(\d+)", os.path.basename(fp))
            ver = b.get("primary_version") or (int(m.group(1)) + 1 if m else 1)
            note = []
            if b.get("blocked_by_review"):
                note.append("卡审未出图：" + b["blocked_by_review"])
            if not have:
                continue
            if b.get("note"):
                note.append(b["note"])
            rows.append({"cid": cid, "name": c.get("name", ""), "sid": sid, "file": fp,
                         "ver": ver, "fails": fails, "note": "；".join(note)})
    lines = ["# 角色资产交付交接", "",
             f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}",
             f"- 项目：`{P}`",
             "- 用途：交给监工台与后续分镜。采用版以本表为准，未列出的版本只作对比，不要用。",
             "", "| 角色 | 状态 | 采用文件 | 版本 | 剩余瑕疵 | 备注 |", "|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['name']} | {r['sid']} | `{r['file']}` | 第 {r['ver']} 版 | "
                     f"{'；'.join(r['fails']) or '—'} | {r['note'] or '—'} |")
    missing = [r for r in rows if not os.path.isfile(os.path.join(P, r["file"]))]
    bad = [r for r in rows if r["fails"] or r["note"]]
    lines += ["", f"## 需要下游注意的 {len(bad)} 项（共 {len(rows)} 个已出图状态）", ""]
    if bad:
        for r in bad:
            seg = "；".join(x for x in ["；".join(r["fails"]), r["note"]] if x)
            lines.append(f"- **{r['sid']}**：{seg}")
    else:
        lines.append("全部达标，无遗留。")
    fp = os.path.join(P, "_审查", "交付交接.md")
    io.open(fp, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    print(f"✓ {os.path.relpath(fp, P)}（{len(rows)} 个状态，{len(bad)} 项需注意）")


def main():
    ap = argparse.ArgumentParser(description="人物资产核查")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("precheck"); p.add_argument("--project", required=True); p.add_argument("--chars")
    p.set_defaults(func=cmd_precheck)

    p = sub.add_parser("checklist"); p.add_argument("--project", required=True); p.add_argument("--sid", required=True)
    p.set_defaults(func=cmd_checklist)

    p = sub.add_parser("record")
    p.add_argument("--project", required=True); p.add_argument("--sid", required=True)
    p.add_argument("--item", required=True); p.add_argument("--verdict", required=True, choices=["pass", "fail", "na"])
    p.add_argument("--note")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("handoff"); p.add_argument("--project", required=True)
    p.set_defaults(func=cmd_handoff)
    p = sub.add_parser("report"); p.add_argument("--project", required=True)
    p.set_defaults(func=cmd_report)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
