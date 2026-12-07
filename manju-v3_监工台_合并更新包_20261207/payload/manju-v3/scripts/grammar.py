#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""资产语法：把「改一次图就忘一次」的顽固问题固化成固定句。

用法：
  from grammar import LOCKS, slit_lock, back_lock, required_missing
  python -I -X utf8 grammar.py --selftest     # 自检：锁句是否齐全、是否互相矛盾
  python -I -X utf8 grammar.py --check <txt> --kind body|face|sheet   # 检查一份成品提示词有没有带全锁

为什么要有这一层：2026-11-29 一天里，同一类错误反复出现——
开衩跑到另一条腿（写「人物右腿」，模型按画面右执行）、背面凭空长出交叉带与垂带、
某格衣服滑落、脖子过长、腮红压不住。每次都是现场改措辞，改完这一张对了，下一张又漂。
这里把每一类问题收成一句，句子固定、位置固定、删了自检会红。
"""
import argparse
import io
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------- 一、左右基准
# 病根：中文写「人物右腿」，模型按「画面右边」执行，于是开衩翻边；换一张图又翻回来。
# 写法：只用画面左右，并声明「以正面视图为唯一基准、转身不重算」。
SIDE_BASE = (
    "【左右基准】左＝画面左，右＝画面右，不用解剖学左右。整套的左右关系以正面视图为唯一基准；"
    "三格原地转身，左右跟着身体转，不按每格自己的画面重算，不镜像。"
)

# ---------------------------------------------------------------- 二、单侧特征：开衩
SLIT_NONE = (
    # 2026-12-05：原句写「裙摆整片」，男角色穿长裤时会被模型理解成裙装。
    # 改成不指认下装形制的中性说法，裙装、裤装都成立；语义仍是「整套没有开口」。
    "【开衩】无开衩。整套下装是完整一片，正面、侧面、背面都不开口、不分片、不加侧开衩。"
)


def slit_lock(side, high="大腿根部", inner=""):
    """side 用画面左右：'左' / '右'。high 是可配的最高点文案。

    每个角色的开衩位置与高度不同，这里只提供句式，值从 配对.json 的 slit_screen / slit_high 取。
    数量、位置（前侧缝/侧缝/后中缝）、边缘处理目前没有参数化，特殊情况要手写整段。
    inner 写同色里襟：开口仍然存在，但里襟覆盖关键位置，只从斜裁边读腿线。
    """
    if side == "auto":
        # 没有配对表时不锁侧别，但必须留一个【开衩】段：asset_prompts 的自检认这个标记，
        # 而且这一段要顺手拦住"模型自己加第二处开衩"。
        return ("【开衩】开衩的位置、数量、侧别与开口高度，以上文角色段为唯一依据，按参考图的正面视图执行，"
                "不左右镜像、不自己另加；上文写到的开衩数量与侧别就是全部，未写到的不画。")
    if side in (None, "", "无", "none"):
        return SLIT_NONE
    if high is True:
        high = "大腿根部"
    elif high is False:
        high = "大腿中段"
    height = f"最高点开到{high}"
    seen = (f"开口里先看到的是{inner}，腿线只从里襟斜裁边读出来。"
            if inner else "透过空隙看得到腿的侧面与内侧轮廓。")
    return (
        f"【开衩唯一】整套只有一处开衩：在正面视图的画面{side}侧前侧缝，自裙摆往上开，{height}。"
        f"开口被迈出的那一条腿撑开：两片裙摆各自让开，中间露出约三指宽的空隙，"
        f"{seen}"
        f"开口顶端两片布交叠，压出一个 V 形暗角，比裙面暗两到三档——那是开口上端与里侧布料之间的暗部，边缘虚、不画线；"
        f"开口内侧的布背光，比外侧暗一档，越往缝里越暗。"
        f"正面看得到开口与开口里的布料；侧面看到这条缝从头到尾的延续；背面是完整一片，"
        f"不许出现后开衩、后中缝分片或第二道缝。三格开衩的上端与下端必须同高。"
        f"开口不镶宽边、不加装饰条、不绣纹样。"
    )


# ---------------------------------------------------------------- 三、背面结构
def back_lock(allowed):
    """allowed 用一句正面陈述写死背面长什么样，杜绝脑补。"""
    if not allowed:
        allowed = "背面的结构与正面一致，只做同一件衣服的延续"
    allowed = allowed.rstrip("。")
    return (
        f"【背面结构】背面只允许出现：{allowed}。"
        "背面露出的部分是活人的皮肤：肩胛骨的边线、脊柱的沟、腰窝的凹陷由光影交代，"
        "能看到皮肤纹理与极细毛孔，不是一片平涂或一块布；"
        "正面看得到的接缝、门襟、肩带要接到背面；"
        "背面不许凭空长出肩带、交叉带、横带、垂带、拉链、系带、扣件或第二层面料。"
    )


# ---------------------------------------------------------------- 三-b、体型基调
BUILD = {
    "lean": (
        "【体型】按参考图的身形走：胸廓薄、肋弓与锁骨的骨点清楚、腹前是一片薄而平的皮肤、"
        "腰侧收进去、肩宽而背薄，四肢修长，肘、腕、踝的骨点清楚。"
    ),
    "curvy": (
        "【体型】按参考图的身形走：胸、腰、臀三个起伏清楚，腰腹有肉感但不是直线，"
        "大腿根部有肉、小腿有弧度，不因为裸露而收薄或夸张。"
    ),
}


def build_note(kind):
    return BUILD.get(kind or "", "")


# ---------------------------------------------------------------- 四、不新增
NO_ADD = (
    "【不新增部件】只画上文写到的部件。上文没写的一律不画；参考图上有、上文没写的也不画。"
)

# ---------------------------------------------------------------- 五、同一套穿法
def same_take(detached=""):
    """同一套穿法。detached 写本状态明确允许离开原位的件（如「小外套已解开、挂在两臂」）。

    2026-12-01 修：不再把「滑落」本身禁掉。定稿写明的松开、敞开、半褪和错位必须保留；
    锁的是三格一致，以及未写明的部件不得随机移位。
    """
    text = ("【同一套穿法】三格同一人、同一套、同一次拍摄。外套、披风、罩衫、腰封、腰带、套袖、颈饰三格都在身上，"
            "衣长、袖长、领口、门襟、鞋履、配饰一一对应。角色段与设计定稿写明的解开、敞开、半褪、错位、"
            "压痕、湿痕与磨损必须按原状态保留，三格的位置、方向与深度一致；未写明的部件不得任意滑落、"
            "脱到身侧、搭在手臂上、被拎在手里或系在腰间。")
    if detached:
        text += f" 例外（本状态设定，三格一致即可，不算随机滑落）：{detached}。"
    return text


SAME_TAKE = same_take()

# ---------------------------------------------------------------- 六、肤色
SKIN = (
    "【肤色】按角色定稿的「肤色」执行，全脸一个色调，面部与颈部同色。血色只在唇与耳垂，没有红晕、鼻头红、眼周红。"
)

# ---------------------------------------------------------------- 七、比例
RATIO = (
    "【比例】画面无头，颈托顶到鞋底＝完整身高的 87%–88%。按完整身高：胯线 50%，腰 64%，胸下 70%，肩 82%。"
    "按可见高度：胯线 57%，腰 73%，肩 92%；颈托到肩只有 7%（两指）；脚底到胯不少于完整身高一半。"
)

LOCKS = {
    "side": SIDE_BASE,
    "no_add": NO_ADD,
    "same_take": SAME_TAKE,
    "skin": SKIN,
    "ratio": RATIO,
}

# 成品提示词必须带全的锁（缺一即报错）
REQUIRED = {
    "body": ["【左右基准】", "【开衩", "【背面结构】", "【不新增部件】", "【同一套穿法】", "【比例】"],
    # 2026-12-06 20:07 用户令：面部这条锁去掉，实测没有用（模板本身是整份文件，缺句会自己显形）。
    "face": [],
    "sheet": ["【左右基准】", "【开衩", "【背面结构】", "【不新增部件】"],
    "wing": ["【展翼】"],
}


def required_missing(text, kind):
    return [k for k in REQUIRED.get(kind, []) if k not in text]


# ---------------------------------------------------------------- 读项目配对
def pair_of(project, sid):
    """从 01_总表/配对.json 取该状态的装造参数：开衩在画面哪一侧、背面允许什么。"""
    import json
    import os
    p = os.path.join(project, "01_总表", "配对.json")
    if not os.path.isfile(p):
        return {"slit": "auto", "back": "", "detached": "", "build": "", "airborne": False, "slit_high": "大腿根部",
                "slit_inner": "", "wing_folded": "", "wing_spread": ""}
    d = json.load(io.open(p, encoding="utf-8"))
    cid = sid.split("-")[0]
    for b in (d.get("chars", {}).get(cid, {}) or {}).get("bodies", []):
        if b.get("state") == sid or b.get("prompt_state") == sid:
            return {"slit": b.get("slit_screen", "无"), "back": b.get("back", ""),
                    "detached": b.get("detached", ""), "build": b.get("build", ""),
                    "airborne": bool(b.get("airborne")),
                    "slit_high": b.get("slit_high", "大腿根部"),
                    "slit_inner": b.get("slit_inner", ""),
                    "wing_folded": (b.get("wing") or {}).get("folded", ""),
                    "wing_spread": (b.get("wing") or {}).get("spread", "")}
    return {"slit": "无", "back": "", "detached": "", "build": "", "airborne": False, "slit_high": "大腿根部",
            "slit_inner": "", "wing_folded": "", "wing_spread": ""}


# ---------------------------------------------------------------- 自检
def selftest():
    errs = []
    # 锁句本身不许含会被审核或误读的词
    bad = ["人物右腿", "人物左腿", "她的右", "他的右"]
    for name, s in list(LOCKS.items()) + [("slit-l", slit_lock("左")), ("slit-r", slit_lock("右")),
                                          ("back", back_lock("后背整片空着")), ("slit-none", SLIT_NONE)]:
        hit = [b for b in bad if b in s]
        if hit:
            errs.append(f"{name} 里出现了解剖学左右写法：{hit}")
    # 开衩句左右必须不同名
    if "画面左" not in slit_lock("左") or "画面右" not in slit_lock("右"):
        errs.append("slit_lock 没有把画面左右写进句子")
    # 比例数字必须是修正后的那套
    if "40%–43%" in RATIO or "40%-43%" in RATIO:
        errs.append("RATIO 回潮到旧的 40%–43% 腰线")
    # 必备锁齐全
    for k, v in REQUIRED.items():
        if not v:
            errs.append(f"{k} 的必备锁为空")
    # 每个锁都要有句名，方便在成品里检索
    for name, s in list(LOCKS.items()) + [("slit", slit_lock("左")), ("back", back_lock("x"))]:
        if not re.match(r"^【.+?】", s):
            errs.append(f"{name} 缺【】句名，成品里检索不到")
    for e in errs:
        print("  ✗ " + e)
    print(f"语法自检：{len(errs)} 条错误")
    return 0 if not errs else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--check", default="")
    ap.add_argument("--kind", default="body", choices=["body", "face", "sheet"])
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.check:
        t = io.open(a.check, encoding="utf-8").read()
        miss = required_missing(t, a.kind)
        if miss:
            print("缺锁：" + "、".join(miss))
            return 1
        print("锁齐全")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
