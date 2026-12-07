#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""角色资产设计门禁（P7 起两条路），以及跨 p2/p3a/p3b 的保留块。

新流程（2026-12-06 起，默认）：01_总表/设计/<sid>_原文卡.md + <sid>_清单.json。
  门禁全部在 assemble_poster.py：原文卡六类齐且逐字可查、清单来源合法、⑤ 五槽与底线、④ 下限、
  ⑦ 结构词有原句、密度两条依据、设计特征 ≤1、⑧ ≤2、禁词、位置词、字数上限。
  另查跨角色主机制重复。画报由脚本拼，不再核对 02 正向里有没有锚点。
旧流程（兼容 12-06 以前的项目）：01_总表/设计/<sid>.md 设计定稿（a–f 节、B 节启用时查可解关 / 正在失败 / 落点）。
  一个状态只要有原文卡或清单之一，就按新流程判；两样都没有、只有旧定稿时才走旧流程。

用法：
  python -I -X utf8 check_tension.py --project <项目目录> --sids C001-1,C002-1
  python -I -X utf8 check_tension.py --project <项目目录>                 # 全部已有定稿
  python -I -X utf8 check_tension.py <02提示词文件> [更多文件...]          # 自动推项目与 sid

退出码：0 全过；1 有不合格；2 参数或路径错误。
"""
import argparse
import glob
import io
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

PARTS = ("胸", "腰", "臀", "腿", "胯", "脚", "耻骨")
MECHANISMS = ("结构延迟", "覆盖错位", "材料诚实", "功能让路", "负重可见", "未完成", "等级僭越")
BASE_FIELDS = (
    "题材", "定性", "肤色", "材质语言", "配色", "光位", "形状语言", "目标剪影",
    "服装拆解", "分件总数", "姿态基线", "连续性锁定句", "可画性", "三视图一致性",
)
STRONG_CLOSE = re.compile(
    r"缝死|扣死|系死|锁死|焊死|封死|钉死|系牢|扣牢|不可解|无法解开|永久固定|永久闭合|"
    r"取消开衩|开衩取消|物理上不可能露|完全不可能露|开衩(?:内|里|以内)(?:永远|始终|只)?(?:是|为)(?:内衬裙|布)"
)
WEAK_CLOSE = re.compile(r"不开口|无开口|没有开口|扣到顶|扣到最上一颗|全部扣好|完全闭合")
# 上胸缘压暗会把胸读成两块石头（2026-12-01 用户令）。暗部只许放在胸下缘与外侧。
CHEST_SHADOW = re.compile(r"(上胸|胸前|胸口)[^。；\n]{0,14}(?<!不)(?<!不要)(暗部|阴影|压暗|落暗|压黑)")
PHYSICAL = re.compile(
    r"绷|撑|顶|压|偏|歪|滑|脱|松|移|卷|翻|张|拉|陷|凸|暗|亮|高光|痕|褶|缝|离|露|"
    r"挡|遮|垂|磨|断|缺|错位|变形|离地|回弹|受力|托起|收进|松开|解开|打开|撕裂|毛边"
)
VIEWS = ("正面", "侧面", "背面")
PART_ALIAS = {
    "胸": re.compile(r"胸|前襟|领口|扣眼|乳"),
    "腰": re.compile(r"腰|肋下|省道"),
    "臀": re.compile(r"臀|后摆|后腰"),
    "腿": re.compile(r"腿|膝|裙摆|袜口|开衩"),
    "胯": re.compile(r"胯|髂|髋|大转子|裙腰"),
    "脚": re.compile(r"脚|踝|足|鞋|跟|趾"),
    "耻骨": re.compile(r"耻骨|髋骨下方|裆缝|布从这里分开|前裙片|裙腰以下"),
}


def read(path):
    return io.open(path, encoding="utf-8").read()


def sections(md):
    out, cur = {}, None
    for line in md.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1).strip()
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def block(text):
    m = re.search(r"```[^\n]*\n(.*?)```", text, re.S)
    return (m.group(1) if m else text).strip()


def norm(text):
    return re.sub(r"[\W_]+", "", str(text or ""), flags=re.UNICODE).lower()


def _clean_line(line):
    line = re.sub(r"^\s*[-+]\s+", "", line.strip())
    return line.replace("**", "").strip()


def field_values(text, label):
    out = []
    rx = re.compile(r"^" + re.escape(label) + r"\s*[：:]\s*(.*)$")
    for raw in text.splitlines():
        m = rx.match(_clean_line(raw))
        if m:
            out.append(m.group(1).strip())
    return out


def field(text, label, default=""):
    vals = field_values(text, label)
    return vals[0] if vals else default


def payload(value):
    """把「首项｜部位：胸｜锚点：……」读成字典，首项放在 _first。"""
    parts = [x.strip() for x in str(value or "").split("｜")]
    out = {"_first": parts[0] if parts else ""}
    for part in parts[1:]:
        k, sep, v = part.partition("：")
        if not sep:
            k, sep, v = part.partition(":")
        if sep:
            out[k.strip()] = v.strip()
    return out


def design_path(P, sid):
    return os.path.join(P, "01_总表", "设计", sid + ".md")


def _ap():
    if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import assemble_poster
    return assemble_poster


def is_new(P, sid):
    """这个状态走新流程（原文卡 / 清单任一在）。"""
    return _ap().has_new(P, sid)


def _design_files(P):
    """01_总表/设计 下的旧定稿 md（排除原文卡和下划线开头的说明文件）。"""
    return [fp for fp in glob.glob(os.path.join(P, "01_总表", "设计", "*.md"))
            if not os.path.basename(fp).startswith("_") and not fp.endswith("_原文卡.md")]


def all_sids(P):
    d = os.path.join(P, "01_总表", "设计")
    sids = {os.path.splitext(os.path.basename(x))[0] for x in _design_files(P)}
    sids |= {os.path.basename(x)[:-len("_原文卡.md")] for x in glob.glob(os.path.join(d, "*_原文卡.md"))}
    sids |= {os.path.basename(x)[:-len("_清单.json")] for x in glob.glob(os.path.join(d, "*_清单.json"))}
    return sorted(sids)


def skin_of(P, sid):
    """角色定稿的肤色；p2 画报、p3a 面部/身体、p3b 装造共用这一句。新流程取清单 ④肤。"""
    if is_new(P, sid):
        return _ap().skin(P, sid)
    fp = design_path(P, sid)
    if not os.path.isfile(fp):
        return ""
    return field(read(fp), "肤色")


def sec_by_prefix(sec, letter):
    for k, v in sec.items():
        if re.match(r"^" + re.escape(letter) + r"(?:\s|$)", k):
            return v
    return ""


def pair_row(P, sid):
    p = os.path.join(P, "01_总表", "配对.json")
    if not os.path.isfile(p):
        return {}
    try:
        return (json.load(io.open(p, encoding="utf-8")).get("states") or {}).get(sid) or {}
    except Exception:  # noqa: BLE001
        return {}


def b_state(md):
    return payload(field(md, "B节"))


def is_active(md):
    return b_state(md).get("_first") == "启用"


def _prompt_pos(P, sid):
    p = os.path.join(P, "02_提示词", sid + ".md")
    if not os.path.isfile(p):
        return "", f"缺 02_提示词/{sid}.md，无法核对定稿锚点是否进入提示词"
    return block(sections(read(p)).get("正向提示词", "")), ""


def _close_errors(text, where, weak=False):
    errs = []
    hits = sorted({m.group(0) for m in STRONG_CLOSE.finditer(text or "")})
    if hits:
        errs.append(f"{where}含关闭式处理 {hits}：保留可解结构和可见失败，不把开口封住")
    if weak:
        for seg in re.split(r"[。；\n]", text or ""):
            hit = WEAK_CLOSE.search(seg)
            if hit and "背面" not in seg:
                errs.append(f"{where}含反向写法「{hit.group(0)}」：{seg.strip()[:60]}")
    return errs


def _mechanism_conflicts(P, sid, main):
    if not main:
        return []
    cid = sid.split("-")[0]
    others = []
    for fp in _design_files(P):
        other = os.path.splitext(os.path.basename(fp))[0]
        if other == sid or other.split("-")[0] == cid:
            continue
        try:
            md = read(fp)
        except Exception:  # noqa: BLE001
            continue
        if is_active(md) and field(md, "主机制") == main:
            others.append(other)
    for fp in glob.glob(os.path.join(P, "01_总表", "设计", "*_清单.json")):
        other = os.path.basename(fp)[:-len("_清单.json")]
        if other == sid or other.split("-")[0] == cid:
            continue
        try:
            d = json.load(io.open(fp, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if ((d.get("⑦") or {}).get("主机制") or "") == main:
            others.append(other)
    if others:
        return [f"主机制「{main}」与 {sorted(others)} 重复；同一角色跨状态可继承，不同角色需更换主机制"]
    return []


def design_errs(P, sid, pos=None):
    """返回该角色状态的设计错误；供 check_prompts、asset_prompts、build_jobs 与 inspector 共用。"""
    if is_new(P, sid):
        errs = _ap().gate_errs(P, sid)
        d, _ = _ap().load_list(P, sid)
        main = ((d or {}).get("⑦") or {}).get("主机制") or ""
        return errs + _mechanism_conflicts(P, sid, main)
    if os.path.isfile(design_path(P, sid)):
        return legacy_design_errs(P, sid, pos)
    return [f"缺 01_总表/设计/{sid}_原文卡.md 与 {sid}_清单.json：先抽原文卡，再填插件词清单"
            "（references/40_画报公用骨架.md 第十四节），不写清单不出 p2"]


def legacy_design_errs(P, sid, pos=None):
    """12-06 以前的设计定稿门禁（01_总表/设计/<sid>.md）。新项目不走这里。"""
    fp = design_path(P, sid)
    if not os.path.isfile(fp):
        return [f"缺 01_总表/设计/{sid}.md：角色资产先完成设计定稿，再写 02 提示词"]
    md = read(fp)
    sec = sections(md)
    errs = []

    for letter, name in zip("abcdef", ("题材", "骨架", "料色光", "形", "落地", "校验")):
        if not sec_by_prefix(sec, letter):
            errs.append(f"设计定稿缺「{letter} {name}」节")

    for label in BASE_FIELDS:
        if not field(md, label):
            errs.append(f"设计定稿缺字段「{label}」")

    total = field(md, "分件总数")
    mtotal = re.search(r"\d+", total)
    no_costume = bool(pair_row(P, sid).get("no_costume"))
    if total and not mtotal:
        errs.append("分件总数必须是 0–7 的整数")
    elif mtotal:
        n = int(mtotal.group(0))
        if n > 7 or (n == 0 and not no_costume) or (n < 0):
            errs.append(f"分件总数为 {n}，有装造状态须为 1–7，no_costume 才可为 0")

    fsec = sec_by_prefix(sec, "f")
    if "待定" in fsec:
        errs.append("f 校验仍含“待定”：可画性、三视图和落点必须在写 02 前定完")
    three = field(md, "三视图一致性")
    if three and any(v not in fsec for v in VIEWS):
        errs.append("三视图一致性必须分别写明正面、侧面、背面")
    paint_groups = (("先验", ("先验", "先例")), ("专名", ("专名", "专有名词")),
                    ("分开", ("分开", "区分")), ("视图", ("视图",)))
    paint_missing = [name for name, alts in paint_groups if not any(a in fsec for a in alts)]
    if paint_missing:
        errs.append(f"可画性四问不完整（缺 {paint_missing}）：要写服装史先验、专名或替代锚点、能否一句话分开/区分、在哪个视图可见")

    b = b_state(md)
    mode = b.get("_first", "")
    if mode not in ("启用", "跳过"):
        errs.append("b 骨架缺「B节：启用/跳过」；启用时同线写年龄与依据，跳过时写年龄与原因")
        return errs
    age = b.get("年龄", "")
    if not age:
        errs.append("B节 行缺「年龄」")
    if mode == "跳过":
        if not b.get("原因"):
            errs.append("B节跳过时必须在同一行写「原因」")
        return errs

    if "未成年" in age or "成年" not in age:
        errs.append("B节启用只适用于成年角色；年龄字段须明确写“成年”")
    if not b.get("依据"):
        errs.append("B节启用时必须在同一行写情感/欲望叙事「依据」")

    main, sub = field(md, "主机制"), field(md, "副机制")
    if main not in MECHANISMS:
        errs.append(f"主机制须从 {'/'.join(MECHANISMS)} 中选一个")
    if sub and sub != "无" and sub not in MECHANISMS:
        errs.append("副机制须为七个机制之一，或写“无”")
    if main and sub == main:
        errs.append("主机制与副机制不能相同")
    errs += _mechanism_conflicts(P, sid, main)

    raw_parts = field(md, "重点部位").split("｜")[0]
    tokens = [x for x in re.split(r"[、，,/\s]+", raw_parts.strip()) if x]
    unknown = [x for x in tokens if x not in PARTS]
    parts = [x for x in tokens if x in PARTS]
    if unknown:
        errs.append(f"重点部位含未允许项 {unknown}：背/锁骨等可作可见区域，不能替代七个重点部位")
    if len(set(parts)) != len(parts):
        errs.append("重点部位有重复项")
    if not 2 <= len(parts) <= 3:
        errs.append(f"重点部位须为 2–3 个，当前识别为 {parts or '无'}")

    if pos is None:
        pos, prompt_err = _prompt_pos(P, sid)
        if prompt_err:
            errs.append(prompt_err)
    pos = pos or ""

    for where, txt in (("设计定稿 c 料色光", sec_by_prefix(sec, "c")),
                       ("设计定稿 f", fsec), ("02 正向提示词", pos)):
        hit = CHEST_SHADOW.search(txt)
        if hit and "不" not in hit.group(0):
            errs.append(f"{where} 把暗部压在上胸缘「{hit.group(0)}」：上胸缘只能平缓过渡，"
                        "暗部写在胸下缘与外侧；上缘一道重阴影会把胸读成两块石头")

    errs += _close_errors(sec_by_prefix(sec, "b") + "\n" + sec_by_prefix(sec, "e") + "\n" + fsec, "设计定稿")
    errs += _close_errors(pos, "02 正向提示词", weak=True)

    gates = [payload(x) for x in field_values(fsec, "关")]
    failures = [payload(x) for x in field_values(fsec, "正在失败")]
    landings = [payload(x) for x in field_values(fsec, "落点")]

    if not gates:
        errs.append("f 校验缺至少一条「关」")
    for i, g in enumerate(gates, 1):
        name = g.get("_first", "")
        if name == "无":
            if not no_costume:
                errs.append("只有配对表标 no_costume 的状态才允许「关：无」")
            continue
        if len(norm(name)) < 4:
            errs.append(f"关 #{i} 的结构名/锚点太短：{name or '空'}")
        if g.get("部位") not in parts:
            errs.append(f"关「{name}」的部位须为重点部位之一：{g.get('部位') or '空'}")
        if not g.get("可解") or STRONG_CLOSE.search(g.get("可解", "")):
            errs.append(f"关「{name}」缺有效的「可解」方法")
        if not g.get("当前"):
            errs.append(f"关「{name}」缺「当前」开合或受力状态")
        if name and norm(name) not in norm(pos):
            errs.append(f"关的锚点「{name}」没有逐字进入 02 正向提示词")
        errs += _close_errors("｜".join(g.values()), f"关「{name}」", weak=True)

    if not failures:
        errs.append("f 校验缺至少一条「正在失败」")
    for i, x in enumerate(failures, 1):
        part = x.get("_first", "")
        anchor, phenomenon = x.get("锚点", ""), x.get("现象", "")
        if part not in parts:
            errs.append(f"正在失败 #{i} 的部位须为重点部位之一：{part or '空'}")
        if len(norm(anchor)) < 4:
            errs.append(f"正在失败「{part}」缺可核对锚点")
        elif norm(anchor) not in norm(pos):
            errs.append(f"正在失败的锚点「{anchor}」没有逐字进入 02 正向提示词")
        if len(norm(phenomenon)) < 4 or not PHYSICAL.search(phenomenon):
            errs.append(f"正在失败「{part}」的现象不是可见物理变化：{phenomenon or '空'}")
        pending = x.get("尚未", "")
        if not pending or pending in ("无", "不适用", "已完成", "已经完成"):
            errs.append(f"正在失败「{part}」缺「尚未」发生的方向")
        errs += _close_errors("｜".join(x.values()), f"正在失败「{part}」", weak=True)

    got = [x.get("_first", "") for x in landings]
    missing = [p for p in parts if p not in got]
    extra = [p for p in got if p not in parts]
    if missing:
        errs.append(f"重点部位缺各自落点：{missing}")
    if extra:
        errs.append(f"落点落在非重点部位：{extra}")
    for p in parts:
        if got.count(p) != 1:
            errs.append(f"重点部位「{p}」须且只须一条落点，当前 {got.count(p)} 条")
    for x in landings:
        part = x.get("_first", "")
        anchor, evidence = x.get("锚点", ""), x.get("证据", "")
        if len(norm(anchor)) < 4:
            errs.append(f"落点「{part}」缺可核对锚点")
        elif norm(anchor) not in norm(pos):
            errs.append(f"落点「{part}」的锚点「{anchor}」没有逐字进入 02 正向提示词")
        if len(norm(evidence)) < 4 or not PHYSICAL.search(evidence):
            errs.append(f"落点「{part}」的证据不是可见物理现象：{evidence or '空'}")
        if not any(v in x.get("视图", "") for v in VIEWS):
            errs.append(f"落点「{part}」未指定正面/侧面/背面中的可见视图")
        if part == "耻骨" and not re.search(r"布|裙|裤|缝|料|甲|遮|挡|腰头|下摆", evidence):
            errs.append("耻骨落点只能写布、剪裁、遮挡或标记件，不写身体形状")
        errs += _close_errors("｜".join(x.values()), f"落点「{part}」", weak=True)

    for part in parts:
        if not PART_ALIAS[part].search(pos):
            errs.append(f"02 正向提示词里找不到重点部位「{part}」或其可见承载结构")

    if "臀" in parts:
        light = field(md, "光位")
        if not all(x in light for x in ("侧", "上", "后")):
            errs.append("臀为重点部位时，光位须明确写主光侧上方、略偏后")
        hip_evidence = " ".join(x.get("证据", "") for x in landings if x.get("_first") == "臀")
        miss_hip = [x for x in ("臀缝", "后腰", "臀下缘", "臀峰") if x not in hip_evidence]
        if miss_hip:
            errs.append(f"臀落点缺三暗一亮条件：{miss_hip}")

    obstacle = field(fsec, "障碍")
    if not obstacle or obstacle.startswith("不适用"):
        errs.append("f 校验缺具体「障碍」，须落在衣物、扣件、身份标志或承诺上")
    completion = field(fsec, "完成度")
    if not re.search(r"(?:^|｜|\s)0\.[258](?:\s|｜|$)", completion):
        errs.append("B节启用时完成度须写 0.2 / 0.5 / 0.8，并给出方向；不能写不适用")
    if not field(fsec, "关闭式处理").startswith("无"):
        errs.append("f 校验须明确写「关闭式处理：无」")
    if not field(fsec, "剪影回看"):
        errs.append("f 校验缺「剪影回看」")
    return errs


def expectation_lines(P, sid):
    """inspector C 节的逐项核对。新流程给清单里的身形档位 / 形制 / 标注件 / 剧情锚点。"""
    if is_new(P, sid):
        return _ap().list_items(P, sid)
    fp = design_path(P, sid)
    if not os.path.isfile(fp):
        return []
    md = read(fp)
    if not is_active(md):
        return []
    fsec = sec_by_prefix(sections(md), "f")
    lines = ["光位：" + field(md, "光位")]
    for label in ("关", "正在失败", "落点"):
        lines.extend(label + "：" + x for x in field_values(fsec, label))
    return [x for x in lines if x.strip()]


def preservation_block(P, sid):
    """追加到 p2/p3a/p3b/U 末尾；面部资产不调用。新流程不追加：画报由脚本拼，形制已在句子里。"""
    if is_new(P, sid):
        return ""
    lines = expectation_lines(P, sid)
    if not lines:
        return ""
    return ("【角色资产定稿保留】以下为本状态已经定稿的服装结构与光位，不是可省略的情绪说明。\n"
            + "\n".join(lines)
            + "\n中性姿态只限制手势、表情和动作；上述开口、扣件状态、布料形变、痕迹与明暗仍须保留。"
              "不得自动扣合、复位、改成统一合身，也不得以平光消去定稿中的明暗差。")


def _infer_file(path):
    path = os.path.abspath(path)
    if os.path.basename(os.path.dirname(path)) != "02_提示词":
        return None, None
    return os.path.dirname(os.path.dirname(path)), os.path.splitext(os.path.basename(path))[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--project")
    ap.add_argument("--sids")
    a = ap.parse_args()

    jobs = []
    if a.project:
        P = os.path.abspath(a.project)
        if a.sids:
            sids = [x.strip() for x in a.sids.split(",") if x.strip()]
        else:
            sids = all_sids(P)
        if not sids:
            print("没有可检查的状态：给 --sids，或先在 01_总表/设计 写入定稿", file=sys.stderr)
            return 2
        jobs = [(P, sid) for sid in sids]
    else:
        for f in a.files:
            P, sid = _infer_file(f)
            if not P:
                print(f"无法从路径推断项目：{f}；请改用 --project 与 --sids", file=sys.stderr)
                return 2
            jobs.append((P, sid))
    if not jobs:
        ap.error("给 02 文件，或给 --project 与可选 --sids")

    bad = 0
    for P, sid in jobs:
        errs = design_errs(P, sid)
        if errs:
            bad += 1
            print(f"✗ {sid} 角色设计门禁不过")
            for e in errs:
                print("  - " + e)
        else:
            print(f"✓ {sid} 角色设计门禁通过" + ("（原文卡 + 清单）" if is_new(P, sid) else "（旧定稿）"))
    print(f"合计：{len(jobs)} 个状态，通过 {len(jobs) - bad}，不通过 {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
