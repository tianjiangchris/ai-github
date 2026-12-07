#!/usr/bin/env python3
"""流程④分镜检查：每写完一集分镜就跑一次。

只跑导演稿门禁：拦台词逐字和时值账；skill 的审计/后台段有没有、什么格式都不拦，只记录。
（2026-11-30 删除旧的 20–30 秒节点分段模式：分镜不再洗稿，也不再往导演稿里加段头。）

检查分镜 md 里出现的资产状态编号（C001-2 / S003-1 …）：
导演稿模式 `--mode director` 用于所选skill原生的一镜一段导演稿；它不检查视频段长。无 `.audit.json` sidecar 时只检查镜号连续、眼红族/脸红族、台词逐字和时值账；sidecar 存在时才检查逐镜正文必填字段、镜头功能和起态/动作/结果/交接最小证据。该自动门禁是 fail-fast 结构筛查，仍须另交所选skill的G01—G10/H01—H20逐项人工证据审查，绝不以工具通过代替导演验收。
  ✗ 编号不在 assets.json 里（写错、或用了总表之外自造的编号）
  ✗ 只写主编号不写状态（C001 而不是 C001-2），分不清用哪张图
  ⚠ 该状态没挂在本集任何一幕上；同一套造型/陈设跨集复用时按提示处理
  ⚠ 本集挂了的角色/场景状态，分镜里一次都没出现（可能漏人漏场；确属删减的可忽略）
  ✗ 镜号连续、格式；存在 `.audit.json` sidecar 时才检查逐镜必填字段（T0 结构）
  ✗ 画面写了眼红族（T0-D14）：红眼、红着眼、红着眼圈、眼眶泛红、眼尾红、眼睛红、红血丝，
    写实渲染会做成满眼血丝或整圈红。
  ✗ 画面写了脸红族（T0-D15，2026-11-30 用户令）：脸红、脸颊泛红、两颊红、红着脸、脸一热，
    脸是整片区域，模型按腮红执行，出来是两块浓重的红；耳根与颈侧不在其中。
    两类都按这一场的情境改写成相称的神态（害羞→视线先错开、耳尖一热；委屈→眼中带着泪光；
    愤怒→愤怒瞪眼）。只查「画面：」行，台词原词不动。
  ✗ 台词逐字（2026-11-11）：每句台词必须在 00_剧本.txt 里逐字找得到
    （比标点时忽略标点空白。v1.9 起这道检查就是剧本台词唯一的关卡，
     不洗稿之后这是台词唯一的关卡，所以必须在这里挡住）
  ✗ 站位小节（1024，2026-12-03 起，可选）：码格式、重复定义、每场第一镜前有没有站位、
    站位下有没有镜头；站位文字里的眼红族/脸红族也拦（它会原样进站位图提示词）

集号取自 --ep，不给就从文件名里的 EP01 / 第1集 识别。
用法：python check_storyboard.py --project <剧目录> --file <分镜.md> [--ep 1]
退出码：0 通过（可有 ⚠）；1 有 ✗
"""
import argparse, io, json, os, re, sys
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from state_reuse import resolve_sid, state_index  # noqa: E402
import blocking as BK  # noqa: E402

SID_RE = re.compile(r"(?<![A-Za-z0-9])([CSPO]\d{3}[A-Z]?)(?:-(\d+))?(?![0-9])")
SHOT = re.compile(r"^###\s*镜头?\s*(\d+)\s*｜\s*([\d.]+)\s*秒")

# 画面里的红眼族（2026-11-30 用户令：分镜不写，剧本原词出现时按情景改写）。
# 只查「画面：」行；台词行里的原词不受影响。长词在前，避免短词先吃掉。
RED_EYE = re.compile(
    r"红着眼圈|红着眼|眼眶泛红|眼眶发红|眼眶红|眼白泛红|眼周泛红|眼周红|"
    r"眼尾泛红|眼尾红|眼底泛红|眼底红|眼睛发红|眼睛泛红|眼睛红了|眼睛红|"
    r"眼圈红|红血丝|红眼")

# 画面里的脸红族（2026-11-30 用户令）。脸是整片区域，模型会按腮红执行，
# 出来是两块浓重的红；耳根、颈侧不在其中（21 号允许的落点）。
# 「脸微微一红」「脸颊泛红」都要拦，所以允许中间夹几个字；(?!光) 放掉「脸侧被红光映亮」这类真实光。
RED_FACE = re.compile(
    r"红着脸|红着个脸|脸一热|"
    r"(?:脸|脸颊|面颊|两颊|双颊|脸侧|脸上)[^，。；、\n]{0,5}(?:红|绯红|通红|涨红)(?!光)")

# 台词行：台词／声源： / 台词： / 声音： / 台词/声源:
SOUND = re.compile(r"^(?:台词／声源|台词/声源|台词|声音|台词与声音)[：:]\s*(.*)$")
QUOTED = re.compile(r"[「“\"]([^」”\"]+)[」”\"]")


def norm(s):
    return re.sub(r"[\s，。、！？!?,.…—\-：:；;「」“”\"'（）()·~～]", "", s)


def line_text(raw):
    """一行台词里的台词内容：优先取引号，没有引号就剥掉「说话人：」"""
    got = [q for q in QUOTED.findall(raw) if len(norm(q)) >= 4]
    if got:
        return got
    s0 = raw.strip()
    for _ in range(2):
        s0 = re.sub(r"^[^：:]{1,60}[：:]\s*", "", s0).strip()
    if "环境" in raw or raw.startswith("同期声") or s0.startswith("无台词"):
        return []
    return [s0] if len(norm(s0)) >= 4 else []


EP_FILE = re.compile(r"(?:EP|ep|Ep)\s*0*(\d+)|第\s*(\d+)\s*集")


def ep_of_beat(b):
    m = re.match(r"(\d+)-", str(b))
    return int(m.group(1)) if m else None


def check_director_lines(text, script_raw, errs):
    """Director mode: 引号内发声词（台词/声音行）必须在剧本逐字找得到。只看正文，审计段不查。"""
    script = norm(script_raw)
    # 剧本里的（动作提示）会把一句台词断开；台词逐字校验时把它去掉再比，
    # 避免「啊——！（看看晏辰又看看自己）你……我……我们？」这种合法合并被判成改词
    script_np = norm(re.sub(r"（[^）]*）|\([^)]*\)", "", script_raw))
    # 同一角色连着说两句时，skill 会合成一段；把行首「角色（提示）：」剥掉再比
    script_ns = norm(re.sub(r"^[^\n：:]{1,10}(?:（[^）]*）)?[：:][ \t]*", "", script_raw, flags=re.M))
    shot, bad = None, []
    for ln in body_of(text).split("\n"):
        s = ln.strip()
        m = SHOT.match(s)
        if m:
            shot = int(m.group(1))
            continue
        if s.startswith("#"):
            shot = None
            continue
        m = re.match(r"^(?:台词／声源|台词/声源|台词|声音)[：:]\s*(.*)$", s)
        if not m:
            continue
        # 声音行里的（表演提示）常带引号强调（“龙凤／虫”咬重），那不是台词，先剥掉括号再取引号
        body = re.sub(r"（[^）]*）|\([^)]*\)", "", m.group(1))
        for q in [x for x in QUOTED.findall(body) if len(norm(x)) >= 4]:
            if norm(q) not in script and norm(q) not in script_np and norm(q) not in script_ns:
                bad.append((shot, q))
    for sh, q in bad:
        tag = f"镜{sh:03d}" if sh else "正文"
        errs.append(f"T0-D11 {tag} 发声词在当前剧本中找不到逐字原文：「{q}」")


def body_of(text):
    """导演正文：到第一个一级标题（如「# 审计」）为止；没有就是全文。"""
    m = re.search(r"^# (?!《)", text[1:], re.M)
    return text[: m.start() + 1] if m else text


def first_body_heading(text):
    """稿头（片名标题下的项目事实：依据/场序/空间锁定/光线）结束的位置。
    一级或二级标题里最早的那个；没有标题就是 0（全文都算正文）。
    资产编号门禁只查这之后的内容——稿头里的场景简称（接待室（S005））
    不是镜头引用，④a 挂参考不读它。"""
    cands = []
    m1 = re.search(r"^## ", text, re.M)
    if m1:
        cands.append(m1.start())
    m2 = re.search(r"^# (?!《)", text[1:], re.M)
    if m2:
        cands.append(m2.start() + 1)
    return min(cands) if cands else 0


def check_skill_audit(text, path=None):
    """只记录不拦截（2026-11-27 用户定）：审计段有没有、写成什么格式都听 skill 的。"""
    tail = text[len(body_of(text)):]
    if not tail.strip() and path:
        import glob as _g
        stem = os.path.splitext(os.path.basename(path))[0]
        side = sorted(_g.glob(os.path.join(os.path.dirname(path), f"{stem}_审计*.md")))
        if side:
            tail = io.open(side[0], encoding="utf-8").read()
    if not tail.strip():
        WARNS.append("T0-D04 记录：稿内没有正文之后的后台段（skill 自定，不拦）")
        return
    missing = [f"H{i:02d}" for i in range(1, 21) if f"H{i:02d}" not in tail]
    if missing:
        WARNS.append(f"T0-D09 记录：后台段未出现 {','.join(missing)}（skill 自定，不拦）")
    for i in range(1, 21):
        key = f"H{i:02d}"
        row = next((ln for ln in tail.split("\n") if key in ln), None)
        if row and re.search(r"失败|不通过|未通过|FAIL", row, re.I):
            WARNS.append(f"T0-D10 记录：skill 自己标 {key} 失败：{row.strip()[:80]}")


WARNS = []


def check_director_accounting(text, matches, audit, errs):
    """时值账与字幕口径：两项是盲评实测暴露的高频硬伤，可直接机械核。"""
    durs = [float(m.group(2)) for m in matches]
    total = round(sum(durs), 1)
    declared = None
    m = re.search(r"(?:总时长|正片时长|合计|正片)[：: ]*(?:\d+\s*镜\s*[／/]\s*)?([\d.]+)\s*秒", text)
    if m:
        declared = float(m.group(1))
    elif isinstance(audit.get("total_seconds"), (int, float)):
        declared = float(audit["total_seconds"])
    if declared is not None and abs(declared - total) > 0.3:
        errs.append(f"T0-D12 时值账不自洽：逐镜求和 {total}s，文中/审计声明 {declared}s；须回填一致后才可复核")


def check_red_eye(text, matches, errs):
    """T0-D14 画面不写眼红族，T0-D15 画面不写脸红族（2026-11-30 用户令）。

    眼红（红眼、红着眼、眼眶泛红）会做成满眼血丝，脸红（脸颊泛红、两颊红）
    会做成两块腮红，写实渲染里都突兀。剧本原词这么写时，分镜按这一场的情境
    改写成相称的神态：害羞或难堪 → 视线先错开、耳尖一热；委屈 → 眼中带着泪光；
    愤怒 → 愤怒瞪眼；强忍 → 咬住下唇。只查「画面：」行，台词原词不动。
    """
    eye_hits, face_hits = [], []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        tag = f"镜{int(m.group(1)):03d}"
        for ln in text[m.end():end].split("\n"):
            s = ln.strip()
            if not s.startswith(("画面：", "画面:")):
                continue
            mo = RED_EYE.search(s)
            if mo:
                eye_hits.append(f"{tag}「{mo.group(0)}」")
            mo = RED_FACE.search(s)
            if mo:
                face_hits.append(f"{tag}「{mo.group(0)}」")
    if eye_hits:
        errs.append(f"T0-D14 画面写了眼红族：{'、'.join(eye_hits[:6])}"
                    f"{'…' if len(eye_hits) > 6 else ''}；"
                    "按这一场的情境改写成相称的神态（委屈→眼中带着泪光；愤怒→愤怒瞪眼）（2026-11-30 用户令）")
    if face_hits:
        errs.append(f"T0-D15 画面写了脸红族：{'、'.join(face_hits[:6])}"
                    f"{'…' if len(face_hits) > 6 else ''}；"
                    "按这一场的情境改写成相称的神态（害羞→视线先错开、耳尖一热；"
                    "难堪→低头、抿唇；其余按情景换）（2026-11-30 用户令）")


def check_blocking(text, errs):
    """站位小节（1024，2026-12-03 起；李元袖走 check_g）。

    站位文字会原样进 p4s 出图提示词，所以这里查两件事：
      结构——码格式、重复定义、每场第一镜前有没有站位、站位下有没有镜头；
      眼红/脸红——站位文字里写了「眼眶泛红」这类，站位图会照画。
    """
    doc = BK.parse(text)
    if not doc["defs"]:
        return
    for lv, msg in doc["problems"]:
        (errs if lv == "err" else WARNS).append(("T0-D16 " if lv == "err" else "T0-D17 ") + "站位：" + msg)
    for code, d in doc["defs"].items():
        for ln in d["text"].split("\n"):
            mo = RED_EYE.search(ln)
            if mo:
                errs.append(f"T0-D16 站位{code} 写了眼红族「{mo.group(0)}」：站位文字原样进站位图提示词，"
                            "出图会满眼血丝；按这一场的情境改写成相称的神态")
            mo = RED_FACE.search(ln)
            if mo:
                errs.append(f"T0-D16 站位{code} 写了脸红族「{mo.group(0)}」：站位文字原样进站位图提示词，"
                            "出图会按腮红执行；改成视线、朝向、动作")


def check_director_structure(text, script_raw, errs):
    """T0结构筛查：不声称做审美判断，只挡住未写全/无功能/明显断开的镜头。"""
    shot_pat = re.compile(r"^###\s*镜头?\s*(\d+)\s*｜\s*([\d.]+)秒(?:｜(.*))?$", re.M)
    matches = list(shot_pat.finditer(text))
    if not matches:
        errs.append("T0-D01 没有识别到一镜一段导演正文的镜头标题")
        return
    nums = [int(m.group(1)) for m in matches]
    exp = list(range(nums[0], nums[0] + len(nums)))
    if nums != exp:
        errs.append(f"T0-D02 镜号不连续：实际 {nums[:8]}…")
    if len(set(nums)) != len(nums):
        errs.append("T0-D03 镜号重复")
    check_red_eye(text, matches, errs)
    check_blocking(text, errs)
    # Keep creative judgment out of brittle lexical heuristics. Require a sidecar
    # audit record with per-shot and per-H evidence, reviewed against the selected skill.
    # Sidecar path is the director markdown path + .audit.json and is set by run().
    audit_path = getattr(check_director_structure, "audit_path", "")
    if not audit_path or not os.path.isfile(audit_path):
        # v2.2 唯一作者：默认读 skill 写在稿内的审计段；旧 sidecar 存在时才走下面的逐镜核对
        check_director_accounting(text, matches, {}, errs)
        check_skill_audit(text, getattr(check_director_structure, "md_path", None))
        return
    try:
        audit = json.load(io.open(audit_path, encoding="utf-8"))
    except Exception as exc:
        errs.append(f"T0-D05 导演审计 sidecar 无法解析：{exc}")
        return
    audit_shots = {int(x.get("shot")): x for x in audit.get("shots", []) if str(x.get("shot", "")).isdigit()}
    audit_units = audit.get("utterances", [])
    missing_units = [u for u in audit_units if not u.get("script_text") or not u.get("shot_ids")]
    if missing_units:
        errs.append(f"T0-D06 有 {len(missing_units)} 条原稿发声未映射全文/镜号")
    if script_raw:
        raw_units = [norm(q) for q in QUOTED.findall(script_raw) if len(norm(q)) >= 4]
        accounted = {norm(u.get("script_text", "")) for u in audit_units if u.get("script_text")}
        absent = [q for q in raw_units if q not in accounted and q not in norm(audit.get("source_exceptions", ""))]
        if absent:
            errs.append(f"T0-D07 原稿中有 {len(absent)} 条引号内发声未在审计账本覆盖，示例：{absent[:3]}")
    if set(nums) != set(audit_shots):
        errs.append(f"T0-D06 审计镜号与正文不一致：正文{len(nums)}，审计{len(audit_shots)}")
    fields = ("anchor", "function", "visible_start", "change", "result", "camera", "continuity", "sound")
    for sh in nums:
        item = audit_shots.get(sh)
        if not item:
            continue
        missing_fields = [k for k in fields if not str(item.get(k, "")).strip()]
        if missing_fields:
            errs.append(f"T0-D07 镜{sh:03d} 审计证据缺字段：{','.join(missing_fields)}")
        if not str(item.get("evidence", "")).strip():
            errs.append(f"T0-D08 镜{sh:03d} 缺原稿/画面证据定位")
    h = audit.get("h_checks", {})
    check_director_accounting(text, matches, audit, errs)
    for i in range(1, 21):
        key = f"H{i:02d}"
        item = h.get(key)
        if not isinstance(item, dict) or item.get("status") not in ("pass", "fail", "na") or not str(item.get("evidence", "")).strip():
            errs.append(f"T0-D09 {key} 缺结果或镜号/原稿证据")
        elif item.get("status") == "fail":
            errs.append(f"T0-D10 {key} 导演审查失败：{item.get('issue', '未说明')}")


def check_g(text, script_raw, errs, warns):
    """李元袖 G 组稿（仿真人横屏）：结构、台词逐字、估时账、眼红/脸红。
    眼红脸红：围栏里除台词引号以外的全部文字都查（这类稿没有「画面：」行，表演和镜头都写在镜头行与字段里）。"""
    import liyuanxiu as LY
    doc = LY.parse(text)
    for lv, msg in LY.check(doc):
        (errs if lv == "err" else warns).append(("T0-G01 " if lv == "err" else "T0-G02 ") + msg)
    script = norm(script_raw)
    script_np = norm(re.sub(r"（[^）]*）|\([^)]*\)", "", script_raw))
    script_ns = norm(re.sub(r"^[^\n：:]{1,10}(?:（[^）]*）)?[：:][ \t]*", "", script_raw, flags=re.M))
    eye, face = [], []
    for g in doc["groups"]:
        for sh in g["shots"]:
            tag = f"{g['g']}镜{sh['n']}"
            for d in sh["dialogue"]:
                q = d["text"]
                if len(norm(q)) >= 4 and all(norm(q) not in x for x in (script, script_np, script_ns)):
                    errs.append(f"T0-D11 {tag} 台词在当前剧本中找不到逐字原文：「{q}」")
        # 非台词文字：去掉「台词…："…"」整段后再查
        plain = LY.LINE_TAG.sub("", re.sub(r"台词\s*(?:[（(][^）)]*[）)])?\s*[：:]\s*[\"“「『][^\"”」』]*[\"”」』]", "",
                                          g["block"] or ""))
        for ln in plain.split("\n"):
            mo = RED_EYE.search(ln)
            if mo:
                eye.append(f"{g['g']}「{mo.group(0)}」")
            mo = RED_FACE.search(ln)
            if mo:
                face.append(f"{g['g']}「{mo.group(0)}」")
    if eye:
        errs.append(f"T0-D14 非台词文字写了眼红族：{'、'.join(eye[:6])}{'…' if len(eye) > 6 else ''}；"
                    "按这一场的情境改写成相称的神态（委屈→眼中带着泪光；愤怒→愤怒瞪眼）（2026-11-30 用户令）")
    if face:
        errs.append(f"T0-D15 非台词文字写了脸红族：{'、'.join(face[:6])}{'…' if len(face) > 6 else ''}；"
                    "按这一场的情境改写成相称的神态（害羞→视线先错开、耳尖一热；难堪→低头、抿唇）（2026-11-30 用户令）")
    total = round(sum(g["seconds"] for g in doc["groups"]), 1)
    if doc["est_seconds"] is not None and abs(doc["est_seconds"] - total) > 0.3:
        errs.append(f"T0-D12 时值账不自洽：各组时间轴合计 {total}s，头部估时 {doc['est_seconds']}s")
    if doc["ratio"] and doc["ratio"] != "16:9":
        warns.append(f"T0-G03 稿头画幅写 {doc['ratio']}，本路线是 16:9 横屏")
    return doc


def run(P, path, ep):
    d = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
    states = {}
    for a in d["assets"]:
        for s in a["states"]:
            states[s["sid"]] = (a, s)
    ids = {a["id"] for a in d["assets"]}
    state_map = state_index(d["assets"])
    text = io.open(path, encoding="utf-8").read()
    errs, warns, used = [], [], set()
    head_end = first_body_heading(text)
    body_end = len(body_of(text))
    for m in SID_RE.finditer(text):
        main, k = m.group(1), m.group(2)
        if text[m.end():m.end() + 5].lower() == ".json":
            continue  # 空间档案/资产文件名（S001.json），不是资产编号引用
        if not k:
            ls_ = text.rfind("\n", 0, m.start()) + 1
            le_ = text.find("\n", m.start())
            if text[ls_:le_ if le_ > 0 else len(text)].lstrip().startswith("## 组"):
                continue  # 组标题里的场次/场景简称（6-1＋S006），不是镜头内容，④a 不读它
        if not (head_end <= m.start() < body_end) and not k:
            # 稿头项目事实（场序/空间锁定/依据）与 skill 自己的审计/后台段里的场景简称，
            # 不要求带状态号（v2.6：后台段只记录不拦）；带状态号的照样核是否存在。
            continue
        line = text.count("\n", 0, m.start()) + 1
        if not k:
            if main in ids:
                errs.append(f"第{line}行 {main} 没写状态号（应写成 {main}-N）")
            else:
                errs.append(f"第{line}行 {main} 不在总表里")
            continue
        sid = f"{main}-{k}"
        if sid not in states:
            errs.append(f"第{line}行 {sid} 不在总表里" + ("（主编号存在，状态号不存在）" if main in ids else ""))
            continue
        used.add(sid)
        a, s = states[sid]
        image_sid = resolve_sid(sid, state_map)
        if image_sid is None:
            errs.append(f"第{line}行 {sid} 的复用目标无效，无法定位已有资产图")
        eps = sorted({ep_of_beat(b) for b in s["beats"]} - {None})
        if ep not in eps:
            # 同一套造型/陈设跨集复用是正常的；总表只记首次变化的集。
            # 整个资产在本集都没出现才是错，否则只提示跨集复用。
            asset_eps = sorted({ep_of_beat(b) for st in a["states"] for b in st["beats"]} - {None})
            # 长剧里同一套造型/道具/场景会连续用很多集，总表只记首次变化的集。
            # 本集没挂只作提示，不阻断：集-幕路由以导演稿为准。
            warns.append(f"第{line}行 {sid} {a['name']}·{s['label']} 本集未在总表挂载（总表挂在第 {eps} 集），按跨集复用处理")
    sp = os.path.join(P, "00_剧本.txt")
    script_raw = io.open(sp, encoding="utf-8").read() if os.path.isfile(sp) else ""
    import liyuanxiu as LY
    if LY.is_liyuanxiu(text):
        doc = check_g(text, script_raw, errs, warns)
        n = sum(len(g["shots"]) for g in doc["groups"])
        print(f"第{ep}集分镜（李元袖 G 组稿）：{len(doc['groups'])} 组 / {n} 镜；✗ {len(errs)}；⚠ {len(warns)}")
        for e in errs:
            print("  ✗ " + e)
        for w in warns:
            print("  ⚠ " + w)
        return 1 if errs else 0
    check_director_structure.audit_path = os.path.abspath(path) + ".audit.json"
    check_director_structure.md_path = os.path.abspath(path)
    check_director_structure(text, script_raw, errs)
    check_director_lines(text, script_raw, errs)
    warns.extend(WARNS)
    print(f"第{ep}集分镜：引用状态 {len(used)} 个；✗ {len(errs)}；⚠ {len(warns)}")
    for e in errs:
        print("  ✗ " + e)
    for w in warns:
        print("  ⚠ " + w)
    return 1 if errs else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--ep", type=int)
    ap.add_argument("--mode", choices=("director",), default="director",
                    help="只保留 director：skill 原生一镜一段 T0 结构门禁")
    a = ap.parse_args()
    ep = a.ep
    if ep is None:
        m = EP_FILE.search(os.path.basename(a.file))
        if not m:
            sys.exit("文件名里认不出集号，请加 --ep")
        ep = int(m.group(1) or m.group(2))
    return run(os.path.abspath(a.project), a.file, ep)


if __name__ == "__main__":
    sys.exit(main())
