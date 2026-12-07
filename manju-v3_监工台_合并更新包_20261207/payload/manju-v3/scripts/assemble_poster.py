#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""画报提示词拼装 + 原文卡 / 插件词清单门禁（P7，2026-12-06）。

用户 12-05 定「提示词脚本来拼」：AI 只填插件词清单（每格带来源），整句由本脚本按 40 号句式拼出，
锁死段（① 媒介句、② 版式段、⑫ 尾锚）是常量，原样贴入。**脚本拼出来的句子不许手改**，要改就改清单再拼。

输入（一个角色状态一份）：
  01_总表/设计/<sid>_原文卡.md   证据：剧本原句逐字照抄，表头「集 | 原句 | 类 | 对应插槽 | 可展开度」
  01_总表/设计/<sid>_清单.json   插件词清单（结构见 references/40_画报公用骨架.md 第十四节）

门禁（任一条不过就不出 p2）：
  原文卡：文件在；六类齐（空类写「剧本未写」）；原句能在 00_剧本.txt 逐字找到；可展开度合法，
          「可展开」而原句只有一个词判错
  清单：  来源值合法（原文卡+行号 / 题材+条目 / 档位+组合 / 推断+依据句）；⑤ 五槽齐、美型底线与禁用组合；
          ④ 下限（瞳色必写、眼四样给两样、鼻梁+鼻头、微动态只一处）；⑦ 结构词有原句；
          密度有两条依据（仙侠换飘动句）；设计特征 ≤1 且在 42 号四-1 表内；⑧ ≤2；⑪ 三拍；
          标注件 B 写法每条只许一个位置词；禁词（竖瞳、脚尖离地、黑丝、丝袜、渔网袜、25 号失效写法、
          身材缺陷词、平台硬禁词、审核高危词）；3D 800 字 / 实拍 620 字上限（不含负面行）

用法：
  python -I -X utf8 scripts/assemble_poster.py --project <剧目录> --sid C001-1     # 门禁 + 拼 + 打印
  python -I -X utf8 scripts/assemble_poster.py --project <剧目录> --all            # 查全部清单
  python -I -X utf8 scripts/assemble_poster.py --regress                           # 7 条样本回归（绕过门禁）
退出码：0 通过；1 有不合格；2 参数或路径错误。
"""
import argparse
import difflib
import glob
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
LIB42 = os.path.join(SKILL, "references", "42_题材风格库.md")
REG_DIR = os.path.join(SKILL, "_重构", "P10实测_1205")
REG_SAMPLES = os.path.join(SKILL, "_重构", "样本_画报7条原文.json")
REG_ORDER = ["樱桃3D", "妲己3D", "姜栀枝3D", "安吉拉3D", "白薇3D", "樱桃实拍", "元姝实拍"]

# ---------------------------------------------------------------- 锁死段（40 号第二节原文，一个字都不许动）
MED3 = ("3D 超写实 CG 角色设定画报，次世代 PBR 材质，次表面散射皮肤，成束的发片与发束结构，布料有真实的纤维、厚度与垂坠，"
        "{slot}电影级三维渲染，韩式审美，横版16:9角色设定画报（高端时尚杂志式排版的角色设定表），浅灰白高级底色，"
        "柔边侧上方主光，轻微轮廓光，边缘一道细窄的环境补光。")
MEDR = ("实拍电影级人像，真人写实照片，韩式审美，横版16:9角色设定画报（高端时尚杂志式排版的角色设定表），浅灰白高级底色，"
        "柔边侧上方主光，轻微轮廓光，真实毛孔与细小绒毛，逐根真实发丝，物理级面料{slot}。")
BOARD = ("画报排版：左侧约三分之一为大幅半身肖像（正面或微侧，眼神有戏），肖像左上角压角色名「{name}」作大标题，"
         "标题之外不加任何文字；右侧三分之二为同一角色正面、侧面、背面三视图全身，等距横排、脚底同线、整体放大；"
         "三视图是同一个姿态原地转身，侧面为标准{sp}90{sp}度正侧；站姿为时装定妆照式，自然有张力；"
         "不设细节格、不设底部小图、不设色卡、不设分格线，留白克制。")
TAIL3 = ("3D 超写实 CG，电影级角色设定，Korean Aesthetic，Unreal Engine 5 render，Octane render，次世代 PBR，"
         "面部结构清晰不简化，画面干净。不出现低模、卡通渲染、赛璐璐平涂、Q 版、手办感、玩具塑料感。")
TAILR = "真人写实，电影级人物设定，Korean Aesthetic，PBR 织物，画面干净。"
# 2026-12-06 用户令：抗红词在面部三格与三视图里无用，已删；改为画报 ④ 面部段之后的固定字段，每张都带。
# 原「可选句.无腮红」（脸上没有腮红与块状红晕，血色只在唇。）随之停用，清单里写了也不再读。
NO_FLUSH = "【无异常红晕、脸红】"
OPT_SAME_SUIT = "三格是同一套衣服。"                     # 40 号十：插在 ② 之后
CAP = {"3D": 800, "实拍": 620}
LINES = ("3D", "实拍")

# 11 个结构开关（P10 实测：只开这 11 个，2/7 逐字一致，其余只差标点）。标点类开关不再认，默认值写死在 assemble 里。
STRUCT_SWITCHES = ("④顺序", "⑤腰腿合并", "⑦版式", "⑦顺序", "⑦密度单独成句", "⑦特征在密度前",
                   "⑦起首", "⑦单色无为主", "⑧并入⑦", "⑨并入⑦", "①布料改织物")
LAYOUT_COLOR_LAST = "品类先行·色在后·剪裁在密度后"

# ---------------------------------------------------------------- ⑤ 档位（40 号 6.2 / 6.4）
TIER_A = {"A1": "身形娇小", "A2": "身形纤细", "A3": "身形高挑", "A4": "身形高挑纤细", "A5": "身形成熟丰腴"}
TIER_B = {"B1": "胸部小巧", "B2": "胸腰臀有体量", "B3": "胸腰臀饱满", "B4": "胸腰臀体量极大",
          "B5": "上胸饱满、下缘收得干净"}
TIER_C = {"C1": "腰细", "C2": "腰极细", "C3": "腰极细、腰线高"}
TIER_E = {"E1": "胯窄", "E2": "胯宽、臀线高", "E3": "腰臀比明显、胯宽、臀线高"}
TIER_D = {"D1": "腿长", "D2": "腿很长", "D3": "腿极长"}
TIERS = {"A": TIER_A, "B": TIER_B, "C": TIER_C, "E": TIER_E, "D": TIER_D}

# 男性五槽 + 两轴（46 号第一、二节）。MA4 不带「身形」前缀，拼句时直接作首段。
TIER_MA = {"MA1": "身形纤细", "MA2": "身形高挑", "MA3": "身形高挑纤细", "MA4": "肩背有厚度"}
TIER_MB = {"MB1": "肩线平直", "MB2": "肩宽于胯", "MB3": "上身呈倒三角"}
TIER_MC = {"MC1": "胸廓平", "MC2": "胸廓有厚度", "MC3": "胸肌下缘分得开"}
TIER_MD = {"MD1": "腰平直", "MD2": "腰腹收紧", "MD3": "腰腹紧实"}
TIER_ME = {"ME1": "腿长", "ME2": "腿很长", "ME3": "腿极长"}
TIER_MF = {"MF1": "腹肌块面清楚", "MF2": "腹肌线隐约可见", "MF3": "看不出腹肌线"}
TIER_MG = {"MG1": "薄肌", "MG2": "肌肉匀称", "MG3": "背阔外扩"}
TIERS_M = {"MA": TIER_MA, "MB": TIER_MB, "MC": TIER_MC, "MD": TIER_MD, "ME": TIER_ME,
           "MF": TIER_MF, "MG": TIER_MG}
MALE_SLOTS = ("MA", "MB", "MC", "MD", "ME")
COMBOS = {"冷感纤细": ("A2", "B2", "C2", "E2", "D3"),
          "时装高挑": ("A4", "B2", "C2", "E2", "D3"),
          "满体量": ("A3", "B4", "C2", "E2", "D2"),
          "成熟丰腴": ("A5", "B3", "C3", "E2", "D2"),
          "高武机能": ("A4", "B3", "C2", "E3", "D3")}
BANNED_COMBOS = ({"A1", "B1", "E1"}, {"A5", "C1"}, {"A2", "B4"})

# ---------------------------------------------------------------- ⑦（40 号第八节、42 号四-1）
DENSITY = {5: "极度繁复、层层叠叠", 4: "极度繁复", 3: "繁复杂乱", 2: "繁复但不堆砌", 1: "克制，但每一处都精致"}
XIANXIA_DENS = "层层叠叠，衣料与飘带不受重力，向上浮起"
THEME_XIANXIA = "仙门·仙侠修真"
THEME_DIVINE = "神职·天使"
CUT_DEGREE = ("剪裁贴身", "剪裁大胆贴身", "剪裁方式大胆")
STRUCT_WORDS = ("吊带", "腰链", "腰线", "束带", "领", "襟", "衩", "袖", "背", "扣", "链")
STRUCT_ALIAS = {"衩": ("衩", "叉")}
MECHANISMS = ("结构延迟", "覆盖错位", "材料诚实", "功能让路", "负重可见", "未完成", "等级僭越")
FEATURES = {"布料比身材紧一号": "材料诚实", "有一处没系好": "结构延迟", "像是还没穿好": "未完成",
            "是一套能穿出去动手的衣服，不是摆着看的": "功能让路", "金属件压在身上": "负重可见",
            "金属件与垂链压在身上": "负重可见", "有一处刻意的不对称": "覆盖错位",
            "饰物的规格高过衣服的身份": "等级僭越",
            "包得极严，只空出一段": "", "该穿的地方脱，该脱的地方穿": "", "外层从一侧滑落": "", "材质薄透": ""}
MARK_A = "只在最该遮的地方压着一小块饰物"
MARK_B = ("胸前两枚小小的金属饰片", "胯前一片甲", "一道高到胯骨的细带")

# ---------------------------------------------------------------- 禁词
# 40 号专有禁词；黑丝 / 丝袜 / 渔网袜、平台硬禁词、审核高危词、25 号失效写法、身材缺陷词、同句位置词
# 都在 check_prompts.moderation_errs（黑丝绒、黑丝绸不误拦）
BAN_ANY = ("竖瞳", "脚尖略微离地", "脚尖离地")
BODY_DEFECT = ("平胸", "胸部平坦", "五五分", "头大身小", "圆肩", "驼背", "粗腰", "短腿", "粗腿")
STYLE_NEG = re.compile(r"3D\s*渲染|插画|卡通|动漫|二次元|赛璐璐|CG|写实|真人|渲染")

# 现代题材：层比古装少、结构比古装少，画报容易只剩一件衣服（2026-12-07 用户指出叶小满）
# 命中这些题材时查两样：剧情锚点非空、着装段装饰非空。确实该素的角色在清单写 "素": "理由" 放行。
MODERN_THEMES = ("都市豪门", "校园·青春", "精致居家", "现代乡村·种田·赶海", "都市男频爽剧",
                 "都市高武·异能", "悬疑·刑侦·犯罪", "都市灵异·规则怪谈", "娱乐圈·直播·选秀",
                 "民国", "年代 60–80", "港风·九十年代", "海岛·荒岛求生", "萌宝·团宠")
NUMERIC = re.compile(r"[0-9０-９]|厘米|公分|罩杯|头身比|\bcm\b", re.I)
IMPERATIVE = re.compile(r"必须|不许|不要|务必|一律")
# 与 build_jobs.NEG_PLATFORM_DROP 同步：负面词本身会触发平台审核
NEG_PLATFORM_DROP = re.compile(r"^(露点|走光|性暗示姿势|性暗示|色情|裸体|内衣外露|内裤外露|低俗暴露|"
                               r"肩带滑落|湿身|舔唇特写|下流)$")

# ---------------------------------------------------------------- 原文卡
CARD_CATS = ("身份", "年龄", "外貌", "装束", "体态", "评价")
EXPAND = ("不可展开", "可展开")
NOT_WRITTEN = "剧本未写"
SOURCE_KINDS = ("原文卡", "题材", "档位", "推断")


def read(p):
    return io.open(p, encoding="utf-8").read()


def norm(s):
    return re.sub(r"[\W_]+", "", str(s or ""), flags=re.UNICODE).lower()


def _j(xs, s="、"):
    if isinstance(xs, str):
        return xs
    return s.join(x for x in (xs or []) if x)


def card_path(P, sid):
    return os.path.join(P, "01_总表", "设计", sid + "_原文卡.md")


def list_path(P, sid):
    return os.path.join(P, "01_总表", "设计", sid + "_清单.json")


def has_new(P, sid):
    """这个状态走新流程（原文卡 + 清单）：两件有一件在就算。"""
    return os.path.isfile(card_path(P, sid)) or os.path.isfile(list_path(P, sid))


def load_list(P, sid):
    p = list_path(P, sid)
    if not os.path.isfile(p):
        return None, f"缺 01_总表/设计/{sid}_清单.json：原文卡做完后填插件词清单（40 号第十四节）"
    try:
        return json.load(io.open(p, encoding="utf-8")), ""
    except Exception as e:  # noqa: BLE001
        return None, f"{sid}_清单.json 解析失败：{e}"


# ================================================================ 拼装
def _eye(e):
    if isinstance(e, dict):
        return _j([e.get(k, "") for k in ("型", "尾", "瞳", "皮", "微动态")])
    return _j(e)


def _pair(x, keys):
    if isinstance(x, dict):
        return _j([x.get(k, "") for k in keys])
    return _j(x)


def body_sentence(b, sw, male=False):
    """⑤ 身形句。四种写法：男性五槽（MA–ME）、档位编号（女性新流程）、自由句（非人）、旧词值（回归样本）。"""
    if male and b.get("MA"):
        w = {k: _tier_word_m(k, b.get(k)) for k in MALE_SLOTS}
        if b.get("版本") == "满":
            s5 = f"{w['MA']}，{w['MB']}、{w['MC']}、{w['MD']}，{w['ME']}。"
        else:
            s5 = _j([w["MA"], w["MB"]], "，") + "。"
        extra = _j([_tier_word_m("MG", b.get("MG")), _tier_word_m("MF", b.get("MF"))], "，")
        if extra:
            s5 = s5[:-1] + "；" + extra + "。"
    elif "骨架" in b:                       # 回归样本的旧词值
        waist = ("腰" + b["腰"]) if b.get("腰") else ""
        if sw.get("⑤腰腿合并"):
            s5 = "身形" + b["骨架"] + "，" + _j([b.get("胸", ""), waist + b.get("腿", "")], "，")
        else:
            s5 = "身形" + b["骨架"] + "，" + _j([b.get("胸", ""), waist, b.get("臀胯", ""), b.get("腿", "")], "、")
        s5 += "。"
    elif b.get("句"):
        s5 = b["句"].rstrip("。") + "。"
    else:
        w = {k: _tier_word(k, b.get(k)) for k in "ABCED"}
        if b.get("版本") == "满":
            s5 = f"{w['A']}，{w['B']}、{w['C']}、{w['E']}，{w['D']}。"
        else:
            # 短版：身形{A}，{B}[，{C}][，{E}，{D}]；⑤腰腿合并 把相邻的 C、D 写成「腰细腿长」
            pick = [k for k in "BCED" if k in (b.get("写入") or ["B"])]
            items = [w[k] for k in pick]
            if sw.get("⑤腰腿合并") and "C" in pick and "D" in pick and pick.index("D") == pick.index("C") + 1:
                i = pick.index("C")
                items[i:i + 2] = [items[i] + items[i + 1]]
            s5 = _j([w["A"]] + items, "，") + "。"
    if b.get("补充句"):
        s5 = s5[:-1] + sw.get("⑤补充句接", "。") + b["补充句"].rstrip("。") + "。"
    return s5


def _tier_word(slot, code):
    codes = code if isinstance(code, list) else [code]
    return "、".join(TIERS[slot].get(c, "") for c in codes if c)


def _tier_word_m(slot, code):
    codes = code if isinstance(code, list) else [code]
    return "、".join(TIERS_M[slot].get(c, "") for c in codes if c)


def _switches(d, all_switches=False):
    raw = d.get("开关") or {}
    return dict(raw) if all_switches else {k: v for k, v in raw.items() if k in STRUCT_SWITCHES}


def locked(d, sw=None):
    """本条的三段锁死文本：(① 媒介句含插槽, ② 版式段, ⑫ 尾锚)。"""
    sw = _switches(d) if sw is None else sw
    is3 = d["线"] == "3D"
    slot = _j(d.get("材质插槽") or [], "，")
    if is3:
        med = MED3.format(slot=slot + "，" if slot else "")
        if sw.get("①布料改织物"):
            med = med.replace("布料有真实的纤维", "织物有真实的纤维")
    else:
        med = MEDR.format(slot="，" + slot if slot else "")
    return med, BOARD.format(name=d["名"], sp=" " if is3 else ""), (TAIL3 if is3 else TAILR)


def assemble(d, all_switches=False, fixed=True):
    """按 40 号句式拼正向画报。all_switches=True 只给回归对照用（读全部 21 个开关）。

    fixed=False 只给回归用：7 条样本是 12-05 以前的画报，没有 ④ 后的固定字段 NO_FLUSH。
    """
    sw = _switches(d, all_switches)
    med, board, tail = locked(d, sw)
    opt = d.get("可选句") or {}
    out = [med, board]
    if opt.get("三格同衣"):
        out.append(OPT_SAME_SUIT)
    # ③
    p = d["③"]
    out.append(f"{p['年龄']}的{p['身份']}" + (f"，{p['定位']}" if p.get("定位") else "") + "。")
    # ④
    a = d["④"]
    eye = a.get("眼", [])
    parts = {"发": _j(a.get("发", [])), "非人": _j(a.get("非人", [])), "肤": _j(a.get("肤", [])),
             "眼": _eye(eye) if isinstance(eye, dict) else _j(eye, sw.get("④眼内接", "、")),
             "鼻": _pair(a.get("鼻", []), ("梁", "头")), "唇": _pair(a.get("唇", []), ("形", "色", "微动态"))}
    sup = a.get("补充") or []
    for i, s in enumerate(sup):
        parts[f"补充{i}"] = _j(s)
    if a.get("须"):                       # 男性的胡须（46 号 3.1）：唇之后、补充之前
        parts["须"] = _j(a["须"]) if isinstance(a["须"], list) else a["须"]
    order = sw.get("④顺序") or (["发", "非人", "肤", "眼", "鼻", "唇", "须"] + [f"补充{i}" for i in range(len(sup))])
    out.append(_j([parts.get(k, "") for k in order], "，") + "。")
    if fixed:
        out.append(NO_FLUSH)
    # ⑤
    out.append(body_sentence(d["⑤"], sw, d.get("性别") == "男" and not d.get("非人")))
    # ⑥
    if d.get("⑥"):
        out.append(_j(d["⑥"], "，") + "。")
    # ⑦
    c = d["⑦"]
    dens = c["密度"] if c.get("密度") == XIANXIA_DENS else "装饰" + c.get("密度", "")
    feat = _j(c.get("设计特征") or [], "，")
    cut_items = list(c.get("剪裁结构") or []) + ([c["标注件"]] if c.get("标注件") else [])
    if sw.get("⑦版式") == LAYOUT_COLOR_LAST:
        s7 = (f"一身{c['品类']}，{_j(c.get('主色'), '与')}为主、{_j(c.get('装饰'), '，')}，"
              f"{dens}、{_j(cut_items, '，')}")
    else:
        if sw.get("⑦起首") == "身披":
            head = "身披" + c["品类"]
        elif sw.get("⑦单色无为主") or len(c.get("主色") or []) < 2:
            head = "一身" + _j(c.get("主色") or [], "") + c["品类"]
        else:
            head = f"一身{_j(c['主色'], '与')}为主的{c['品类']}"
        if c.get("定性"):
            head += sw.get("⑦定性接", "：") + c["定性"]
        cut = _j(cut_items, sw.get("⑦剪裁结构接", "、"))
        if cut and sw.get("⑦剪裁前缀"):
            cut = sw["⑦剪裁前缀"] + cut
        cells = {"剪裁结构": cut, "材质": c.get("材质", ""), "装饰": _j(c.get("装饰"), "，")}
        seq = sw.get("⑦顺序") or ["剪裁结构", "材质", "装饰"]
        sep = sw.get("⑦格间接", "，")
        body = _j([cells[k] for k in seq if k in cells], sep)
        if sw.get("⑦特征在密度前") and feat:
            body, feat_after = _j([body, feat], "，"), ""
        else:
            feat_after = feat
        joint = "。" if sw.get("⑦密度单独成句") else "，"
        s7 = _j([head, body], sep) + joint + dens + (("，" + feat_after) if feat_after else "")
    anchors = list(d.get("⑧") or [])
    if sw.get("⑧并入⑦") and anchors:
        s7 += "，" + anchors.pop(0)
    nine = d.get("⑨") or {}
    shoe, leg = nine.get("鞋", ""), nine.get("腿", "")
    if sw.get("⑨并入⑦") and shoe and not anchors:
        out.append(s7 + "；" + shoe + "。")
        shoe = ""
    else:
        out.append(s7 + "。")
    for x in anchors:
        out.append(x.rstrip("。") + "。")
    # ⑨
    if shoe and leg and sw.get("⑨鞋腿接"):
        out.append(shoe + sw["⑨鞋腿接"] + "腿上是" + leg + "。")
    else:
        if shoe:
            out.append(shoe + "。")
        if leg:
            out.append("腿上是" + leg + "。")
    # ⑩
    t = d.get("⑩")
    if t:
        out.append(f"眼睑半垂，视线从{t['视线从']}往上抬，{t['比喻']}；重心压在一条腿上、胯{t.get('胯', '')}送出去，"
                   f"一侧肩下沉{sw.get('⑩肩颈接', '，')}脖子侧向拉长；嘴角有一点笑，但笑不到眼睛。")
    elif d.get("性别") == "男" and not d.get("非人"):
        # 男性不套 ⑩ 的骨架（胯送出去、嘴角带笑与男频禁区冲突，见 46 号第十节）。
        # 这里只钉三视图的站姿：2026-12-07 试跑《钓系娇娇》，不写这句三格全插兜。
        out.append("三视图三格的双臂自然垂在身侧，手不插兜、不叉腰、不扶腰，也不交叠在身前。")
    # ⑪
    q = d["⑪"]
    out.append(f"整个人{q[0]}、{q[1]}" + sw.get("⑪第三拍接", "、") + f"{q[2]}。")
    out.append(tail)
    return "".join(out)


def variable_part(text, d):
    """去掉锁死段后的角色段（③–⑪），给数字 / 指令词检查用。"""
    for lock in locked(d) + (OPT_SAME_SUIT, NO_FLUSH):
        text = text.replace(lock, "", 1)
    return text


# ================================================================ 42 号：题材条目、禁写、身形候选
OLD_THEME = {"都市豪门、甜宠": ["都市豪门"], "仙侠、修真、古风": ["仙门·仙侠修真"],
             "悬疑、犯罪、年代": ["悬疑·刑侦·犯罪"], "男频战神、爽剧": ["都市男频爽剧"],
             "萌宝、团宠": ["萌宝·团宠"], "都市高武": ["都市高武·异能"],
             "都市异能、玄幻、赛博": ["赛博·星际科幻", "东方玄幻大陆"], "古装宫斗、权谋": ["宫斗·后宫"],
             "世情、家庭、农村": ["精致居家", "现代乡村·种田·赶海"]}
_LIB = {}


def lib42():
    """{编号: {"name": 条目名, "body": 正文, "shapes": [身形候选组合名]}}"""
    if _LIB:
        return _LIB
    if not os.path.isfile(LIB42):
        return _LIB
    lines = read(LIB42).splitlines()
    cur = None
    for ln in lines:
        m = re.match(r"^###\s+(\d+)\s+(.+?)\s*$", ln)
        if m and 1 <= int(m.group(1)) <= 29:
            cur = int(m.group(1))
            _LIB[cur] = {"name": re.split(r"[（(]", m.group(2))[0].strip(), "body": [], "shapes": []}
            continue
        if ln.startswith("### ") or ln.startswith("## "):
            cur = None
            continue
        if cur:
            _LIB[cur]["body"].append(ln)
    for ln in lines:                       # 总表：| # | 视觉世界 | 设计语言 | 密度区间 | 身形候选 | 张力候选 |
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 6 and cells[0].isdigit() and int(cells[0]) in _LIB:
            cell = cells[4]
            _LIB[int(cells[0])]["shapes"] = (list(COMBOS) if "全部五种" in cell
                                             else [c for c in COMBOS if c in cell])
    for v in _LIB.values():
        v["body"] = "\n".join(v["body"])
    return _LIB


def resolve_theme(name):
    """题材名 → [(编号, 条目名)]。认 42 号条目名、16 号旧名、互相包含。"""
    name = (name or "").strip()
    if not name:
        return []
    lib = lib42()
    exact = [(n, v["name"]) for n, v in lib.items() if v["name"] == name]
    if exact:
        return exact
    if name in OLD_THEME:
        return [(n, v["name"]) for t in OLD_THEME[name] for n, v in lib.items() if v["name"] == t]
    return [(n, v["name"]) for n, v in lib.items() if len(name) >= 2 and (name in v["name"] or v["name"] in name)]


def _ban_line(body):
    m = re.search(r"\*\*禁写\*\*(?:（[^）]*）)?[：:]\s*(.+)", body)
    if not m:
        m = re.search(r"禁写[：:]\s*(.+)", body)
    return m.group(1).strip() if m else ""


def _split_dun(s):
    """按顿号切，括号里的顿号不切（如「现代配饰（智能手表、美甲贴钻）」）。"""
    out, buf, depth = [], "", 0
    for ch in s:
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        if ch == "、" and depth == 0:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    out.append(buf)
    return [x.strip() for x in out if x.strip()]


def theme_bans(num, branch="", depth=0):
    lib = lib42()
    if num not in lib or depth > 3:
        return []
    text = _ban_line(lib[num]["body"])
    if not text:
        return []
    if re.search(r"支——", text):                   # 18 号两支：暗黑支——…；民俗支同都市灵异
        parts = [x.strip() for x in re.split(r"[；;]", text.split("。")[0]) if x.strip()]
        want = [x for x in parts if branch and x.startswith(branch)] or parts[:1]
        text = re.sub(r"^\S{1,4}支(——)?", "", want[0])
    first = text.split("。")[0].strip()
    m = re.match(r"^同(.+?)(?:[，,]另加(.+))?$", first)
    if m:
        refs = resolve_theme(m.group(1).strip())
        items = theme_bans(refs[0][0], depth=depth + 1) if refs else []
        if m.group(2):
            items += _split_dun(m.group(2))
        return items
    # 括号里是说明（「兽脸（兽特征只留耳、尾、鳞这类锚点）」）就去掉，免得把耳、尾、鳞写进负面；举例（「现代配饰（智能手表…）」）保留
    return [re.sub(r"（[^）]*(?:只|这类|例外)[^）]*）", "", x).strip() for x in _split_dun(first)]


# ================================================================ 原文卡
def parse_card(path):
    rows = []
    for ln in read(path).splitlines():
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 5 or cells[0] == "集" or set("".join(cells)) <= set("-: "):
            continue
        cat = next((c for c in CARD_CATS if c in cells[2]), "")
        rows.append({"集": cells[0], "原句": cells[1], "类": cat, "类原文": cells[2],
                     "插槽": cells[3], "展开": cells[4]})
    return rows


def card_errs(P, sid, rows=None):
    p = card_path(P, sid)
    if not os.path.isfile(p):
        return [f"缺 01_总表/设计/{sid}_原文卡.md：原文卡不存在，清单不许开工（待完成计划 P1）"]
    rows = parse_card(p) if rows is None else rows
    if not rows:
        return [f"{sid}_原文卡.md 没有表格行：表头「集 | 原句 | 类 | 对应插槽 | 可展开度」"]
    errs = []
    sp = os.path.join(P, "00_剧本.txt")
    script = norm(read(sp)) if os.path.isfile(sp) else ""
    for i, r in enumerate(rows, 1):
        tag = f"原文卡第 {i} 行"
        if not r["类"]:
            errs.append(f"{tag}「类」不合法：{r['类原文'] or '空'}（只认 ①身份 ②年龄 ③外貌 ④装束 ⑤体态 ⑥评价）")
        if NOT_WRITTEN in r["原句"]:
            continue
        if r["展开"] not in EXPAND:
            errs.append(f"{tag}「可展开度」只能是 不可展开 / 可展开：{r['展开'] or '空'}")
        elif r["展开"] == "可展开" and len(norm(r["原句"])) <= 4:
            errs.append(f"{tag} 原句只有一个词「{r['原句']}」却标「可展开」：一个词只能是「不可展开」")
        if script and norm(r["原句"]) not in script:
            errs.append(f"{tag} 原句在 00_剧本.txt 里找不到（要逐字照抄）：{r['原句'][:30]}")
    miss = [c for c in CARD_CATS if not any(r["类"] == c for r in rows)]
    if miss:
        errs.append(f"原文卡缺类 {miss}：空类也要写一行「剧本未写」")
    return errs


# ================================================================ 清单门禁
def _src(d, key):
    return str((d.get("来源") or {}).get(key) or "").strip()


def _src_errs(d, key, rows, need_card=False):
    v = _src(d, key)
    if not v:
        return [f"「{key}」缺来源（原文卡:行号 / 题材:条目 / 档位:组合 / 推断:依据句）"]
    kind, _, note = v.partition(":")
    if not _:
        kind, _, note = v.partition("：")
    kind, note = kind.strip(), note.strip()
    if kind not in SOURCE_KINDS:
        return [f"「{key}」来源值不合法「{v}」：只认 原文卡 / 题材 / 档位 / 推断"]
    if need_card and kind != "原文卡":
        return [f"「{key}」写了结构词，来源只能是原文卡（剧本没写就空着，交给模型设计）"]
    if kind == "原文卡":
        nums = [int(x) for x in re.findall(r"\d+", note)]
        if not nums:
            return [f"「{key}」来源是原文卡，要写行号（如 原文卡:3,5）"]
        bad = [n for n in nums if not 1 <= n <= len(rows)]
        if bad:
            return [f"「{key}」引用的原文卡行号 {bad} 不存在（卡上共 {len(rows)} 行）"]
    elif kind == "推断" and len(norm(note)) < 8:
        return [f"「{key}」来源是推断，要写一句依据（不少于 8 字）"]
    elif not note:
        return [f"「{key}」来源是{kind}，要写{'条目名' if kind == '题材' else '组合名或编号'}"]
    return []


def _card_rows_of(d, key, rows):
    v = _src(d, key)
    if not v.startswith("原文卡"):
        return []
    return [rows[n - 1] for n in (int(x) for x in re.findall(r"\d+", v)) if 1 <= n <= len(rows)]


def _struct_hits(item):
    if any(item.strip() == c for c in CUT_DEGREE):
        return []
    rest = item
    for c in CUT_DEGREE:
        rest = rest.replace(c, "")
    hits = []
    for w in STRUCT_WORDS:
        if w in rest:
            hits.append(w)
            rest = rest.replace(w, "")
    return hits


def body_errs(b, d):
    errs = []
    male = d.get("性别") == "男" and not d.get("非人")
    female = not male and not d.get("非人")
    if b.get("句"):
        if male:
            errs.append("⑤ 男性角色不写自由句：选 MA/MB/MC/MD/ME 五槽（46 号 1.1）")
        elif female:
            errs.append("⑤ 女性角色不许写自由句：五槽 A/B/C/E/D 都要选编号（40 号 6.2）")
        return errs
    if male:
        for k in MALE_SLOTS:
            v = b.get(k)
            codes = v if isinstance(v, list) else [v]
            if not v or any(c not in TIERS_M[k] for c in codes):
                errs.append(f"⑤ {k} 槽没选或编号不对：{v or '空'}（只认 {'/'.join(TIERS_M[k])}，46 号 1.1）")
        for k in ("MF", "MG"):
            if b.get(k):
                v = b[k]
                codes = v if isinstance(v, list) else [v]
                if any(c not in TIERS_M[k] for c in codes):
                    errs.append(f"⑤ {k} 编号不对：{v}（只认 {'/'.join(TIERS_M[k])}，46 号 2.1/2.2）")
        if b.get("版本", "短") not in ("短", "满"):
            errs.append("⑤ 版本只能是 短 / 满")
        return errs
    for k in "ABCED":
        v = b.get(k)
        codes = v if isinstance(v, list) else [v]
        if not v or any(c not in TIERS[k] for c in codes):
            errs.append(f"⑤ {k} 槽没选或编号不对：{v or '空'}（只认 {'/'.join(TIERS[k])}）")
    if errs:
        return errs
    bs = b["B"] if isinstance(b["B"], list) else [b["B"]]
    if "B5" in bs and not ({"B3", "B4"} & set(bs)):
        errs.append("⑤ B5 只能叠在 B3/B4 后面，不单独用")
    codes = {b["A"], b["C"], b["E"], b["D"], *bs}
    lead = d.get("角色级", "主要") == "主要"
    if b["D"] == "D1" and lead:
        errs.append("⑤ 主要角色腿档 D2 起，D1 只给功能性配角（40 号 6.3-1）")
    if "B1" in bs and (b["A"] != "A2" or (lead and not d.get("少女感"))):
        errs.append("⑤ B1 只给少女感角色，且必须配 A2（40 号 6.3-2）")
    if b["A"] == "A5" and (b["C"] == "C1" or b["D"] == "D1"):
        errs.append("⑤ A5 必须配 C2 以上 + D2 以上（40 号 6.3-3）")
    if b["A"] == "A1" and (b["D"] != "D3" or lead):
        errs.append("⑤ A1 只给少女感配角，且必须配 D3（40 号 6.2 / 6.3-3）")
    for combo in BANNED_COMBOS:
        if combo <= codes:
            errs.append(f"⑤ 禁用组合 {'+'.join(sorted(combo))}（40 号 6.3-4）")
    if b.get("组合"):
        want = COMBOS.get(b["组合"])
        got = (b["A"], [x for x in bs if x != "B5"][0] if [x for x in bs if x != "B5"] else "", b["C"], b["E"], b["D"])
        if not want:
            errs.append(f"⑤ 组合名「{b['组合']}」不在 40 号 6.4：{'/'.join(COMBOS)}")
        elif tuple(got) != want:
            errs.append(f"⑤ 组合「{b['组合']}」应为 {'/'.join(want)}，清单写的是 {'/'.join(got)}")
    if b.get("版本", "短") not in ("短", "满"):
        errs.append("⑤ 版本只能是 短 / 满")
    if b.get("版本", "短") == "短":
        pick = b.get("写入") or ["B"]
        if not pick or any(k not in "BCED" for k in pick):
            errs.append(f"⑤ 短版「写入」只能从 B/C/E/D 里选：{pick}")
    return errs


def list_errs(d, rows, theme=""):
    """清单本身的门禁（不含拼出来以后的整条检查）。"""
    errs = []
    if d.get("线") not in LINES:
        errs.append(f"「线」只能是 3D / 实拍：{d.get('线') or '空'}")
    for k in ("名", "③", "④", "⑤", "⑦", "⑪"):
        if not d.get(k):
            errs.append(f"清单缺「{k}」")
    if errs:
        return errs
    nums = resolve_theme(d.get("题材") or theme)
    tname = nums[0][1] if len(nums) == 1 else ""
    if not d.get("题材"):
        errs.append("清单缺「题材」：写 42 号条目名")
    elif not nums:
        errs.append(f"题材「{d['题材']}」在 42 号里找不到")
    elif len(nums) > 1:
        errs.append(f"题材「{d['题材']}」对到多条 {[x[1] for x in nums]}：写 42 号条目全名")
    if theme and tname:
        cand = [x[1] for x in resolve_theme(theme)]
        if cand and tname not in cand:
            errs.append(f"清单题材「{tname}」与 _config.json.theme「{theme}」不一致：先回 42 号判题材")

    # 来源（非空格才要）
    plain = [("材质插槽", d.get("材质插槽")), ("③", d.get("③")), ("④", d.get("④")), ("⑤", d.get("⑤")),
             ("⑥", d.get("⑥")), ("⑧", d.get("⑧")), ("⑨", any((d.get("⑨") or {}).values())),
             ("⑩", d.get("⑩")), ("⑪", d.get("⑪"))]
    c = d["⑦"]
    plain += [("⑦." + k, c.get(k)) for k in ("主色", "品类", "定性", "材质", "装饰", "密度", "设计特征", "标注件")]
    for key, val in plain:
        if val:
            errs += _src_errs(d, key, rows)
    cut = [x for x in (c.get("剪裁结构") or []) if x]
    struct = {x: _struct_hits(x) for x in cut}
    if cut:
        errs += _src_errs(d, "⑦.剪裁结构", rows, need_card=any(struct.values()))
        ref = "".join(r["原句"] for r in _card_rows_of(d, "⑦.剪裁结构", rows))
        for item, hits in struct.items():
            for w in hits:
                if not any(a in ref for a in STRUCT_ALIAS.get(w, (w,))):
                    errs.append(f"⑦ 形制格「{item}」的结构词「{w}」在引用的原文卡原句里没有：剧本没写就删掉")
    # 定性里也不许夹带结构词
    for w in _struct_hits(c.get("定性", "")):
        ref = "".join(r["原句"] for r in _card_rows_of(d, "⑦.定性", rows))
        if not any(a in ref for a in STRUCT_ALIAS.get(w, (w,))):
            errs.append(f"⑦ 定性句夹带结构词「{w}」，原文卡里没有")

    # ③
    p = d["③"]
    if not p.get("年龄") or not p.get("身份"):
        errs.append("③ 人物句要有年龄和身份")
    # ④
    a = d["④"]
    for k in ("发", "肤", "眼", "鼻", "唇"):
        if not a.get(k):
            errs.append(f"④ 缺「{k}」（发、肤、眼、鼻、唇五项齐）")
    e, n, lip = a.get("眼"), a.get("鼻"), a.get("唇")
    if e and not isinstance(e, dict):
        errs.append("④ 眼要写成 {型, 尾, 瞳, 皮, 微动态}，门禁才能逐项查")
    elif e:
        if not e.get("瞳"):
            errs.append("④ 瞳色必写（40 号第五节）")
        if sum(1 for k in ("型", "尾", "瞳", "皮") if e.get(k)) < 2:
            errs.append("④ 眼在眼型 / 眼尾 / 瞳色 / 眼皮里至少给两样")
    if n and not (isinstance(n, dict) and n.get("梁") and n.get("头")):
        errs.append("④ 鼻要给「鼻梁 + 鼻头」两样，写成 {梁, 头}")
    moves = [x for x in ((e or {}).get("微动态") if isinstance(e, dict) else "",
                         (lip or {}).get("微动态") if isinstance(lip, dict) else "") if x]
    if len(moves) > 1:
        errs.append("④ 微动态全串只放一处（眼或唇）")
    # ⑤
    errs += body_errs(d["⑤"], d)
    b = d["⑤"]
    male = d.get("性别") == "男" and not d.get("非人")
    if not male and tname and b.get("组合") and lib42():
        shapes = next((v["shapes"] for v in lib42().values() if v["name"] == tname), [])
        if shapes and b["组合"] not in shapes:
            errs.append(f"⑤ 组合「{b['组合']}」不在「{tname}」的身形候选 {shapes} 里（42 号）")
    elif (not male and tname and not b.get("组合") and not b.get("句") and not _src(d, "⑤").startswith("原文卡")
          and next((v["shapes"] for v in lib42().values() if v["name"] == tname), [])):
        errs.append(f"⑤ 没写组合名：从「{tname}」的身形候选里选（剧本写了体态时来源标原文卡）")
    # ⑦
    if not c.get("品类"):
        errs.append("⑦ 缺品类")
    if tname in MODERN_THEMES and not d.get("素"):
        if not (d.get("⑧") or []) and not (c.get("装饰") or []):
            errs.append("画报只剩一件衣服：现代题材的层比古装少，剧情锚点与着装段装饰两样都空，"
                        "画面就没有第二个可看的东西。补一个落在锁骨到胸口之间的物件或一处装饰；"
                        "确实该素（清贫、囚服、落魄）就在清单写 \"素\": \"理由\"")
    if not c.get("主色") and (d.get("开关") or {}).get("⑦起首") != "身披":
        errs.append("⑦ 缺主色")
    dens = c.get("密度", "")
    if tname == THEME_XIANXIA:
        if dens != XIANXIA_DENS:
            errs.append(f"⑦ 仙侠不用五档密度，密度格写「{XIANXIA_DENS}」（42 号四-5）")
    else:
        lvl = next((k for k, v in DENSITY.items() if v == dens), 0)
        if not lvl:
            errs.append(f"⑦ 密度「{dens or '空'}」不在五档原词里（40 号 8.2）")
        elif tname == THEME_DIVINE and lvl == 1:
            errs.append("⑦ 神职·天使密度用 2–5 档")
        basis = c.get("密度依据") or {}
        for k in ("世界观", "剧情"):
            if len(norm(basis.get(k, ""))) < 6:
                errs.append(f"⑦ 密度依据缺「{k}」一句（不设默认档，两条依据各写一句）")
    feats = [x for x in (c.get("设计特征") or []) if x]
    if len(feats) > 1:
        errs.append(f"⑦ 设计特征只写一条，当前 {len(feats)} 条")
    for f in feats:
        if f not in FEATURES and not _src(d, "⑦.设计特征").startswith("原文卡"):
            errs.append(f"⑦ 设计特征「{f}」不在 42 号四-1 表里")
        elif FEATURES.get(f) and c.get("主机制") and c["主机制"] != FEATURES[f]:
            errs.append(f"⑦ 设计特征「{f}」对应主机制「{FEATURES[f]}」，清单写的是「{c['主机制']}」")
    if c.get("主机制") and c["主机制"] not in MECHANISMS:
        errs.append(f"⑦ 主机制只认 {'/'.join(MECHANISMS)}")
    mark = c.get("标注件", "")
    if mark and mark != MARK_A and mark not in MARK_B and not _src(d, "⑦.标注件").startswith("原文卡"):
        errs.append(f"⑦ 标注件只认写法 A「{MARK_A}」或 B 的三个位置词之一；剧本写了就标原文卡")
    if mark and d.get("角色级") != "主要" and d.get("未成年"):
        errs.append("⑦ 未成年角色不用标注件")
    # ⑧–⑪
    if len(d.get("⑧") or []) > 2:
        errs.append(f"⑧ 剧情锚点最多 2 个（光效算一个），当前 {len(d['⑧'])}")
    if len(d.get("材质插槽") or []) > 2:
        errs.append("① 材质插槽最多两项")
    q = d.get("⑪") or []
    if len(q) != 3 or not all(q):
        errs.append("⑪ 气质收尾要三拍")
    t = d.get("⑩")
    if t and not (t.get("视线从") and t.get("比喻")):
        errs.append("⑩ 姿态句要有「视线从」和「比喻」，不写就整格留 null")
    # 负面补充
    extra = [x for x in (d.get("负面补充") or []) if x]
    style = [x for x in extra if STYLE_NEG.search(x)]
    if style:
        errs.append(f"负面补充写了画风词 {style}：会把画风锚进来（40 号 2.1）")
    defect = [x for x in extra if any(w in x for w in BODY_DEFECT)]
    if defect:
        errs.append(f"负面补充写了身材缺陷词 {defect}：负向写出来同样会被画进去（40 号 6.3-5）")
    return errs


def text_errs(text, d):
    """拼出来以后的整条检查：禁词、位置词、数字、指令词、字数。"""
    import check_prompts as CP     # 审核词表只在 check_prompts 维护一份
    errs = []
    hits = [w for w in BAN_ANY if w in text]
    if hits:
        errs.append(f"含 40 号禁词 {hits}：改清单（竖瞳→「X色的眼睛」，脚尖离地→删）")
    errs += CP.moderation_errs(text)
    nb = [w for w in MARK_B if w in text]
    if len(nb) > 1:
        errs.append(f"标注件 B 写法每条只许一个位置词，当前 {nb}（三句叠进同一条会被审核拦）")
    var = variable_part(text, d)
    m = NUMERIC.search(var)
    if m:
        errs.append(f"角色段出现数字或尺寸「{m.group(0)}」：程度只靠副词（40 号 6.3-6、T0-6）")
    m = IMPERATIVE.search(var)
    if m:
        errs.append(f"角色段出现指令词「{m.group(0)}」：全是陈述句（T0-4）")
    cap = CAP.get(d["线"], 800)
    if len(text) > cap:
        errs.append(f"画报 {len(text)} 字，超过{d['线']}上限 {cap}：先砍 ⑩，再砍 ⑧，不许砍锁死段")
    return errs


# 男性负面：只放风格与品类，不放身材缺陷与脸型（40 号 6.3-5：负向同样会被画进去）
MALE_BANS = ("女式收腰剪裁", "解剖图式肌肉", "偶像妆面")


def negative(d, theme=""):
    nums = resolve_theme(d.get("题材") or theme)
    bans = theme_bans(nums[0][0], d.get("支", "")) if len(nums) == 1 else []
    drop = set(d.get("禁写放开") or [])
    if d.get("性别") == "男" and not d.get("非人"):
        bans = list(bans) + list(MALE_BANS)
    items = [x for x in bans if x not in drop] + [x for x in (d.get("负面补充") or []) if x]
    items = [x for x in items if not NEG_PLATFORM_DROP.match(x)]
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def poster(P, sid, cfg=None):
    """门禁 + 拼装。返回 (正向画报, 负面词列表, 错误列表)；有错时正向仍尽量拼出来供查看。"""
    errs = card_errs(P, sid)
    rows = parse_card(card_path(P, sid)) if os.path.isfile(card_path(P, sid)) else []
    d, err = load_list(P, sid)
    if err:
        return "", [], errs + [err]
    if cfg is None:
        cp = os.path.join(P, "_config.json")
        cfg = json.load(io.open(cp, encoding="utf-8")) if os.path.isfile(cp) else {}
    theme = cfg.get("theme") or ""
    errs += list_errs(d, rows, theme)
    style = (cfg.get("style_overrides") or {}).get(sid) or cfg.get("style")
    want = {"3d": "3D", "real": "实拍"}.get(style)
    if want and d.get("线") and d["线"] != want:
        errs.append(f"清单「线」是 {d['线']}，项目风格是 {want}")
    try:
        text = assemble(d)
    except Exception as e:  # noqa: BLE001
        return "", [], errs + [f"清单缺格，拼不出来：{type(e).__name__} {e}"]
    errs += text_errs(text, d)
    neg = negative(d, theme)
    if len(neg) > 40:
        errs.append(f"负面 {len(neg)} 条，超过 40 条")
    return text, neg, errs


def poster_text(P, sid, cfg=None):
    """build_jobs 用：门禁不过直接退出；过了返回正向 + 负面行（负面行不计字数）。"""
    text, neg, errs = poster(P, sid, cfg)
    if errs:
        sys.exit(f"⛔ {sid} 画报清单门禁未过，未编译任何作业：\n  - " + "\n  - ".join(errs))
    return text + ("\n禁止：" + "，".join(neg) + "。" if neg else "")


def gate_errs(P, sid):
    """check_tension.design_errs 走新流程时调这里。"""
    return poster(P, sid)[2]


def list_items(P, sid):
    """inspector 的 C 节核对项：原文卡给的形制、剧情锚点、身形档位。"""
    d, err = load_list(P, sid)
    if err:
        return []
    out = []
    b = d.get("⑤") or {}
    if b.get("A"):
        out.append("身形档位：" + "/".join(str(b.get(k)) for k in "ABCED") + (f"（{b['组合']}）" if b.get("组合") else ""))
    for x in ((d.get("⑦") or {}).get("剪裁结构") or []):
        out.append("形制：" + x)
    if (d.get("⑦") or {}).get("标注件"):
        out.append("标注件：" + d["⑦"]["标注件"])
    for x in d.get("⑧") or []:
        out.append("剧情锚点：" + x)
    return out


def skin(P, sid):
    d, err = load_list(P, sid)
    return "" if err else _j(((d.get("④") or {}).get("肤")) or [])


# ================================================================ 回归
def regress():
    L = json.load(io.open(os.path.join(REG_DIR, "lists.json"), encoding="utf-8"))
    S = json.load(io.open(REG_SAMPLES, encoding="utf-8"))
    exact, worst, rep = 0, 1.0, []
    for i, k in enumerate(REG_ORDER):
        got = assemble(L[k], fixed=False)
        sm = difflib.SequenceMatcher(None, S[i], got, autojunk=False)
        r = sm.ratio()
        worst = min(worst, r)
        exact += got == S[i]
        ops = [(t, S[i][a:b], got[c:e]) for t, a, b, c, e in sm.get_opcodes() if t != "equal"]
        rep.append(f"== {k}  相似度 {r:.4f}  差异 {len(ops)}  {'【逐字一致】' if got == S[i] else ''}  {len(got)} 字")
        rep += [f"   {t:7s} 原「{x}」 → 拼「{y}」" for t, x, y in ops]
    print("\n".join(rep))
    ok = exact >= 2 and round(worst, 4) >= 0.9935      # P10 报告的 0.9935 是四位小数取整值
    print(f"\n回归（只开 11 个结构开关，标点默认）：逐字一致 {exact}/7，最低相似度 {worst:.4f} —— "
          + ("✓ 与 P10 实测一致" if ok else "✗ 偏离 P10 实测（应 ≥2/7、≥0.9935）"))
    return 0 if ok else 1


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.path.insert(0, HERE)
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--sid")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--regress", action="store_true")
    a = ap.parse_args()
    if a.regress:
        return regress()
    if not a.project or not (a.sid or a.all):
        ap.error("给 --project 和 --sid（或 --all），或给 --regress")
    P = os.path.abspath(a.project)
    sids = ([a.sid] if a.sid else
            sorted(os.path.basename(x)[:-len("_清单.json")]
                   for x in glob.glob(os.path.join(P, "01_总表", "设计", "*_清单.json"))))
    if not sids:
        print("没有清单：01_总表/设计/<sid>_清单.json", file=sys.stderr)
        return 2
    bad = 0
    for sid in sids:
        text, neg, errs = poster(P, sid)
        print(f"\n{'✗' if errs else '✓'} {sid}  {len(text)} 字" + (f"｜负面 {len(neg)} 条" if neg else ""))
        for e in errs:
            print("  - " + e)
        if text and a.sid:
            print("\n" + text + ("\n禁止：" + "，".join(neg) + "。" if neg else ""))
        if not errs:
            out = os.path.join(P, "_jobs", "poster", sid + ".txt")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            io.open(out, "w", encoding="utf-8", newline="\n").write(
                text + ("\n禁止：" + "，".join(neg) + "。" if neg else ""))
        bad += bool(errs)
    print(f"\n合计 {len(sids)}，通过 {len(sids) - bad}，不通过 {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
