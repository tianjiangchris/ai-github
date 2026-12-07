#!/usr/bin/env python3
"""流程②/③b 提示词硬门禁：没过这一关，build_jobs.py 不发任何出图作业。

上一版出事的原因是提示词环节被跳过、设定图凭空编造。这里逐条机检：
  0. 剧本没被替换：00_剧本.txt 的 sha256 与 _config.json 里锁定的一致
  1. 总表里每个待出图状态都有提示词文件 02_提示词/<状态号>.md
  2. 「原文出处」至少 1 句。普通句必须在 00_剧本.txt 中逐字找到（去空白/标点后比对）；
     推断句必须写成：
        - [推断] <推断结论> ｜依据：「剧本原句」「剧本原句」 ｜推理：<从原句推到结论的过程>
     依据里每一句都必须在剧本中逐字找到，推理不少于 15 字
  3. 有「关键视觉特征」「正向提示词」「负面提示词」三节，正向提示词达到最低字数
  4. 角色：有「连续性锁定句」，且该句原样出现在正向提示词里；后续状态的锁定句与 -1 逐字一致
  5. 正向提示词中英双语，含风格必含词，不含风格禁用词
  6. 角色正向提示词不画手持道具（道具单独出图，手持关系写在「关键视觉特征」里）
  7. 场景（2026-11-12 光影一致性）：「关键视觉特征」里有一行「光感：<空间档案该状态 light.line 原样>」，
     且这句光感原样出现在正向提示词里。档案缺失或该状态没有光感一律 ✗（流程①-3b 必须先过）
  8. 多状态（2026-11-30 用户令）：角色的非首状态必须是「这一套穿什么」的装造资产——
     「关键视觉特征」没有装造结构（服装／色彩／材质）✗；正向提示词写了剧情场景（水面、浴桶、蒸汽、
     床榻、殿中…）✗。配对表标了 no_costume 的状态只查场景句，不查装造结构。
     另有两条硬门禁（同日用户令，原先是 ⚠ 软提示）：
       · 设计模块八项（色彩三色／材质语言／形状语言／剪影辨识／面部特征锚点／服装拆解／姿态基线／
         连续性锁定句）缺任何一项 ✗；
       · 缺「## 资产图设计模块」一节，或这一节缺六项版式（头部三视 F／全身三视 B／纯白底／一个朝向／
         无人台／拼版）任一项 ✗。
  9. 所有角色先过 check_tension.design_errs。2026-12-06（P7）起新项目走原文卡 + 插件词清单
     （01_总表/设计/<sid>_原文卡.md、<sid>_清单.json），门禁在 assemble_poster.py，p2 画报由脚本拼；
     12-06 以前的项目仍查旧设计定稿 <sid>.md（a–f、B 节、可解关、正在失败、落点、锚点进 02 正向）。
 10. 审核预检（2026-12-06）：平台硬禁词（妩媚降为软提示）、审核高危词（拉客、勾人、眼底压着一点暗）、
     25 号失效写法（胸点向前探出等，见 BAN_FAILED）、身材缺陷词；同一句里身体位置词 ≥2 个判 ✗
     （审核看累积：三个位置词叠进一条被拦过）。

用法：python check_prompts.py --project <剧目录> [--states first|rest|all|trial|first-notrial|rest-notrial]
退出码：0 全过；1 有不合格（逐条列出）
"""
import argparse, hashlib, io, json, os, re, sys
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from state_reuse import is_reused  # noqa: E402

MIN_LEN = {"char": 350, "scene": 250, "prop": 150, "other": 150}
STYLE_MUST = {"real": ["真人", "写实"], "3d": ["3D", "PBR"]}
# 正向提示词里出现即判废（否定说法也不许写进正向，统一放负面提示词）
STYLE_BAN = {"real": ["动漫", "二次元", "厚涂", "卡通", "anime", "cartoon", "cel shading"],
             "3d": ["低模", "Q版", "赛璐璐", "chibi", "low poly"]}
# 2026-11-27 加：平台内容审核预检（只扫正向/锁定句/画报，不扫原文出处——
# 剧本原句要逐字保留，拦的是我们自己的描写
# 2026-12-06 P7：「妩媚」降软（P8 实测 T0b 单独写不触发审核，用户同意）；加审核高危词四个
PLATFORM_BAN_HARD = ["黑丝", "丝袜", "渔网袜", "性感", "勾引", "少妇", "低胸", "露背", "露点",
                     "赤裸", "情趣", "诱惑", "挑逗", "拉客", "勾人", "眼底压着一点暗",
                     "sexy", "seductive", "cleavage", "lingerie", "topless"]
# nude 只在「裸体/裸色以外的语境」才拦：英文 nude-pink 是色号名，不拦
NUDE_RE = re.compile(r"\bnude\b(?!\s*-?\s*(?:pink|beige|tan|lip|polish))", re.I)
# 这些词本身合法（透视＝构图透视、高跟＝鞋），只在角色稿里提示，不判错
PLATFORM_BAN_SOFT = ["妩媚", "高跟", "短裙", "开衩", "大腿", "胸部", "臀部", "贴身", "紧身", "透视", "stockings",
                     "high heels", "mini skirt", "thigh"]
# 25 号实测失效的写法（待完成计划 §4.2）：模型画成两个硬球 / 布像壳。正向负向都不写
BAN_FAILED = ["胸点向前探出", "最凸点正对前方", "左右各自的外缘", "左右内缘相距几指", "两个最凸点",
              "布面两个独立高光点", "厚重面料、垂坠硬挺"]
# 只在单独出现时失效：「腰细胯宽」后面没跟档位句、「布面被撑满」后面没有受力痕
BAN_FAILED_ALONE = {"腰细胯宽": re.compile(r"腰细胯宽(?![^。；]{0,12}(臀线|腰臀比))"),
                    "布面被撑满": re.compile(r"布面被撑满(?![^。；]{0,16}(褶|绷|受力|拉痕|应力))")}
# 40 号 6.3-5：身材缺陷词正向负向都不写（负向写出来同样会被画进去）
BODY_DEFECT = ["平胸", "胸部平坦", "五五分", "头大身小", "圆肩", "驼背", "粗腰", "短腿", "粗腿"]
# 身体位置词：同一句 ≥2 个判 ✗。「乳」排除乳白 / 乳黄等颜色与材质词
POSITION_RE = re.compile(r"胸前|胸口|胯前|胯骨|腹股沟|大腿根|臀下|臀缝|耻骨|乳(?![白黄色胶酪液名])")


# 「黑丝」只拦袜子：黑丝绒、黑丝绸、黑丝缎、黑丝线、黑丝带是面料与辅料，不拦（P7 自测抓到：一身黑丝绒长裙误报）
HARD_EXCEPT = {"黑丝": re.compile(r"黑丝(?![绒绸缎线带巾帛麻])")}


def hard_hits(text):
    low = text.lower()
    return [w for w in PLATFORM_BAN_HARD
            if (HARD_EXCEPT[w].search(text) if w in HARD_EXCEPT else w.lower() in low)]


def moderation_errs(text):
    """审核预检：硬禁词、失效写法、缺陷词、同句位置词累积。返回错误列表（assemble_poster 共用）。"""
    errs = []
    hard = hard_hits(text)
    if NUDE_RE.search(text):
        hard.append("nude")
    if hard:
        errs.append(f"含平台审核高风险词 {hard}：换一个产出画面相同的说法（长度、材质、覆盖范围、结构件都不许动），"
                    "并在 02 稿里加「## 审核词替换说明」交代换的是什么、为什么换；剧本原句留在原文出处不动")
    failed = [w for w in BAN_FAILED if w in text] + [k for k, rx in BAN_FAILED_ALONE.items() if rx.search(text)]
    if failed:
        errs.append(f"含 25 号实测失效写法 {failed}：会画成两个硬球 / 布像壳，换 40 号第六节档位句")
    defect = [w for w in BODY_DEFECT if w in text]
    if defect:
        errs.append(f"含身材缺陷词 {defect}：正向负向都不写（40 号 6.3-5）")
    for s in re.split(r"[。；！？\n]", text):
        pos = [m.group(0) for m in POSITION_RE.finditer(s)]
        if len(pos) >= 2:
            errs.append(f"同一句里身体位置词 {pos} 叠了 {len(pos)} 个：审核看累积，拆句或删掉一个——「{s.strip()[:40]}」")
    return errs

# 2026-11-27 加：服饰形制对账。改写只许换措辞，不许换衣服。
# A 类＝一穿上就定义身份的标志性服饰；剧本写了就必须画出来，剧本没写就不许加。
HOLD_RE = re.compile(r"手持|手握|握着|拿着|捧着|攥着|持剑|持刀|吹奏|holding|holds|wielding", re.I)
# 角色提示词只描述人本身：版式由脚本（设定表）和前缀（资产图）给，场景站位留给分镜
CHAR_BAN_RE = re.compile(r"人台|头肩特写|资产图|三视图|设定表|mannequin|reference sheet|立于|站在|殿中|殿内|山顶|御阶|背景是|身后是|in the hall|standing in", re.I)
COPY_KEYS = ("站姿",)   # 2026-11-29 瘦版画报：拼音/短句/氛围不再上屏，保留可选，只强制站姿
POSE_BAN_RE = re.compile(r"垂在身侧|垂于身侧|贴于体侧|双臂自然下垂|立正|双脚并拢|手持|握着|执剑|执扇|佩剑在手|行走|奔跑|跳跃|迈步走")
PUNCT = re.compile(r"[\s\u3000▲△●○，。！？、；：“”‘’「」『』（）()《》【】…—\-,.!?;:'\"]+")
INFER_TAG = re.compile(r"^[\[【]推断[\]】]\s*")
INFER_RE = re.compile(r"^(?P<claim>.*?)[｜|]\s*依据[：:]\s*(?P<basis>.+?)\s*[｜|]\s*推理[：:]\s*(?P<why>.+)$")
QUOTE_RE = re.compile(r"[「“\"]([^「」“”\"]+)[」”\"]")
EP_PREFIX = re.compile(r"^(EP|第)?\s*\d+[-—集]\s*\d*[幕场]?[：:\s]*")


def norm(s):
    return PUNCT.sub("", s)


def is_infer(line):
    return bool(INFER_TAG.match(line.strip()))


def check_source(line, script):
    """校验一条出处（总表 source 字段 / 提示词「原文出处」的一行）。返回错误列表。
    script 为 norm 过的剧本全文。"""
    line = line.strip().lstrip("-*・· \t")
    if "\n" in line:
        # 多行出处：原句与 [推断] 行可以混排，逐行校验（2026-12-01）
        errs = []
        for part in [x for x in line.splitlines() if x.strip("-*・· \t")]:
            errs += check_source(part, script)
        return errs
    if is_infer(line):
        body = INFER_TAG.sub("", line)
        m = INFER_RE.match(body)
        if not m:
            return [f"推断格式不对，应为「[推断] 结论 ｜依据：「剧本原句」 ｜推理：……」：{line[:40]}"]
        errs = []
        quotes = QUOTE_RE.findall(m.group("basis")) or [m.group("basis")]
        for q in quotes:
            if len(norm(q)) < 4:
                errs.append(f"推断依据太短（至少 4 字）：{q[:30]}")
            elif norm(q) not in script:
                errs.append(f"推断依据在剧本里找不到：{q[:30]}")
        if len(norm(m.group("why"))) < 15:
            errs.append(f"推断缺推理过程（不少于 15 字）：{m.group('claim')[:20]}")
        if not norm(m.group("claim")):
            errs.append("推断没写结论")
        return errs
    q = EP_PREFIX.sub("", line).strip("“”\"「」")
    q = re.sub(r"^(场景|人物|地点|时间|画面)[：:]", "", q).strip()
    if len(norm(q)) < 4:
        return [f"原文出处这句太短（至少 4 字，抄长一点）：{q[:30]}"]
    if norm(q) in script:
        return []
    # 分段引用的出处：用 ／、/ 或换行把几句原文拼在一行。逐段都能在剧本里找到即可
    parts = [x for x in re.split(r"\s*[／/]\s*|\n", q) if norm(x)]
    if len(parts) > 1 and all(norm(x) in script for x in parts):
        return []
    return [f"原文出处在剧本里找不到：{q[:30]}"]


def script_sha(P):
    return hashlib.sha256(io.open(os.path.join(P, "00_剧本.txt"), "rb").read()).hexdigest()


def script_lock_error(P, cfg):
    want = cfg.get("script_sha256")
    if want and want != script_sha(P):
        return ("00_剧本.txt 与开工时锁定的剧本不一致（剧本被替换或改动过）。"
                "所有出处与核对结论都要重做：重跑 init_project.py --force 重新锁定后，重新跑流程①起的门禁")
    return ""


def sections(md):
    out, cur = {}, None
    for line in md.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def block(text):
    m = re.search(r"```[^\n]*\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def source_lines(sec):
    return [q.strip(" -*>\t") for q in sec.get("原文出处", "").splitlines() if q.strip(" -*>\t")]


LIGHT_ROW = re.compile(r"^[\s\-*>]*光感[：:]\s*(.+?)\s*$", re.M)

# ---------------------------------------------------------------- 多状态（换装）必含项（2026-11-30 用户令）
# 非首状态被写成剧情画面（药浴湿身、寝衣半敞），出来是 16:9 剧情图，不是资产参考图。
# 这里卡两件事：① 稿子里必须有这一套装扮的结构（服装＋色彩/材质），缺了就是没走设计模块；
# ② 正向提示词里不许出现剧情场景（水面、浴桶、床榻…），场景句只该留在原文出处。
STATE_GARMENT = re.compile(r"服装|衣装|衣着|衣|袍|裙|衫|裤|靴|履|冠|披|罩|腰封|束带|形制|形态|本体|翼|鳞|甲")
STATE_MAT = re.compile(r"色彩|三色|主色|配色|色相|材质|料|缎|纱|绢|绸|锦|麻|葛|革|绒|羽|绡|鳞甲")
STATE_SCENE_BAN = re.compile(r"水面|蒸汽|浴桶|浴池|汤池|床榻|卧榻|被褥|枕席|烛火|灯下|镜台|镜前|"
                             r"屏风|帷帐|庭院|殿门|窗外|高台|王座|御阶|殿中|殿内|屋顶|街市|雨幕")
# 设计模块八项（2026-11-30 用户令：从软警告改为硬 ✗，缺一项就不放行——
# 事后检查拦不住手写稿，只能在出图前的门禁上硬卡）
DESIGN_LABELS = [("色彩三色", r"色彩三色|三色|配色"), ("材质语言", r"材质"),
                 ("形状语言", r"形状语言|形状|线形"), ("剪影辨识", r"剪影"),
                 ("面部特征锚点", r"面部(?:特征)?锚点"), ("服装拆解", r"服装"),
                 ("姿态基线", r"姿态基线|姿态|手与姿态"), ("连续性锁定句", r"连续性锁定句")]
LABEL_PRE = r"(?:^|\n)[\s\*#>·\-]*(?:\d+[\.、]\s*)?"
# 资产图设计模块六项（2026-11-30 用户令）：非首状态的稿子必须写清这一张资产图长什么样。
# 只有「原文出处＋装造描述」的稿子能过文字门禁，却出不了合用的三视图，六项就是补这一段的骨架。
ASSET_MODULE = "资产图设计模块"
ASSET_LABELS = [("头部三视 F", r"头部三视\s*[Ff]|面部三视\s*[Ff]"),
                ("全身三视 B", r"全身三视\s*[Bb]"),
                ("纯白底", r"纯白(?:背景|底)"),
                ("一个朝向", r"一个朝向"),
                ("无人台", r"无人台"),
                ("拼版", r"拼版")]
# 非人类状态（兽形/宠物）不走两段式：一张非人类资产图＝主体占满（2026-12-03 规则）。
# 2026-12-03 同日删掉「黑膜」「高度线」两项：身高对照与标尺没有用，不再要求写进版式。
ASSET_LABELS_NONHUMAN = [("单张资产图", r"单张|一张资产图"),
                         ("主体占满", r"占满|完整占满"),
                         ("纯白底", r"纯白(?:背景|底)"),
                         ("无人台", r"无人台")]


def _nonhuman(sid, P):
    try:
        import build_jobs
        return build_jobs.is_nonhuman(P, sid)
    except Exception:  # noqa: BLE001
        return False


def _lock_comparable(P, sid, first):
    """锁句只在「同一个人、同一形态、同一阶段」之间比对：
    非人类状态、C 级群众包（一个包多种服型、本来就不是同一个人）、
    设计定稿里写了「锁句独立：理由」的状态（年龄跨度大，同一张脸的锚点已不成立）不比对。"""
    if _nonhuman(sid, P) or _nonhuman(first, P):
        return False
    try:
        import check_tension
        dp = check_tension.design_path(P, sid)
        if os.path.isfile(dp) and check_tension.field(check_tension.read(dp), "锁句独立"):
            return False
    except Exception:  # noqa: BLE001
        pass
    try:
        doc = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
        for a in doc.get("assets") or []:
            ids = [str((s or {}).get("sid")) for s in a.get("states") or []]
            if sid in ids and str(a.get("grade") or "").upper() == "C":
                return False
    except Exception:  # noqa: BLE001
        pass
    return True


def _pair_row(P, sid):
    p = os.path.join(P, "01_总表", "配对.json")
    if not os.path.isfile(p):
        return {}
    try:
        return (json.load(io.open(p, encoding="utf-8")).get("states") or {}).get(sid) or {}
    except Exception:  # noqa: BLE001
        return {}


def state_structure_errs(P, sid, sec, pos):
    """多状态（换装）必含项：装造结构在不在、正向提示词有没有写成剧情画面。"""
    errs = []
    row = _pair_row(P, sid)
    feat = sec.get("关键视觉特征", "")
    if not row.get("no_costume"):
        if not STATE_GARMENT.search(feat):
            errs.append("「关键视觉特征」没有装造结构（服装/衣装/形制/形态）：没走设计模块，"
                        "换装状态必须写清这一套穿什么")
        if not STATE_MAT.search(feat):
            errs.append("「关键视觉特征」没有色彩或材质：设计模块的八项没落进稿子")
    hit = sorted({m.group(0) for m in STATE_SCENE_BAN.finditer(pos)})
    if hit:
        errs.append(f"正向提示词写了剧情场景 {hit}：多状态只写这一套装扮与身上的痕迹"
                    "（湿身写成皮肤挂水珠、湿衣贴身），水面/浴桶/蒸汽/床榻这类场景句一律删掉；"
                    "确实没有装造的（药浴、赤裸）在配对表标 no_costume，只出联合图 U")
    # 2026-11-30 用户令：设计模块八项缺项 → 硬 ✗（原先只打 ⚠，手写稿照样混过去）
    miss8 = [n for n, pat in DESIGN_LABELS if not re.search(LABEL_PRE + pat, feat)]
    if miss8:
        errs.append(f"「关键视觉特征」设计模块八项缺 {miss8}：装造段没走设计模块，"
                    "按 02_资产提示词模板 八项补齐再生成正向提示词")
    # 资产图设计模块：六项版式缺一项就不放行（非人类状态按单张资产图版式查）
    dm = sec.get(ASSET_MODULE, "")
    nh = _nonhuman(sid, P)
    labels = ASSET_LABELS_NONHUMAN if nh else ASSET_LABELS
    if not dm.strip():
        want = ("单张资产图、主体完整占满、纯白底、无人台" if nh
                else "头部三视 F、全身三视 B、纯白底、一个朝向、无人台、拼版说明")
        errs.append(f"缺「## {ASSET_MODULE}」一节：非首状态必须写清这一张资产图的版式——{want}")
    else:
        miss6 = [n for n, pat in labels if not re.search(pat, dm)]
        if miss6:
            errs.append(f"「{ASSET_MODULE}」缺 {miss6}：版式没写全，出图前就定不住，先补齐")
    return errs



def scene_light_errs(P, asset, sid, sec, pos):
    """场景状态的光感行：关键视觉特征里一行「光感：…」与档案逐字一致，并原样进正向提示词。"""
    import space
    f = space.arch_path(P, asset["id"])
    if not os.path.isfile(f):
        return [f"缺空间档案 {asset['id']}.json（流程①-3b 先过，光感从档案取）"]
    want = space.light_line(space.jload(f), sid)
    if not want:
        return [f"空间档案里 {sid} 没有光感（light.line），先补档案"]
    rows = LIGHT_ROW.findall(sec.get("关键视觉特征", ""))
    errs = []
    if not rows:
        errs.append(f"「关键视觉特征」缺一行「光感：{want}」（照抄档案）")
    elif rows[0].rstrip("。") != want.rstrip("。"):
        errs.append(f"「关键视觉特征」的光感与档案不一致：写的是「{rows[0][:30]}」，档案是「{want}」")
    if want.rstrip("。") not in pos:
        errs.append("档案光感没有原样写进正向提示词")
    return errs


def load_assets(P):
    return json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))


def trial_sids(P):
    cfg = json.load(io.open(os.path.join(P, "_config.json"), encoding="utf-8"))
    return set((cfg.get("trial") or {}).get("sids") or [])


def iter_states(P, assets, which):
    """first=所有 -1；rest=所有 -2 及以后；all=全部；trial=试跑名单（-1 与一个后续状态）。
    which 可带 '-notrial' 后缀：排除试跑已覆盖的状态。
    2026-12-07：45 号轻资产（龙套/群演）不写逐状态 02、不走两段式门禁，这里统一跳过；
    它们的设计在 01_总表/轻资产设计.json，由 build_light_jobs.py 读。"""
    light = {a["id"] for a in assets["assets"]
             if a.get("type") == "char" and str(a.get("tier") or "").strip() in ("龙套", "群演")}

    def _light(a):
        return a.get("id") in light
    if which.startswith("sids:"):
        want = set(which[5:].split(","))
        for a in assets["assets"]:
            if _light(a):
                continue
            for s in a["states"]:
                if s["sid"] in want:
                    yield a, s
        return
    base, _, flag = which.partition("-")
    skip = trial_sids(P) if flag == "notrial" else set()
    pick = trial_sids(P) if base == "trial" else None
    for a in assets["assets"]:
        if _light(a):
            continue
        for i, s in enumerate(a["states"]):
            if is_reused(s):
                continue
            if s["sid"] in skip:
                continue
            if pick is not None:
                if s["sid"] in pick:
                    yield a, s
                continue
            if base == "first" and i > 0:
                continue
            if base == "rest" and i == 0:
                continue
            yield a, s




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    # 2026-11-28 补：iter_states 支持 "sids:C001-1,C002-3"，CLI 的 choices 没跟上会直接 exit 2
    ap.add_argument("--states", default="first")
    a = ap.parse_args()
    return run(a.project, a.states)


def run(P, states):
    cfg = json.load(io.open(os.path.join(P, "_config.json"), encoding="utf-8"))
    lock_err = script_lock_error(P, cfg)
    if lock_err:
        print("  ✗ " + lock_err)
        return 1
    assets = load_assets(P)
    script = norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    ov = cfg.get("style_overrides") or {}

    errs, ok, n_infer = [], 0, 0
    for asset, st in iter_states(P, assets, states):
        if is_reused(st):
            continue
        sid, typ = st["sid"], asset["type"]
        # 一个项目里可以混风格：_config.json 的 style_overrides 按 sid 覆盖全局 style
        # （2026-11-29 加：同一部剧里女主要仿真人、女配走 3D）
        st_style = ov.get(sid) or cfg["style"]
        must, ban = STYLE_MUST[st_style], STYLE_BAN[st_style]
        f = os.path.join(P, "02_提示词", sid + ".md")
        tag = f"{sid}（{asset['name']}·{st.get('label', '')}）"
        if not os.path.isfile(f):
            errs.append(f"{tag} 缺提示词文件")
            continue
        sec = sections(io.open(f, encoding="utf-8").read())
        bad = []
        quotes = source_lines(sec)
        if not quotes:
            bad.append("原文出处为空")
        if quotes and all(is_infer(q) for q in quotes):
            bad.append("原文出处全是推断，至少要有一句剧本原文直接描写")
        for q in quotes:
            n_infer += is_infer(q)
            bad += check_source(q, script)
        for need in ("关键视觉特征", "正向提示词", "负面提示词"):
            if not sec.get(need):
                bad.append(f"缺「{need}」")
        pos = block(sec.get("正向提示词", ""))
        if len(pos) < MIN_LEN.get(typ, 150):
            bad.append(f"正向提示词仅 {len(pos)} 字（下限 {MIN_LEN.get(typ, 150)}）")
        if len(re.findall(r"[A-Za-z]{3,}", pos)) < 15:
            bad.append("正向提示词不是中英双语（英文词不足 15 个）")
        if not any(w in pos for w in must):
            bad.append(f"正向提示词缺风格必含词（{'/'.join(must)} 至少一个）")
        hit = [w for w in ban if w.lower() in pos.lower()]
        if hit:
            bad.append(f"正向提示词含风格禁用词 {hit}（否定说法也放进负面提示词）")
        own = pos + "\n" + block(sec.get("连续性锁定句", "")) + "\n" + block(sec.get("设定画报文案", ""))
        mod = moderation_errs(own)
        bad += mod
        soft = [w for w in PLATFORM_BAN_SOFT if w.lower() in own.lower()]
        if soft and not mod:
            print(f"  ⚠ {tag} 含可能触审核的词 {soft}：能换成中性说法就换掉")
        if typ == "scene":
            bad += scene_light_errs(P, asset, sid, sec, pos)
        if typ == "char":
            # 2026-11-30 用户令：题材必须从题材风格库判，不能瞎编；空着不许出提示词（12-05 起指 42 号）
            if not cfg.get("theme"):
                bad.append("_config.json 没有 theme：先按 42_题材风格库 判定题材并写入（init_project --theme），不猜")
            # 11-25 用户标准：角色必须写本剧审美基调（_config.json.look，中英各一次）
            lk = cfg.get("look") or {}
            if not lk.get("aesthetic"):
                bad.append("_config.json 没有 look（审美基调与色板）：先跑 look.py set")
            elif lk["aesthetic"] not in pos or lk["aesthetic_en"].lower() not in pos.lower():
                bad.append(f"角色正向提示词缺本剧审美基调「{lk['aesthetic']} / {lk['aesthetic_en']}」（中英各写一次）")
            h = HOLD_RE.search(pos)
            if h:
                bad.append(f"角色正向提示词写了手持道具「{h.group(0)}」：道具单独出图，手持关系只写进「关键视觉特征」")
            ban = sorted({m.group(0) for m in CHAR_BAN_RE.finditer(pos)})
            if ban:
                bad.append(f"角色正向提示词写了版式或场景站位 {ban}：只写人物本身（版式由脚本统一给）")
            lock = block(sec.get("连续性锁定句", ""))
            if sid == asset["states"][0]["sid"]:
                copy = {k.strip(" -"): v.strip() for k, _, v in
                        (ln.partition("：") for ln in block(sec.get("设定画报文案", "")).splitlines()) if v.strip()}
                miss = [k for k in COPY_KEYS if not copy.get(k)]
                if miss:
                    bad.append(f"「设定画报文案」缺 {miss}（角色 -1 必填站姿：三视图共用；拼音/短句/氛围已停用，可不写）")
                elif POSE_BAN_RE.search(copy["站姿"]):
                    bad.append(f"「站姿」写了垂手立正或道具「{POSE_BAN_RE.search(copy['站姿']).group(0)}」：要时装定妆式的重心偏移和手部动作")
            if not lock:
                bad.append("缺「连续性锁定句」")
            elif lock not in pos:
                bad.append("连续性锁定句没有原样写进正向提示词")
            else:
                first = asset["states"][0]["sid"]
                ff = os.path.join(P, "02_提示词", first + ".md")
                # 非人类状态（犬形/兽形）与同资产的人形首状态不是同一张脸，锁句不比对（2026-12-03）
                if first != sid and os.path.isfile(ff) and _lock_comparable(P, sid, first):
                    base_lock = block(sections(io.open(ff, encoding="utf-8").read()).get("连续性锁定句", ""))
                    if base_lock and base_lock != lock:
                        bad.append(f"连续性锁定句与 {first} 不一致（必须逐字相同）")
            # 2026-11-30 用户令：非首状态必须是装造资产，不许写成剧情画面；设计模块缺项硬 ✗
            if sid != asset["states"][0]["sid"]:
                bad += state_structure_errs(P, sid, sec, pos)
            # 2026-12-01：所有角色先过独立设计定稿；12-06 起新项目查原文卡 + 清单（题材一致性在清单门禁里查）
            import check_tension
            new = check_tension.is_new(P, sid)
            bad += [("原文卡/清单：" if new else "角色设计定稿：") + e for e in check_tension.design_errs(P, sid, pos)]
            dp = check_tension.design_path(P, sid)
            if cfg.get("theme") and not new and os.path.isfile(dp):
                got_theme = check_tension.field(check_tension.read(dp), "题材").split("｜")[0].strip()
                if got_theme and cfg["theme"] not in got_theme and got_theme not in cfg["theme"]:
                    bad.append(f"设计定稿题材「{got_theme}」与 _config.json.theme「{cfg['theme']}」不一致：先回 42 号判题材")
        if bad:
            errs.append(f"{tag}：" + "；".join(bad))
        else:
            ok += 1

    print(f"提示词门禁（{states}）：合格 {ok}，不合格 {len(errs)}；推断句 {n_infer} 条（核对子任务须逐条确认）")
    for e in errs:
        print("  ✗ " + e)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
