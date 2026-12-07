#!/usr/bin/env python3
"""把总表 + 提示词编译成出图作业清单（manju-mcp-jobs/v1，交给 mcp_jobs.py 驱动）。

  --phase plan        全剧消耗预估（按阶段×模型），budget_images 未设时按 预估×1.3 自动设定
  --phase pick-trial  自动挑试跑对象（A 级角色里优先有多状态的，取 1–2 个），写进 _config.json
  --phase p2   角色/道具 -1 文生图设定图（Lib Image）                    → _jobs/p2.json
               场景首状态基准图：只编 scene_coverage.json 里有记录的状态，机位取 primary_view，
               编译前先过 space.py coverage 门禁；unresolved 的状态跳过并提示
  --phase p2b  场景补充视角：Seedream 5.5 / 2K 以本状态基准图为参考直接出终稿（2026-12-03）
  --phase p3f  轴测诊断：coverage 写了 axon_diagnostic 且档案 views.axon.enabled 才编，--only 单状态
  --phase p3g  Seedream 5.5：只清首状态 p2 的 Image 稿，一源一终稿，不拼图
               （后续状态与补充机位已由 Seedream 直接出终稿，不再走清理）
  （p3d 多角度散图、p3e 拼版停用）
  --phase p3a  两段式批量：每个角色首状态编 2 条（面部 21:9 / 无头三视图 4:3），都用该角色 p2 节点作参考，
               一次编完进 mcp_jobs 并发轨道；提示词由 asset_prompts.py 生成，缺了直接报错
  --phase p2x  完全换装状态的新画报（2026-12-06 用户令）：配对表 full_change=true 的状态，
               Lib Image 出画报，参考＝首状态 p3a 大头三视图（只锁脸），设计照原流程   → _jobs/p2x.json
  --phase p3x  完全换装状态的两段式：大头三视图挂 [新画报(衣服发型), 首状态大头(脸)]，
               全身三视图挂 [新画报]，提示词与首状态同源（asset_prompts / 37·41 号固定模板）→ _jobs/p3x.json
  --phase p3b  其余状态（不含完全换装）：
                 角色 direct 模式：这套装造的基准资产合图锁脸锁衣 + 前缀，Seedream 一步改状态
                 角色 two-pass 模式：③a 终稿锁脸，Lib Image 出本状态设计稿（再走 p3c）
                 道具：-1 设定图作参考，Seedream 改状态
                 场景：只编 coverage 点名的后续状态，机位必须与首状态 primary_view 一致
  --phase p3c  仅 two-pass：角色其余状态的设计稿 → Seedream 精修终稿    → _jobs/p3c.json
  --phase p3d  场景首状态的多角度（反面、左侧、右侧、细节）：
                 正面定稿 + 平面图作参考，Seedream 出其余角度      → _jobs/p3d.json
                 视角按场景档取（常用 4 个、次抛 2 个）；场景后续状态只出正面，不在这里
  角色多状态模式取 _config.json 的 p3b_char_mode（direct 默认；试跑发现带错服装时改 two-pass）
  场景出图的提示词文字全部在 references/07_场景多角度提示词.md，本脚本只往槽位里填档案算出来的几何事实。

  --scope trial  只编译 _config.json 里 trial.sids 的状态 → _jobs/trial_<phase>.json
  --scope full   排除已尝试的试跑状态；未尝试状态可纳入全量，不伪造试跑通过

硬门禁（任何一条不过就不出清单、不花一分钱）：
  · p2 / p3a / p3b / p3c / p3d 编译前跑 check_prompts（格式、出处、推断、剧本锁）+ review（核对、推断确认）
  · p3g 只收首状态 p2 已完成的场景源节点；每个作业严格连接且只连接一个源图节点
  · 上一阶段必须全部 done；参考节点 ID 从上一阶段自动回填，回填不到的作业标 skipped
  · idempotency_key 含模型与提示词全文：提示词一改就是新作业，不会命中平台去重拿回旧图
每条作业带 x / y / group（画布坐标按全剧一次算好，分批不重叠）。
"""
import argparse, hashlib, io, json, math, os, re, sys
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
sys.path.insert(0, HERE)
import check_prompts, layout as LAY, review, space  # noqa: E402
import check_tension  # noqa: E402
import grammar as G  # noqa: E402
import asset_prompts as AP  # noqa: E402
from state_reuse import image_states, is_reused, resolve_node, resolve_sid, state_index  # noqa: E402

SCENE_TPL = {}   # references/07_场景多角度提示词.md 的各节，首次用到时读

# 2026-11-30：多状态的两个模板只在 asset_prompts.py 里写一份，这里取引用，不许另抄。
FACE_ONLY = AP.UNION_FACE
SAME_SPACE = ("第一张参考图是该{kind}的初始状态设定图。保持其{keep}完全一致，"
              "只按下文描述改变状态，不得增减或挪动固定构件。")
# 角色多状态版式（2026-11-29 修）：原先这里挂的是 03_前缀_仿真人.md，那是 v2 的「一键直出」五元素版式
# （左侧上下两张头肩特写 + 右侧三个服装展示人台），出出来就是上一代的资产总图，和 v3 的两段式冲突。
# 17 号文件把 p3a 拆成「面部 21:9」+「无头三视图 4:3」；19 号文件又写明人台方案是独立分支、不能混用。
# 2026-11-30 用户令后：这个 16:9 单人版式只服务联合图 U（头身同变），不再是多状态默认形态。
STATE_FIG = AP.UNION_FIG
# 多状态默认形态＝无头全身三视图 B，模型与画幅跟 p3a 三视图一致（2026-11-30）
STATE_B_MODEL = {"model": "doubao-seedream-5-5",
                 "params": {"quality": "3K", "ratio": "4:3", "count": 1}}
STATE_B_FILE = "_jobs/assets/{sid}_多状态三视图_4x3.txt"
# 状态化头部三视图：21:9 / 3K，与首状态面部同一模型
STATE_FACE_MODEL = {"model": "doubao-seedream-5-5",
                    "params": {"quality": "3K", "ratio": "21:9", "count": 1}}
# 角色设计稿＝「角色设定画报」：用来展示设计感（售卖展示用），不是资产图。
# 参照用户给的样张（长夜）：左侧大幅半身肖像 + 名字标题 + 人物短句 + 三色色卡；中部三视图全身；
# 右侧细节特写带小标注；底部一排剧情氛围小图。资产图版式（左头肩、右人台）只由精修阶段的前缀给出。
# （v1.1 在这里追加了资产版式；v1.2 初版写成纯白无字三视图——两版都不是用户要的，已改）
SHEET_HEAD = {
    "real": "实拍电影级人像，真人写实照片，{aesthetic}，横版16:9角色设定画报（高端时尚杂志式排版的角色设定表），"
            "浅灰白高级底色，主光方向、光比与重点部位明暗按定稿光位执行，3S 次表面散射皮肤，真实毛孔与细小绒毛，"
            "肤色与血色按角色段与定稿「肤色」执行，不被暖调环境光带深，"
            "逐根真实发丝，物理级面料，褶皱与垂坠符合布料自重及角色段写明的受力。",
    "3d": "3D 超写实 CG，{aesthetic}，横版16:9角色设定画报（高端时尚杂志式排版的角色设定表），浅灰白高级底色，"
          "主光方向、光比与重点部位明暗按定稿光位执行，3S 次表面散射只做皮肤通透与边缘柔化，"
          "肤色与血色按角色段所写，真实发丝，PBR 布料材质。",
}
# 非人类资产（兽形/宠物/妖兽等）的设定画报（2026-12-03 用户令）：
# 主体完整呈现、占满画面；不套用人物画报的排版/头身比/材质复核。
# 2026-12-03 同日再改：身高剪影与高度刻度线整段删除（用户：没有用）。
SHEET_NONHUMAN_HEAD = {
    "real": "实拍级写实道具/生物图，{aesthetic}，横版16:9 资产设定图（非人物画报，不做杂志排版），",
    "3d": "3D 超写实 CG，{aesthetic}，横版16:9 资产设定图（非人物画报，不做杂志排版），",
}
SHEET_NONHUMAN_BOARD = ("画面构成：只有一个主体——{name}（{form}），完整呈现、不裁切、不并排多视图、不加分格；"
                        "主体占画面约 75%–80%，脚/爪/落地处朝下，居中偏左；浅灰白纯净底，无场景、无陈设、无地面反射。"
                        "画面里除了主体本身，不出现任何参照物与量具。"
                        "文字只允许一处：主体名；不出现其他文字、字母、水印、色卡。")
SHEET_NONHUMAN_TAIL = ("主体形态、毛色/材质、配饰与状态痕迹以下文描述为唯一依据；不要把它画成人形拟人、不要加衣服、不要加人台。")
NONHUMAN_WORDS = re.compile(r"犬|狗|兽|猫|鸟|马|蛇|狼|狐|龙|凤|鹤|虎|豹|熊|鹿|兔|鼠|猴|鼠|妖|灵兽|魔兽|宠物|坐骑|幼犬|幼兽|兽形|兽态")


HUMAN_FORM = re.compile(r"人形|人态|人形身|人相")
NOHUMAN_FORM = re.compile(r"犬形|兽形|兽态|鸟形|蛇形|猫形|马形|狼形|狐形|龙形|兽身|犬身|大狗|小母狗|母狗|幼犬|幼兽|野狗|狼犬")


# ---------------------------------------------------------------- 两段式提示词自动拼
# 2026-12-06 20:30 用户问「出完画报直接套固定模板就行，不用再专门生成提示词了吧」——
# 对，把拼装挪到编作业时做：文件不在就当场按模板 + 02 稿 + 清单拼一份落盘，不用先跑 asset_prompts。
# 文件已存在则不动，手工改过的版本保留。
TPL_BODY_MD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "references", "37_三视图固定模板.md")


def _body_template():
    txt = io.open(TPL_BODY_MD, encoding="utf-8").read()
    m = re.search(r"```[a-zA-Z]*\s*\n(.*?)\n```", txt, re.S)
    if not m:
        sys.exit(f"⛔ {TPL_BODY_MD} 里找不到固定模板代码块")
    return m.group(1).strip()


def ensure_face_prompt(P, sid, full):
    fp = os.path.join(P, "_jobs", "assets", f"{sid}_面部_21x9.txt")
    if os.path.isfile(fp):
        # 模板换代后，旧文件要能自己识别出来重拼：换装版认「延用其所有面部信息」，单参考版不该有这句
        old = io.open(fp, encoding="utf-8").read()
        stale = (full and "延用其所有面部信息" not in old) or (not full and "延用其所有面部信息" in old)
        if not stale:
            return fp, False
    char = AP.character_text(P, sid)
    skin = check_tension.skin_of(P, sid)
    eye = AP.eye_color_of(P, sid)
    base = AP._base_state(P, sid)
    txt = AP.face_prompt(char, G.SIDE_BASE, skin, full_change=full, eye=eye,
                         ref_costume=f"本角色这一套新造型（{sid}）的设定画报",
                         ref_face=f"本角色首状态（{base or '-'}）的面部锁定三视图")
    os.makedirs(os.path.dirname(fp), exist_ok=True)
    io.open(fp, "w", encoding="utf-8", newline="\n").write(txt + "\n")
    return fp, True


def ensure_body_prompt(P, sid, node_id):
    bp = os.path.join(P, "_jobs", "assets", f"{sid}_三视图_4x3.txt")
    if os.path.isfile(bp):
        return bp, False
    tpl = _body_template()
    if node_id:
        tpl = tpl.replace("{{Image 1}}", "{{Node %s}}" % node_id)
    skin = check_tension.skin_of(P, sid)
    if skin:
        tpl = tpl.replace("肤色按角色定稿执行：苍白，明度最高但饱和度极低",
                          f"肤色按角色定稿执行：{skin}")
    os.makedirs(os.path.dirname(bp), exist_ok=True)
    io.open(bp, "w", encoding="utf-8", newline="\n").write(tpl + "\n")
    return bp, True


def is_nonhuman(P, sid):
    """判断该状态是否属于非人类资产：状态标签的形态词，或 assets.json 明确写了 non_human/form。

    2026-12-03：改按状态判定、只看标签不看 change。同一角色跨人形与兽形（迦陵 14 态里 10 态是犬形）时，
    资产名里的「母狗」不能把整个人物都判成兽形；标签以「人形」起头就按人算。
    """
    try:
        doc = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
    except Exception:
        return False
    for asset in doc.get("assets") or []:
        for st in asset.get("states") or []:
            if str(st.get("sid") or "") != sid:
                continue
            label = str(st.get("label") or "")
            if HUMAN_FORM.match(label):
                return False
            if NOHUMAN_FORM.search(label):
                return True
            if asset.get("non_human") or asset.get("form") in ("beast", "animal", "nonhuman"):
                return True
            return False
    return False

SHEET_BOARD = ("画报排版：左侧约三分之一为大幅半身肖像（正面或微侧，眼神有戏），肖像左上角压角色名「{name}」作大标题，"
               "标题之外不加任何文字；"
               "右侧三分之二为同一角色正面、侧面、背面三视图全身，等距横排、脚底同线、整体放大；"
               "三视图是同一姿态原地转身，侧面为标准 90 度正侧，鼻尖、唇峰、下颌线、耳廓落在同一轮廓线上，不出现 3/4 侧面或转脸；站姿为时装定妆照式，自然有张力：{pose}；"
               "不设特写格、不设底部小图、不设色卡、不设分格线，留白克制。")
SHEET_TAIL = "全部画面为同一角色、同一套造型；角色手中不拿任何道具；画面中只允许出现角色名一处文字，无其他文字、无水印、无乱码。"
# 版式复述（2026-11-27 加）：画报的排版指令在最前面，后面跟着三千多字的角色描写，模型容易被题材
# 拽去拍剧照——《九个姐姐》C018（夜场陪酒）就出成了会所沙发上的写实剧照。末尾再压一遍版式与背景。
SHEET_GUARD = ("版式：角色设定画报，不是剧照、不是电影截图。浅灰白摄影棚纯底，背景只有均匀灰白，无场景、无陈设、无反光地面、无环境光。"
               "四个元素：左侧半身肖像，右侧正、侧、背三个全身视图，等距横排、脚底同线、完整入画不裁切，四边留白均匀，不把人物放大铺满。"
               "全图干净：没有噪点；没有无意义的色块，不出现与画面内容无关的色斑、色团、彩色斑块；画面不零碎，主体整块成形，不放碎、不拼贴。")
# 2026-11-29 整流：原 SHEET_CLEAN 的画质句已并入 SHEET_GUARD，这里留空占位，拼接处不再取。
SHEET_CLEAN = ""
# 比例复核（2026-11-29 用户定，两改）：
# ① 画报里脖子长、腿短是高频问题；角色段里「头身比 7.8、腰线 0.63」排在三千字中间，权重不够。
# ② 第一版只写百分比，实测出来 6.6 头身（头画大了 20%）、腰 61%，用户仍说腿短。
#    改法：主用「分数关系」（八分之一、三分之二、一半），百分比只作补充。模型对「八头身」「腰在三分之二」
#    这类关系词有先验，对一串百分号没有。头身比是主因——头一大，腰再高也显矮。
SHEET_RATIO = ("身材：按角色段与连续性锁定句执行。头身比 7.5–8.5，以角色描述写的数为准；头长占全高 12–13%，"
               "发顶贴颅骨、不靠蓬松发型撑头，肩宽约两倍头宽；腰最细处在脚底往上三分之二，胯线在全身一半，"
               "膝在腿长中点偏上，下巴到肩线不超过脸长一半，三视图人物等高。"
               "体格、胸腰臀腿体量、肤色与肉感保留角色间差异，不由通用段另行加码或削弱。"
               "姿态以「设定画报文案」的站姿行与角色定稿为准，三格同一姿态原地转身，不追加统一送胯、踮脚或手势。")
# 2026-11-29 整流：原 SHEET_VOLUME 的比例与体量已并入 SHEET_RATIO，姿态并入其中，这里留空占位。
SHEET_VOLUME = ""

# 材质复核（2026-11-29 用户定：「确实要加材质项效果会更好」）。
# 原来画报开头只有一句「物理级面料自然垂坠与褶皱」，没有针对布种的判断标准，
# 缎面容易出成塑料薄膜。这里按布种给「怎么看」，不给具体颜色（颜色在角色卡里）。
SHEET_MATERIAL = ("面料：厚薄、贴合、透光、压痕、新旧与反光方式逐项按角色段执行，不给不同角色统一追加薄贴或无痕参数。"
                  "受力处与垂落处分开：受力处保留定稿写明的拉伸、压痕、开口和扣件形变；离开身体的部分按材料自重形成褶皱。"
                  "缎面高光顺曲面走，不全片发亮；哑光布以明暗交代体积；廉价、磨旧、未完成或硬质材料按设计保留，不自动升级为高级无瑕面料。"
                  "同一种布在三格里的材质与穿着状态一致：正面出现的受力、松脱与开口，侧面背面按结构延续，不被通用复核修回平整。")

# 2026-11-29 整流：原 SHEET_SLIT（509 字）从未被拼接引用，是死代码；
# 其中「开口内侧明暗」一句已并入 grammar.slit_lock()，其余与 slit_lock 重复，删除。

# 风格参数 JSON＝用户标准（11-25 用户定）。style 首段按 3D / 仿真人 / 次世代 切，后半段是本剧审美基调（_config.json.look，
# look.py 从 08_审美词库.md 选）；colors 是本剧色板（Pale Pink 为肤色固定在内）；其余字段一字不改。
SPEC_HEAD = {"3d": "3D Hyper-Realistic CG", "real": "Hyper-Realistic Live-Action"}
USER_SPEC_COMMON = {
    "composition": "Character Reference Sheet (Front close-up + 3-View Full Body)",
    "texturing": ["Subsurface Scattering Skin", "Realistic Hair strands", "PBR Fabric"],
    "lighting": "Studio Lighting / Role-Specified Direction and Contrast",
}
COLOR_CN = {"black": "黑", "white": "白", "pale pink": "淡粉", "neutral grey": "中性灰", "neutral gray": "中性灰",
            "rose pink": "玫瑰粉", "cream white": "奶白", "champagne gold": "香槟金", "ivory": "象牙白",
            "navy": "藏青", "burgundy": "酒红", "crimson": "绯红", "gold": "金", "silver": "银",
            "beige": "米色", "camel": "驼色", "emerald": "祖母绿", "sky blue": "天蓝", "lavender": "薰衣草紫",
            "charcoal": "炭灰", "ink black": "墨黑", "red": "红", "blue": "蓝", "green": "绿", "brown": "棕"}


def tier_of(asset):
    """45 号文件四档：主角及主要配角 / 主要配角 / 配角 / 龙套 / 群演 / 非人·单张。
    没有 tier 的一律按主角档（旧项目行为不变）。"""
    return str((asset or {}).get("tier") or "主角及主要配角").strip()


def is_support(asset):
    """配角档：画报标准画质 2K、三视图 2K、整套换装不再出画报。"""
    return tier_of(asset) == "配角"


def is_light(asset):
    """45 号轻资产档（龙套/群演）：只走 build_light_jobs.py 出清理画报/群像；
    p2/p2x/p3a/p3x/p3b/p3c 一律不编——这两档没有三视图、合图与逐状态 02。"""
    return tier_of(asset) in ("龙套", "群演")


def look_of(cfg):
    lk = cfg.get("look") or {}
    if not lk.get("aesthetic") or not lk.get("colors"):
        sys.exit("⛔ _config.json 没有 look（审美基调与色板）：先跑 look.py set")
    return lk


# 角色提示词的负面里常有「文字水印」，设定画报要出名字和标注，编译时把文字类负面词剔掉（水印保留）
TEXT_NEG = re.compile(r"文字|字母|标签|签名|text|letters|label", re.I)
REFINE_NOTE = ("第一张参考图是本角色的设定画报（肖像、三视图、细节特写、氛围图，含文字标注）。角色身份、五官、发型、肤色、年龄、服装、配色、"
               "材质、配饰一律以该参考图与下文描述为唯一依据，不得新增设定、替换服装或改变配色。"
               "参考图的排版、文字、色卡、氛围图一律不沿用：按下文资产图规范重新排版成角色资产图。")
COLOR_RE = re.compile(r"色彩三色[：:](.+)")
POSE_DEFAULT = "按角色设计定稿的姿态基线执行，三格同一姿态原地转身，不新增统一手势或送胯"
# 正向提示词里的垂手站立是给资产图人台用的，画报要换成「站姿」，编译画报时按分句剔掉
POSE_CLAUSE = re.compile(r"垂在身侧|垂于身侧|贴于体侧|重心落在|指尖松散|arms? (hanging|down)|at (her|his|their) sides", re.I)


def drop_pose(text):
    return "".join(c for c in re.split(r"(?<=[，。,；;])", text) if not POSE_CLAUSE.search(c))

# 画布布局（节点默认尺寸实测 16:9 = 622×350；create_node 之后改不了坐标，所以一次算好）
W, H = 622, 350
GAP_IN, GAP_STATE, GAP_ROW, GAP_BAND = 48, 96, 176, 320
CELL = 2 * W + GAP_IN
ROW_H = H + GAP_ROW
GROUP_OF = {"scene": "场景区", "prop": "道具区", "other": "其他区"}


def jload(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def jsave(p, d):
    tmp = p + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


# 2026-11-27 加：负面词里这些词本身会触发平台 403（把「色情/裸体」写进提示词＝提示词违规），
# 提交前直接剔掉，语义由「低俗暴露/不当内容」等其它词兜住
NEG_PLATFORM_DROP = re.compile(r"^(露点|走光|性暗示姿势|性暗示|色情|裸体|内衣外露|内裤外露|低俗暴露|"
                               r"肩带滑落|湿身|舔唇特写|下流)$")


def prompt_text(P, sid):
    """读单个状态的提示词文件；缺文件时报可读错误，不抛 traceback。"""
    p = os.path.join(P, "02_提示词", sid + ".md")
    if not os.path.isfile(p):
        sys.exit(f"⛔ 缺 {p}：流程② 还没写这个状态的提示词。\n"
                 "   顺序是先 ②-1 写提示词、再核对门禁、最后才编译出图作业；不要跳步编译。")
    return io.open(p, encoding="utf-8").read()


def prompt_of(P, sid, drop=None):
    sec = check_prompts.sections(prompt_text(P, sid))
    pos, neg = check_prompts.block(sec.get("正向提示词", "")), check_prompts.block(sec.get("负面提示词", ""))
    if drop:
        neg = "，".join(t for t in re.split(r"[，,、]\s*", neg) if t and not drop.search(t))
    neg = "，".join(t for t in re.split(r"[，,、]\s*", neg) if t and not NEG_PLATFORM_DROP.match(t.strip()))
    return pos + ("\n禁止：" + neg if neg else "")


def with_design_preservation(P, sid, txt):
    """重编译时用当前定稿刷新保留块；设计改过而 asset_prompts 还没重跑，不会带旧锚点。"""
    block = check_tension.preservation_block(P, sid)
    if not block:
        return txt
    txt = re.sub(r"\n*【角色资产定稿保留】.*\Z", "", txt, flags=re.S).rstrip()
    return txt + "\n\n" + block


def nonhuman_sheet(P, sid, style, name, look):
    """非人类资产画报：主体完整占满，不画身高剪影与刻度线（2026-12-03 用户令）。"""
    form = "兽形/非人类生物"
    text = (SHEET_NONHUMAN_HEAD[style].format(aesthetic=look["aesthetic"])
            + SHEET_NONHUMAN_BOARD.format(name=name, form=form)
            + "\n\n" + prompt_of(P, sid, TEXT_NEG)
            + "\n" + SHEET_NONHUMAN_TAIL
            + "\n" + SHEET_GUARD.replace("四个元素：左侧半身肖像，右侧正、侧、背三个全身视图，等距横排、脚底同线、完整入画不裁切，四边留白均匀，不把人物放大铺满。",
                                          "画面只有一个主体，完整入画不裁切，四边留白均匀。")
            + "\n\n" + json.dumps({"style": f"{SPEC_HEAD[style]} / {look['aesthetic_en']}", "colors": look["colors"], **USER_SPEC_COMMON},
                                    ensure_ascii=False, indent=1))
    return text


def is_recast_state(P, sid):
    """换人物状态：不挂首状态合图/脸做参考（否则会把首状态的脸带进来）。"""
    try:
        import asset_prompts as AP
        return AP.is_recast(P, sid)
    except Exception:
        return False


def sheet(P, sid, style, name, look, cfg=None):
    """角色设定画报。
    2026-12-06（P7）起：有原文卡 / 清单的状态由 assemble_poster 按 40 号句式拼（锁死段 + 清单词），
    门禁不过直接退出，脚本拼出来的句子不手改；负面行另起一行、不计字数。
    旧项目（只有 01_总表/设计/<sid>.md）仍走下面的旧拼法：画报开头 + 排版 + 提示词 + 风格参数 JSON。"""
    if check_tension.is_new(P, sid):
        import assemble_poster
        return assemble_poster.poster_text(P, sid, cfg)
    if is_nonhuman(P, sid):
        return nonhuman_sheet(P, sid, style, name, look)

    sec = check_prompts.sections(prompt_text(P, sid))
    m = COLOR_RE.search(sec.get("关键视觉特征", ""))
    colors = [c.strip(" -0123456789.") for c in re.findall(r"([^、，,（(：:]+?)（", m.group(1))] if m else []
    copy = {}
    for line in check_prompts.block(sec.get("设定画报文案", "")).splitlines():
        k, _, v = line.partition("：")
        if v.strip():
            copy[k.strip(" -")] = v.strip()
    board = SHEET_BOARD.format(
        name=name,
        pinyin=f"，标题下方一行拼音「{copy['拼音']}」" if copy.get("拼音") else "",
        line=copy.get("短句") or name,
        colors="、".join(COLOR_CN.get(c.lower(), c) for c in look["colors"]),
        mood=copy.get("氛围") or "该角色在剧中的典型场面，人物占画面小比例",
        pose=copy.get("站姿") or POSE_DEFAULT)
    spec = {"style": f"{SPEC_HEAD[style]} / {look['aesthetic_en']}", "colors": look["colors"], **USER_SPEC_COMMON}
    pr = G.pair_of(P, sid)
    if pr.get("airborne"):
        board = board.replace("脚底同线", "三格的最低点同高、离地悬空、脚尖朝下")
    # 画报是原画：不挂参考图，锁句里不能出现「第一张参考图」这类说法
    side = G.SIDE_BASE.replace("第一张参考图的正面视图", "本图正面视图")
    noadd = G.NO_ADD.replace("参考图上有、而上文没写的部件，也不画", "本图只画上文写到的部件")
    locks = "\n".join([side, G.slit_lock(pr["slit"], pr.get("slit_high", "大腿根部"),
                                          pr.get("slit_inner", "")),
                       G.back_lock(pr["back"]), noadd])
    preserve = check_tension.preservation_block(P, sid)
    skin = check_tension.skin_of(P, sid)
    skin_line = (f"肤色：{skin}；面部、颈部与身体同色，身体不得比脸深、不得比脸暖，不被暖调环境光带偏。"
                 if skin else "")
    text = (SHEET_HEAD[style].format(aesthetic=look["aesthetic"]) + board + "\n\n" + drop_pose(prompt_of(P, sid, TEXT_NEG)) + "\n" + SHEET_TAIL
            + "\n" + locks
            + "\n" + SHEET_RATIO + "\n" + SHEET_VOLUME + "\n" + SHEET_MATERIAL + "\n" + SHEET_GUARD + "\n" + SHEET_CLEAN
            + ("\n" + skin_line if skin_line else "")
            + ("\n\n" + preserve if preserve else "")
            + "\n\n" + json.dumps(spec, ensure_ascii=False, indent=1))
    miss = G.required_missing(text, "sheet")
    if miss:
        sys.exit(f"⛔ 画报提示词缺语法锁 {miss}：先修 grammar 接线再编译作业")
    return text


# ---------- 场景：07_场景多角度提示词.md ----------

FEATURE_LINE = {"palette": "色彩三色", "time": "时间与天气", "air": "空气介质"}


def scene_tpl(name):
    if not SCENE_TPL:
        sec = check_prompts.sections(io.open(os.path.join(REF, "07_场景多角度提示词.md"), encoding="utf-8").read())
        for k, v in sec.items():
            SCENE_TPL[k] = check_prompts.block(v) if "```" in v else ""
    t = SCENE_TPL.get(name)
    if not t:
        sys.exit(f"⛔ references/07_场景多角度提示词.md 缺「{name}」节（带代码块）")
    return t


def fill(tpl, slots):
    """填槽位；某个槽位取不到内容的那一行整行不写（模板约定）。"""
    out = []
    for line in tpl.splitlines():
        keys = re.findall(r"\{(\w+)\}", line)
        if any(not str(slots.get(k) or "").strip() for k in keys):
            continue
        out.append(re.sub(r"\{(\w+)\}", lambda m: str(slots[m.group(1)]), line))
    return "\n".join(out)


def features(P, sid):
    """该状态提示词「关键视觉特征」节里的三行原文（色彩三色、时间与天气、空气介质）。"""
    sec = check_prompts.sections(prompt_text(P, sid))
    text = sec.get("关键视觉特征", "")
    out = {}
    for k, label in FEATURE_LINE.items():
        # 场景提示词模板（02 号）用「色彩情绪」，角色用「色彩三色」，两种都认
        pat = "(?:色彩三色|色彩情绪)" if k == "palette" else label
        m = re.search(r"\*{0,2}" + pat + r"\*{0,2}[：:]\s*(.+)", text)
        out[k] = m.group(1).strip().rstrip("。") if m else ""
    return out


def arch_of(P, scene_id):
    f = space.arch_path(P, scene_id)
    return space.jload(f) if os.path.isfile(f) else None


def scene_library_ref(P, sid):
    """经项目清单明确选定且校验副本散列的场景图参考；不替代平面图。"""
    manifest_path = os.path.join(P, "_jobs", "scene_reference_manifest.json")
    if not os.path.isfile(manifest_path):
        return None
    manifest = jload(manifest_path)
    entry = (manifest.get("scenes") or {}).get(sid)
    if not entry:
        return None
    if not entry.get("approved"):
        sys.exit(f"⛔ {sid} 图库参考未人工批准，拒绝编译")
    local = os.path.abspath(os.path.join(P, entry.get("project_copy", "")))
    try:
        inside_project = os.path.commonpath((P, local)) == P
    except ValueError:
        inside_project = False
    if not inside_project or not os.path.isfile(local):
        sys.exit(f"⛔ {sid} 图库项目副本缺失或越出项目目录")
    with open(local, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    if sha != entry.get("sha256"):
        sys.exit(f"⛔ {sid} 图库项目副本 SHA-256 不符")
    required = ("library_id", "source_url", "authorization", "view", "structure", "limitations", "purpose", "selection_reason")
    if any(key not in entry or entry[key] in (None, "") for key in required) or not entry.get("node_id"):
        sys.exit(f"⛔ {sid} 图库参考追溯清单不完整或未上传画布节点")
    return {"name": f"图库:{entry['library_id']}", "node_id": entry["node_id"]}


def sheet_canvas_ratio(aspect):
    """拼版画布方向与成片相反：成片 9:16 用横画布（三格竖幅），成片 16:9 用竖画布（三格横幅）。
    这样每格的比例才等于成片，每格面积都是画布的三分之一。
    aspect 缺失或写成别的值时按 9:16 项目处理（横画布），漫剧多数是竖屏。"""
    return "9:16" if str(aspect) == "16:9" else "16:9"


def oblique_slots(view_def):
    """斜俯的两个槽位：机位高度与俯角。
    俯角 = atan((eye−1.6)/机位到看向点的平面距离)，人眼按 1.6 米。
    室内物理到不了 45°（3.5 米高看 5 米远只有 21°），所以不写死角度，跟着 eye 与房间尺寸走。"""
    cam = (view_def.get("views") or {}).get("oblique") or {}
    eye = cam.get("eye") or 2.8
    at, look = cam.get("at") or [0, 0], cam.get("look") or [0, 0]
    span = math.hypot(look[0] - at[0], look[1] - at[1]) or 1.0
    return {"eye": f"{eye:g}",
            "pitch": str(round(math.degrees(math.atan(max(eye - 1.6, 0) / span))))}


def scene_prompt(P, cfg, x, sid, view, d, spec=None):
    """场景作业提示词。view：front（p2 基准图）/ next（p3b 后续状态）/ axon（p3f 轴测诊断）/
    back left right detail oblique（p2b 补充视角，spec 是 coverage 里那一条，取 must_see）/
    sheet（p3e，停用）。"""
    slots = {"style": scene_tpl("画风（3d）" if cfg["style"] == "3d" else "画风（real）")}
    if view in ("sheet", "axon"):
        slots.update(features(P, sid))
        # 成片 16:9 时拼版改用竖画布、三格竖排，每格才是横幅，和成片同比例
        slots.update(space.view_facts(d, sid, view, vertical=cfg.get("aspect") == "16:9"))
        return fill(scene_tpl("拼版" if view == "sheet" else "轴测"), slots)
    if view in ("front", "next"):
        f = space.view_facts(d, sid, "front")
        slots.update(legend=f["legend"], cam=f["cam"], light_line=f["light_line"], light=f["light"])
        if view == "next":
            # 光没变（same_light）只锁光；光变了给新光位，且参考图1只取空间和材质
            same = ((d.get("states") or {}).get(sid) or {}).get("same_light")
            slots["keep_line"] = f["light_line"] if same else ""
            slots["new_line"] = "" if same else f["light_line"]
        head = fill(scene_tpl("正面" if view == "front" else "后续状态"), slots)
        return head + "\n\n" + prompt_of(P, sid)
    slots.update(features(P, sid))
    slots.update(space.view_facts(d, sid, view))
    slots["view_cn"] = space.VIEW_CN[view]
    by = {i.get("id"): i.get("name") for i in space.apply_state(d, sid)}
    slots["must_see"] = "、".join(by.get(i, i) for i in (spec or {}).get("must_see") or [])
    if view == "oblique":
        slots.update(oblique_slots(d))
        return fill(scene_tpl("斜俯"), slots)
    if view == "detail":
        return fill(scene_tpl("细节"), slots)
    return fill(scene_tpl("单机位补视角"), slots)


def gate(P, which):
    if check_prompts.run(P, which) != 0:
        sys.exit("⛔ 提示词门禁未过：先补齐/修正 02_提示词 下的文件。未发出任何出图请求。")
    if review.run(P, which) != 0:
        sys.exit("⛔ 内容核对未过：按核对意见改提示词并重新核对。未发出任何出图请求。")


def pair_row(P, sid):
    """配对表里该状态的一行（2026-11-30）。没有配对表就返回空 dict，由 pair_gate 负责拦。"""
    p = os.path.join(P, "01_总表", "配对.json")
    if not os.path.isfile(p):
        return {}
    try:
        d = jload(p)
    except Exception:  # noqa: BLE001
        return {}
    return (d.get("states") or {}).get(sid) or {}


def pair_gate(P):
    """多状态作业的配对门禁（2026-11-30 用户令）：表必须存在，check 必须 0 ✗。"""
    import pair as PAI
    pp = os.path.join(P, "01_总表", "配对.json")
    if not os.path.isfile(pp):
        sys.exit("⛔ 缺 01_总表/配对.json：没有配对表不许编译多状态作业（会配错脸与装造）。\n"
                 "   python -I -X utf8 scripts/pair.py init --project \"$P\"\n"
                 "   再按 references/20 第二节逐条核 faces / bodies，跑 pair.py check 过了再来。")
    if PAI.check(P) != 0:
        sys.exit("⛔ 配对门禁未过（逐条见上）：先修 配对.json 的 face / body / union，再编译多状态作业。"
                 "未发出任何出图请求。")


def is_full_change(P, sid):
    """配对表 full_change=true：整套换成另一个造型（2026-12-06 用户令），走 p2x→p3x，不进 p3b。"""
    return bool(pair_row(P, sid).get("full_change"))


def base_state(P, x, sid):
    """这套装造的基准状态：首状态或最近一个完全换装状态（配对表可用 base 指定）。
    2026-12-07（45 号）：配角档整套换装也不出新画报，它的所有状态都以首状态为基准。"""
    if is_support(x):
        return x["states"][0]["sid"]
    import pair as PAI
    p = os.path.join(P, "01_总表", "配对.json")
    d = jload(p) if os.path.isfile(p) else {"states": {}}
    return PAI.base_of(d, [s["sid"] for s in x["states"]], sid)


def char_asset_nodes(P, scope):
    """{sid: {"face":…, "body":…, "merge":…}}，从 p3a / p3x 的作业文件里收已完成节点（含上传的资产合图）。
    不因未完成作业退出：没完成的就是没有，下游作业按缺参考标 skipped。"""
    out = {}
    for ph in ("p3a", "p3x", "p3b"):
        for n in ["trial_" + ph] + ([ph] if scope == "full" else []):
            f = os.path.join(P, "_jobs", n + ".json")
            if not os.path.isfile(f):
                continue
            for j in jload(f).get("jobs", []):
                if j.get("state") != "done" or not j.get("node_id") or j.get("legacy"):
                    continue
                out_name = str(j.get("out") or "")
                if "_状态合图" in out_name:
                    k = "state_merge"
                # 2026-12-06 21:14 注：p3b 的 body/state_* 要收（下游按状态取它自己的三视图与状态脸）；
                # 早先怀疑「p3b 看见自己会让 merge 作业消失」是误判——那 3 条是 compiled_by=manual-split 的人工记录，
                # 编译器本来就不生成，跟扫描无关。
                elif "资产合图" in out_name or "资产合图" in str(j.get("name") or ""):
                    k = "merge"
                elif "_状态面部" in out_name:
                    k = "state_face"
                elif j.get("view") in ("face", "body"):
                    k = j["view"]
                else:
                    continue
                out.setdefault(j["sid"], {})[k] = j["node_id"]
    return out


def done_nodes(P, phase, scope, view=None, visual_pass=False):
    """上一阶段已完成的节点；全量阶段同时收试跑阶段的产物（试跑做过的不重做）。
    visual_pass=True 只收 review.py 已登记 pass 的作业（p3g 清理母版必须审过才能当参考）。"""
    names = ["trial_" + phase] + ([phase] if scope == "full" else [])
    out, found = {}, False
    for n in names:
        f = os.path.join(P, "_jobs", n + ".json")
        if not os.path.isfile(f):
            continue
        found = True
        d = jload(f)
        pend = [j["job_id"] for j in d["jobs"] if j.get("state") not in ("done", "skipped", "failed")]
        if pend:
            sys.exit(f"⛔ 上一阶段 {n} 还有 {len(pend)} 条未完成：{', '.join(pend[:6])}…")
        out.update({j["sid"]: j.get("node_id") for j in d["jobs"]
                    if j.get("state") == "done" and (view is None or j.get("view") == view)
                    and (not visual_pass or j.get("visual_verdict") == "pass")})
        if view is None:
            # 一个角色在 p3a 里有面部与三视图两条同 sid 的作业：下游要当参考的是「面部」那一格，
            # 后写的三视图会把 node_id 覆盖掉，所以这里按面部优先再回填一遍。
            face = {j["sid"]: j.get("node_id") for j in d["jobs"]
                    if j.get("state") == "done" and j.get("view") == "face"
                    and (not visual_pass or j.get("visual_verdict") == "pass")}
            for k, v in face.items():
                if v:
                    out[k] = v
    if not found:
        sys.exit(f"⛔ 上一阶段 {phase} 还没有作业文件")
    return out


def layout(assets, P=None):
    """{(sid, slot): (x, y, group)}；slot 0=设计稿列，1=终稿列。

    2026-11-26：改由 layout.py 分区定位——角色区 / 道具区 / 场景区各自一列，互不重叠；
    重出与临时节点走「额外生成区」，不再挤在状态列右侧。
    """
    if P:
        return LAY.asset_pos(P, assets)
    pos, y = {}, 0
    for t in ("char", "scene", "prop", "other"):
        group = [a for a in assets if a["type"] == t]
        if not group:
            continue
        for row, a in enumerate(group):
            gname = f"{a['id']} {a['name']}" if t == "char" else GROUP_OF[t]
            yy = y + row * (H + GAP_ROW)
            for col, s in enumerate(a["states"]):
                x = col * (CELL + GAP_STATE)
                pos[(s["sid"], 0)] = (x, yy, gname)
                pos[(s["sid"], 1)] = (x + W + GAP_IN, yy, gname)
                if t == "scene":   # 每个状态的轴测（p3f）贴在该状态终稿右侧
                    pos[(s["sid"], "view:axon")] = (x + 2 * (W + GAP_IN), yy, gname)
            if t == "scene":
                x0 = len(a["states"]) * (CELL + GAP_STATE)
                vs = ("sheet",) + tuple(space.VIEW_ORDER[1:])
                for n, st in enumerate(a["states"]):
                    for i, v in enumerate(vs):
                        pos[(st["sid"], "view:" + v)] = (x0 + (n * len(vs) + i) * (W + GAP_IN), yy, gname)
        y += len(group) * (H + GAP_ROW) - GAP_ROW + GAP_BAND
    return pos


def pick_trial(P, cfg, assets):
    chars = [a for a in assets if a["type"] == "char" and a.get("grade") == "A"] or \
            [a for a in assets if a["type"] == "char"]
    chars.sort(key=lambda a: -len(a["states"]))
    pick = chars[:2] if len(chars) > 1 and len(chars[1]["states"]) > 1 else chars[:1]
    if pick and len(pick[0]["states"]) < 2:
        multi = next((a for a in chars if len(a["states"]) > 1), None)
        if multi and multi not in pick:
            pick.append(multi)
    sids = []
    for a in pick:
        sids.append(a["states"][0]["sid"])
        next_state = next((s for s in a["states"][1:] if not is_reused(s)), None)
        if next_state:
            sids.append(next_state["sid"])
    cfg["trial"] = {"chars": [a["id"] for a in pick], "sids": sids}
    jsave(os.path.join(P, "_config.json"), cfg)
    print("试跑对象：" + "，".join(f"{a['id']} {a['name']}" for a in pick) + f"；状态 {sids}")
    if all(s.endswith("-1") for s in sids):
        print("⚠ 全剧没有多状态角色，试跑只验证 设定图→精修")
    return 0


def plan(P, cfg, assets):
    t2i, rf = cfg["models"]["t2i"]["model"], cfg["models"]["refine"]["model"]
    two = cfg.get("p3b_char_mode") == "two-pass"
    chars = [a for a in assets if a["type"] == "char"]
    rest_char = sum(sum(not is_reused(s) for s in a["states"][1:]) for a in chars)
    scenes = [x for x in assets if x["type"] == "scene"]
    nonscene = [x for x in assets if x["type"] != "scene"]
    rest_other = sum(sum(not is_reused(s) for s in a["states"][1:]) for a in nonscene if a["type"] != "char")
    rows = [("p2 角色/道具 -1 设定图", t2i, len(nonscene)),
            ("p3a 角色面部资产图（21:9）", STATE_B_MODEL["model"], len(chars)),
            ("p3a 角色无头三视图资产图（4:3）", STATE_B_MODEL["model"], len(chars))]
    # 2026-11-30 用户令：多状态默认出无头全身三视图 B（Seedream 5.5 / 3K / 4:3），
    # 联合图 U 只在配对表标 union（头身同变）时才有，two-pass 只在用户点名时才有。
    # 2026-12-06 用户令：完全换装（配对表 full_change）走 p2x 新画报 + p3x 新大头/全身，不进 p3b。
    no_costume = union_n = full_n = 0
    for a in chars:
        for st in a["states"][1:]:
            if is_reused(st):
                continue
            row = pair_row(P, st["sid"])
            if row.get("full_change"):
                full_n += 1
                continue
            union_n += 1 if row.get("union") else 0
            no_costume += 1 if row.get("no_costume") else 0
    rest_char -= full_n
    if full_n:
        rows += [("p2x 完全换装新画报（参考＝首状态大头三视图）", t2i, full_n),
                 ("p3x 完全换装新大头三视图（21:9）", STATE_B_MODEL["model"], full_n),
                 ("p3x 完全换装新全身三视图（4:3）", STATE_B_MODEL["model"], full_n)]
    if two:
        rows += [("p3b 角色其余状态设计稿（用户点名 two-pass）", t2i, rest_char),
                 ("p3c 角色其余状态精修", rf, rest_char)]
    else:
        rows += [("p3b 角色装造三视图（无头 4:3，Seedream 改状态）", "doubao-seedream-5-5", max(0, rest_char - no_costume)),
                 ("p3b 联合图 U（配对表标 union 才出）", rf, union_n)]
    rows += [("p3b 道具其余状态", rf, rest_other)]
    # 场景图后置到分境之后，张数由 scene_coverage.json 决定；还没有 coverage 时按每个状态 1 张基准图估
    cf = os.path.join(P, space.COV_FILE)
    if os.path.isfile(cf):
        sts = [st for r in jload(cf).get("scenes", []) for st in r.get("states", [])]
        first = {x["states"][0]["sid"] for x in scenes}
        rows += [("场景首状态基准图（coverage）", t2i, sum(1 for st in sts if st.get("state") in first)),
                 ("场景后续状态图（coverage，Seedream 5.5 直接终稿）", "doubao-seedream-5-5",
                  sum(1 for st in sts if st.get("state") not in first)),
                 ("p2b 补充视角（coverage，Seedream 5.5 直接终稿）", "doubao-seedream-5-5",
                  sum(len(st.get("supplemental_views") or []) for st in sts))]
    else:
        rows += [("场景基准图（未分境，按每状态 1 张粗估）", t2i, sum(len(x["states"]) for x in scenes))]
    rows += [("p3f 轴测诊断（默认 0；人工点名另算）", rf, 0)]
    # 2026-12-03 起 p3g 只清首状态那一张 Image 稿（后续状态与补视角由 Seedream 直接出终稿）。
    if os.path.isfile(cf):
        first_sids = {x["states"][0]["sid"] for x in scenes}
        scene_views = 0
        for rec in jload(cf).get("scenes", []):
            for st in rec.get("states", []):
                if st.get("unresolved"):
                    continue
                if st.get("state") in first_sids:
                    scene_views += 1
        rows += [("p3g Seedream 5.5 首状态 Image 稿清理", "doubao-seedream-5-5", scene_views)]
    total = sum(r[2] for r in rows)
    print(f"全剧出图预估（角色多状态模式：{'two-pass' if two else 'direct'}）")
    for name, m, n in rows:
        print(f"  {name}  {m} × {n}")
    by = {}
    for _, m, n in rows:
        by[m] = by.get(m, 0) + n
    print("  合计 " + "，".join(f"{m}×{n}" for m, n in by.items()) + f"；共 {total} 张（含试跑）")
    if cfg.get("budget_images") is None:
        cfg["budget_images"] = math.ceil(total * 1.3)
        jsave(os.path.join(P, "_config.json"), cfg)
        print(f"  已设图像预算 budget_images = {cfg['budget_images']}（预估 ×1.3，覆盖失败重试）")
    else:
        print(f"  当前图像预算 budget_images = {cfg['budget_images']}（已设，不覆盖）")
    return 0


def trial_terminal_sids(P):
    """试跑状态必须到终态（done/failed/skipped）才算跑过；只选名单不算。"""
    out = set()
    d = os.path.join(P, "_jobs")
    if not os.path.isdir(d):
        return out
    for name in os.listdir(d):
        if not (name.startswith("trial_") and name.endswith(".json")):
            continue
        try:
            data = jload(os.path.join(d, name))
        except Exception:
            continue
        for j in data.get("jobs", []):
            if j.get("state") in ("done", "failed", "skipped"):
                out.add(j.get("sid"))
    return out


def full_scope_sids(trial_sids, trial_jobs):
    """全量排除已尝试的试跑状态；失败/跳过保留终态，不重提。"""
    attempted = {j.get("sid") for j in trial_jobs
                 if j.get("state") in ("done", "failed", "skipped", "submitting", "submitted", "running")
                 or j.get("attempts", 0) > 0}
    return set(trial_sids) - attempted


def key(*parts):
    return "mv2-" + hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:24]


P4S_MAX_REFS = 10      # Seedream 5.5 image2image 最多 10 张参考


def p4s_template():
    f = os.path.join(REF, "33_站位图出图.md")
    m = re.search(r"```txt\n(.*?)```", io.open(f, encoding="utf-8").read(), re.S)
    if not m:
        sys.exit(f"⛔ {f} 里没有 ```txt 模板")
    return m.group(1).strip("\n")


def blocking_sections(text):
    """稿里的站位小节 {码: {code, name, text, line, beat, scene}}。
    李元袖 G 组稿在「## 三、站位」，一镜一段导演稿在每场开头「### 站位1-1A｜…」；
    两条路线都给 p4s 供同一份结构。"""
    import liyuanxiu as LY
    import blocking as BK
    if LY.is_liyuanxiu(text):
        return LY.parse(text).get("blocking") or {}
    return BK.parse(text)["defs"]


def p4s_eps(P, spec):
    import liyuanxiu as LY
    import blocking as BK
    eps = []
    for f in sorted(os.listdir(os.path.join(P, "06_分镜"))):
        m = re.match(r"(?i)EP(\d+)\.md$", f)
        if not m:
            continue
        t = io.open(os.path.join(P, "06_分镜", f), encoding="utf-8").read()
        if LY.is_liyuanxiu(t) or BK.has_blocking(t):
            eps.append(int(m.group(1)))
    spec = str(spec).strip().lower()
    if spec == "all":
        return eps
    want = set()
    for part in spec.replace("，", ",").split(","):
        part = part.strip()
        if "-" in part:
            x, y = part.split("-", 1)
            want.update(range(int(x), int(y) + 1))
        elif part:
            want.add(int(part))
    return [e for e in eps if e in want]


def p4s_jobs(P, cfg, assets, a):
    """站位图：每集每个被组引用的站位编号一条 Seedream 5.5 作业。
    参考＝场景终稿（p3g 首状态清理稿 / p3b、p2b 直出稿，均须 pass）＋在场角色资产合图；
    站位文字原样取稿里的小节（李元袖「## 三、站位」／一镜一段稿「### 站位1-1A｜…」）。
    机位口径按路线分：1024 锁参考图1 的机位与结构，李元袖按站位文字里的第一个机位。"""
    import liyuanxiu as LY
    import build_video_nodes as BV
    eps = p4s_eps(P, a.ep)
    if not eps:
        sys.exit("⛔ p4s 找不到带站位小节的稿：06_分镜/ 里对不上 --ep 的集，"
                 "或这些集没写「### 站位1-1A｜…」（李元袖稿则是「## 三、站位」）")
    amap, _ = BV.asset_nodes(P)
    by_sid = {}
    for x in assets:
        for s in x["states"]:
            by_sid[s["sid"]] = x
    tpl = p4s_template()
    # 画幅（2026-12-04 用户令：站位图竖屏暂不开启）：站位图是「在场景空景上站人」，
    # 画幅跟那张空景一致。2026-12-06 起场景终稿统一 21:9，默认值跟着改 21:9；
    # 旧项目在 _config 里显式写了 plate_ratio: 16:9 的仍按 16:9。
    # 成片 9:16 不再带过来——取条通道暂停；确需竖屏时由用户点名，在 _config 写 p4s_ratio: 9:16 并按 33 号六节先取条。
    plate_ratio = str(cfg.get("plate_ratio") or "21:9")
    ratio = str(cfg.get("p4s_ratio") or plate_ratio)
    if ratio != plate_ratio:
        print(f"⚠ p4s_ratio={ratio}、底图 {plate_ratio}：ref1 必须是该机位按 {ratio} 取的条，"
              f"先跑 screen_layout.py --ratio {ratio} --auto-x0 --crop-out 出底图，再拿它当参考图1"
              f"（站位图竖屏默认关闭，2026-12-04 用户令）")
    params = {"quality": "2K", "ratio": ratio, "count": 1}
    out = []
    for ep in eps:
        md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
        gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
        if not os.path.isfile(gj):
            print(f"⚠ EP{ep:02d} 缺 {os.path.relpath(gj, P)}：先跑 group_storyboard.py，本集不编站位图")
            continue
        groups = jload(gj).get("groups") or []
        _txt = io.open(md, encoding="utf-8").read()
        blocking = blocking_sections(_txt)
        # 机位口径（2026-12-03 用户令）：一镜一段稿只有一张场景终稿、一个机位，
        # 换机位就是让模型把没拍到的半个房间自己造出来（宙斯 EP04 五张图五个大厅）。
        # 所以 1024 锁死参考图1 的机位与结构；李元袖保留原口径（它那边有补充视角）。
        _lyx_ep = LY.is_liyuanxiu(_txt)
        cam_rule = ({"camera_line": "如果站位文字里写了多个机位，只按第一个机位拍这一帧。"}
                    if _lyx_ep else
                    {"camera_line": "【机位】与参考图1同一机位、同一焦距、同一透视，不换视角。",
                     "structure_line": "【结构锁定】门、窗、台阶、高台、王座、柱列、挂旗挂毯、"
                                       "长桌与沙盘的位置和数量一个都不改；石材颜色、墙面纹理、"
                                       "光斑方向不改。人物挡住的地方，按参考图1的结构露出。"})
        used = {}
        for g in groups:
            for code in g.get("blocking") or []:
                used.setdefault(code, []).append(g)
        for code, gs in used.items():
            sec = blocking.get(code)
            tag = f"EP{ep:02d} 站位图{code}"
            if not sec or not sec["text"]:
                print(f"⚠ {tag}：稿里没有 ### 站位{code}｜… 或没有文字，不编")
                continue
            sids = []
            for g in gs:
                for sid in g.get("refs") or []:
                    if sid not in sids:
                        sids.append(sid)
            scenes = [s for s in sids if s.startswith("S")]
            chars = [s for s in sids if s.startswith("C")]
            if len({s for s in scenes}) > 1:
                print(f"⚠ {tag}：用到它的组挂了多个场景 {'、'.join(scenes)}，按第一个 {scenes[0]} 出")
            items, refs, miss = [], [], []
            for sid in scenes[:1] + chars:
                k = resolve_node(sid, assets, amap)
                if not k:
                    miss.append(sid)
                    continue
                items.append((k, sid))
            if scenes and scenes[0] in miss:
                refs.append({"name": f"场景终稿:{scenes[0]}", "node_id": None})   # 没有场景就不出：标 skipped
            cut = items[P4S_MAX_REFS:]
            items = items[:P4S_MAX_REFS]
            if cut:
                print(f"⚠ {tag}：参考超过 {P4S_MAX_REFS} 张，截掉 {'、'.join(s for _, s in cut)}")
            if [s for s in miss if s.startswith("C")]:
                print(f"⚠ {tag}：这些角色没有可用参考图，不挂：{'、'.join(s for s in miss if s.startswith('C'))}")
            refs = [{"name": f"{'场景终稿' if s.startswith('S') else '资产合图'}:{s}", "node_id": k}
                    for k, s in items] + refs
            table = BV.render_ref_table(items, {s: by_sid.get(s.split(':')[0]) or {} for _, s in items})
            # 站位清单（2026-12-03）：人物一人一行、脚踩在哪、持物，机械填进模板；
            # 李元袖的站位是散文，取不到 people/structure，那几行整行不写，走原口径。
            folks = sec.get("people") or []
            people_txt = "\n".join(f"- {q['name']}｜{q['pos']}｜{q['face']}｜{q['dist']}｜"
                                    f"{q['foot']}｜{q['hold']}" for q in folks)
            count_line = ""
            if folks:
                count_line = (f"画面里只有这 {len(folks)} 个人：{'、'.join(q['name'] for q in folks)}；"
                              "不出现其他人物、群演、路人。")
            prompt = fill(tpl, dict(cam_rule, ratio=ratio, ref_table=table,
                                    scene=f"{code}｜{sec['name']}",
                                    structure=sec.get("structure") or "",
                                    count_line=count_line, people=people_txt,
                                    blocking="" if folks else sec["text"]))
            xx, yy = LAY.extra_slot(P, f"站位图EP{ep:02d}-{code}")
            out.append({"job_id": f"p4s:EP{ep:02d}:{code}", "kind": "p4s", "ep": ep, "code": code,
                        "name": f"EP{ep:02d}·站位图{code}", "sid": f"站位图{code}",
                        "asset": sec["name"], "type": "blocking", "model": "doubao-seedream-5-5",
                        "params": dict(params), "prompt": prompt, "refs": refs, "max_refs": P4S_MAX_REFS,
                        "out": f"05_多状态/_站位图/EP{ep:02d}_{code}.png",
                        "x": xx, "y": yy, "group": "站位图",
                        "groups": [g["g"] for g in gs], "compiled_by": "build_jobs"})
        extra = sorted(set(blocking) - set(used))
        if extra:
            print(f"· EP{ep:02d} 站位小节 {'、'.join(extra)} 没有组在【参考】里引用，不编")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--phase", required=True,
                    choices=["plan", "pick-trial", "p2", "p2b", "p3a", "p2x", "p3x", "p3b", "p3c", "p3d", "p3e", "p3f", "p3g", "p4s"])
    ap.add_argument("--ep", default="all", help="p4s 用：1 / 1-3 / 1,3,5 / all（只认写了站位小节的集）")
    ap.add_argument("--scope", default="full", choices=["trial", "full"])
    ap.add_argument("--only", default="", help="只编这些状态，逗号分隔，如 S001-1")
    ap.add_argument("--force-full", action="store_true",
                    help="用户明确要求跳过试跑/预算门时使用；默认禁止，用了必须在回复里写明风险")
    ap.add_argument("--redo", default="",
                    help="用户明确要求重出的状态号，逗号分隔；p3d 可写 S002-1@back 只重出一个角度，"
                         "写 S002-1 是该状态全部角度。没有用户原话不得使用")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    cfg = jload(os.path.join(P, "_config.json"))
    if not (cfg.get("models") or {}).get("t2i"):
        sys.exit(f"⛔ {P}/_config.json 里没有 models.t2i，这不是 init_project 建出来的项目配置（旧项目或手写的）。\n"
                 "   补法：python -I -X utf8 scripts/init_project.py --root <上级目录> --title <剧名> "
                 "--script <剧本> --style … --aspect … --video-resolution … --force\n"
                 "   --force 会按当前模型表重写 _config.json，剧本 sha256 不变就不影响已封存的稿。")
    tbl = os.path.join(P, "01_总表", "assets.json")
    if not os.path.isfile(tbl):
        sys.exit(f"⛔ 缺 {tbl}：流程①的总表还没落盘（table.py render 之后才有 assets.json），"
                 "没有总表就编不了作业。")
    assets = jload(tbl)["assets"]
    if a.phase == "pick-trial":
        # 场景资产后置：角色试跑只选角色，不把场景状态自动混入 trial。
        return pick_trial(P, cfg, assets)
    if a.phase == "plan":
        return plan(P, cfg, assets)
    two = cfg.get("p3b_char_mode") == "two-pass"
    if a.phase == "p3c" and not two:
        sys.exit("⛔ p3c 只在 p3b_char_mode=two-pass 时使用")
    trial = set((cfg.get("trial") or {}).get("sids") or [])
    # 2026-11-27 加：全量出图前必须有试跑终态、必须有预算，否则一律不编（防止未验证就放量烧钱）
    if a.scope == "full" and a.phase in ("p2", "p2b", "p3a", "p2x", "p3x", "p3b", "p3g") and not getattr(a, "force_full", False):
        if not trial:
            sys.exit("⛔ 还没选试跑对象：全量出图前必须先 --phase pick-trial，并把试跑批次跑到终态。"
                     "用户明确要求跳过试跑时才能加 --force-full（回复里要写明风险）。")
        not_terminal = sorted(trial - trial_terminal_sids(P))
        if not_terminal:
            sys.exit("⛔ 试跑状态还没到终态：" + "、".join(not_terminal) +
                     "。done/failed/skipped 都算终态；先完成或隔离它们，再全量出图。")
        if not cfg.get("budget_images"):
            sys.exit("⛔ _config.json 没有 budget_images：先跑 --phase plan 估张数并写进配置，再全量出图。")
    if a.scope == "trial":
        if not trial:
            sys.exit("⛔ 还没选试跑对象：先 --phase pick-trial")
        want = lambda sid: sid in trial  # noqa: E731
        sel = "trial"
    else:
        trial_file = os.path.join(P, "_jobs", "trial_" + a.phase + ".json")
        trial_jobs = jload(trial_file).get("jobs", []) if os.path.isfile(trial_file) else []
        eligible = full_scope_sids(trial, trial_jobs)
        want = lambda sid: sid not in trial or sid in eligible  # noqa: E731

    only = {x.strip() for x in getattr(a, "only", "").split(",") if x.strip()}
    if only:
        _want = want
        want = lambda sid: _want(sid) and sid in only  # noqa: E731
        sel = None
    t2i, rf = cfg["models"]["t2i"], cfg["models"]["refine"]
    pos = layout(assets, P)
    jobs = []

    def add(phase, s, x, model, prompt, refs, out, slot, view=None, params=None, xy=None, tag="", headless=False):
        key = (s["sid"], "view:" + view if view else slot)
        if xy:
            xx, yy = xy
            g = pos[key][2] if key in pos else (f"{x['id']} {x['name']}" if x["type"] == "char" else "道具区")
        elif key in pos:
            xx, yy, g = pos[key]
        else:
            # 老项目的 _layout.json 里没有这一列（p3a 三列是 2026-12-01 才加的）：落到额外生成区，
            # 不猜坐标、不压旧图。
            xx, yy = LAY.extra_slot(P, s["sid"] + (f"·{space.VIEW_CN.get(view, view)}" if view else ""))
            g = f"{x['id']} {x['name']}" if x["type"] == "char" else "道具区"
        j = {"job_id": f"{phase}:{s['sid']}" + (f":{view}" if view else "") + (f":{tag}" if tag else ""),
             "name": s["sid"] + (f"·{space.VIEW_CN[view]}" if view else "") + (f"·{tag}" if tag else ""),
             "sid": s["sid"],
             "asset": x["name"], "type": x["type"], "model": model["model"], "params": params or model["params"],
             "prompt": prompt, "refs": refs, "out": out, "x": xx, "y": yy, "group": g,
             "compiled_by": "build_jobs"}
        if view:
            j["view"] = view
        if headless:      # 无头三视图只补服装结构，不当视频角色参考（20 号文件第九节）
            j["headless"] = True
        jobs.append(j)

    plans = space.plan_nodes(P)
    no_arch = []

    # Scene generation is gated by post-storyboard coverage. Assets.json remains the
    # scene inventory; coverage only selects which space/state/view actually needs an image.
    coverage_path = os.path.join(P, "01_总表", "空间档案", "scene_coverage.json")
    coverage = {}
    if os.path.isfile(coverage_path):
        try:
            raw_cov = jload(coverage_path)
            for rec in raw_cov.get("scenes", []):
                if rec.get("sid"):
                    coverage[rec["sid"]] = rec
        except Exception as e:
            sys.exit(f"⛔ scene_coverage.json 无法解析：{e}")

    def cov_state(sid):
        root = sid.rsplit("-", 1)[0]
        rec = coverage.get(sid) or coverage.get(root)
        if not rec:
            return None
        for st in rec.get("states", []):
            if st.get("state") == sid:
                return st
        return rec if rec.get("state") == sid else None

    def unresolved_cov(sid):
        c = cov_state(sid)
        return (c or {}).get("unresolved") or []

    def camera_for_view(d, view, c):
        """将 coverage 明确的机位映射到 view_facts；禁止缺坐标时退回默认机位。
        detail 只取 focus；其余视角取 at/look。"""
        d2 = dict(d)
        d2["views"] = dict(d.get("views") or {})
        if view == "detail":
            if not c.get("focus"):
                sys.exit("⛔ coverage 的 detail 缺 focus，拒绝猜细节对象")
            d2["views"]["detail"] = {"focus": c["focus"]}
            return d2
        cam = c.get("camera") or c
        if not isinstance(cam.get("at"), list) or not isinstance(cam.get("look"), list):
            sys.exit(f"⛔ coverage 的 {view} 缺 camera.at/look，拒绝使用默认视角")
        d2["views"][view] = {"at": cam["at"], "look": cam["look"]}
        if isinstance(cam.get("eye"), (int, float)):
            # 斜俯的机位高度：view_facts 不用它，但要带到提示词的 {eye} 槽位
            d2["views"][view]["eye"] = cam["eye"]
        return d2

    cov_checked = []

    def cov_gate():
        """场景作业编译前跑一次 space.py coverage 门禁；不过就不出清单。"""
        if cov_checked:
            return
        errs, warns, n = space.check_coverage(P)
        for w in warns:
            print("⚠ " + w)
        if errs:
            for e in errs:
                print("✗ " + e)
            sys.exit(f"⛔ scene_coverage.json 门禁未过（{len(errs)} 条）：修好后重跑 space.py coverage。未发出任何出图请求。")
        cov_checked.append(n)

    def requested_views(sid):
        c = cov_state(sid) or {}
        return [v for v in c.get("supplemental_views", []) if isinstance(v, dict)]

    def scene_ok(x):
        d = arch_of(P, x["id"])
        if d is None:
            no_arch.append(x["id"])
        return d

    def plan_ref(sid):
        return {"name": f"平面图:{sid}", "node_id": plans.get(sid)}

    # 场景正面 = Lib Image 标准画质 2K（2026-11-11 用户定）；_config.models.scene_front.params 可覆盖
    # 2026-12-03：只有首状态走 Image（提示词带防脏段压噪点色块），以首状态为参考的后续状态/补视角
    # 一律 Seedream 5.5 直接 2K 出终稿，不再走「Image 出图 → p3g 洗图」两道。
    # 2026-12-06：t2i 一律 count=1（2026-12-06 用户令：画报每次只出一张）
    front_params = dict(t2i["params"], quality="medium", resolution="2K", count=1)
    single_params = dict(t2i["params"], count=1)
    front_params.update(((cfg["models"].get("scene_front") or {}).get("params")) or {})
    SD_SCENE = {"model": "doubao-seedream-5-5"}
    # 2026-12-06 用户令：场景 Seedream 成图统一 5.5 / 2K / 21:9。首状态源图仍是 16:9，
    # 由 p3g 清理时按原空间逻辑扩到 21:9；p3b/p2b 直接出 21:9。
    SD_SCENE_PARAMS = {"quality": "2K", "ratio": "21:9", "count": 1}

    if a.phase == "p2":
        light_skipped = 0
        for x in assets:
            if is_light(x):   # 45 号：龙套/群演不出画报，走 build_light_jobs.py
                light_skipped += 1
                continue
            s = x["states"][0]
            if not want(s["sid"]):
                continue
            p2_params = dict(single_params, quality="medium", resolution="2K") if is_support(x) else single_params
            if x["type"] == "scene":
                root_sid = s["sid"].rsplit("-", 1)[0]
                c = cov_state(s["sid"])
                if not c:
                    if only and s["sid"] in only:
                        sys.exit(f"⛔ {s['sid']} 没有 scene_coverage.json 记录；分境完成后才能编译场景图")
                    continue    # 分境之前 / 分境没用到的场景不出图
                cov_gate()      # 门禁通过即可全量编译 coverage 里的场景，不必手写 --only
                if unresolved_cov(s["sid"]):
                    print(f"⚠ {s['sid']} coverage 有 unresolved，本次跳过：{unresolved_cov(s['sid'])}")
                    continue
                d = scene_ok(x)
                if d is None:
                    continue
                primary = c.get("primary_view")
                if not isinstance(primary, dict) or not primary.get("view"):
                    sys.exit(f"⛔ {s['sid']} coverage 缺 primary_view，拒绝猜机位")
                if primary["view"] not in ("front", "back", "left", "right"):
                    sys.exit(f"⛔ {s['sid']} primary_view 不支持：{primary['view']}")
                # 基准图是这个空间的第一张图，没有可参考的透视图：无论 view 标签是什么，
                # 都走「正面」模板（只挂平面图），机位换成 coverage 给的坐标。
                dv = camera_for_view(d, "front", primary)
                refs = [plan_ref(s["sid"])]  # 平面图始终是强制参考
                library_ref = scene_library_ref(P, s["sid"])
                if library_ref:
                    refs.append(library_ref)
                add("p2", s, x, t2i, scene_prompt(P, cfg, x, s["sid"], "front", dv),
                    refs, f"03_设定图/{root_sid}_基准.png", 0, params=front_params)
                continue
            if x["type"] == "char":
                # 2026-12-06 用户令：画报每次只出一张，不再出两张挑一张
                add("p2", s, x, t2i, sheet(P, s["sid"], (cfg.get("style_overrides") or {}).get(s["sid"]) or cfg["style"],
                                           x["name"], look_of(cfg), cfg),
                    [], f"03_设定图/{s['sid']}.png", 0, params=single_params)
            else:
                add("p2", s, x, t2i, prompt_of(P, s["sid"]), [], f"03_设定图/{s['sid']}.png", 0, params=p2_params)
        if light_skipped:
            print(f"p2 跳过 {light_skipped} 个 45 号轻资产（龙套/群演）：它们的画报/清理版走 "
                  "build_light_jobs.py --phase poster / clean")

    elif a.phase == "p3a":
        # 2026-12-01 恢复批量：两段式（面部 21:9 ＋ 无头三视图 4:3）各编一条作业，一次编完全部角色，
        # 进 mcp_jobs 的 50 条在途轨道并发跑。2026-11-29 停用是因为它出 v2 五元素总图，不是批量本身的问题。
        base = done_nodes(P, "p2", a.scope)
        if not base:
            sys.exit("⛔ p2 设定图还没有已完成节点：p3a 以该角色的 p2 节点为唯一参考，先跑 --phase p2。")
        SD = {"model": "doubao-seedream-5-5"}
        made = 0
        for x in assets:
            if x["type"] != "char" or not x["states"]:
                continue
            if is_light(x):   # 45 号：轻资产没有两段式
                continue
            s = x["states"][0]
            sid = s["sid"]
            if is_reused(s) or not want(sid):
                continue
            if is_nonhuman(P, sid):
                # 非人类首状态（兽形/宠物）：产物是 p2 的非人类资产图（主体占满，不画剪影与刻度线），
                # 颈托+人体三视图对它无意义，不编两段式（2026-12-03）
                continue
            fp, made_f = ensure_face_prompt(P, sid, full=False)
            bp, made_b = ensure_body_prompt(P, sid, base.get(sid))
            if made_f or made_b:
                print(f"  自动拼提示词 {sid}：" + "、".join(
                    x for x, m in ((f"{sid}_面部_21x9.txt", made_f), (f"{sid}_三视图_4x3.txt", made_b)) if m))
            ref = [{"name": f"p2:{sid}", "node_id": base.get(sid)}]
            # 2026-12-07 用户令：配角只降「三视图」到 2K；首图大头仍 3K（用户只说了三视图）
            add("p3a", s, x, SD, io.open(fp, encoding="utf-8").read().strip(), ref,
                f"04_精修/{sid}_面部.png", 1, view="face",
                params={"quality": "3K", "ratio": "21:9", "count": 1})
            jobs[-1]["modeType"] = "image2image"
            add("p3a", s, x, SD, io.open(bp, encoding="utf-8").read().strip(), ref,
                f"04_精修/{sid}_三视图.png", 1, view="body",
                params={"quality": "2K" if is_support(x) else "3K", "ratio": "4:3", "count": 1})
            jobs[-1]["modeType"] = "image2image"
            made += 1
        print(f"p3a 编译 {made} 个角色 × 2 张（面部 21:9 / 三视图 4:3，Seedream 5.5 / 3K）；"
              "两张互不依赖，可同批并发。出完跑 stitch_assets.py 拼资产合图。")

    elif a.phase == "p2x":
        # 2026-12-06 用户令：完全换装（服装整套换成另一个造型）出新画报。
        # 新画报以首状态的大头三视图为唯一面部参考；设计（原文卡/清单/40 号句式）与原流程不变。
        need_char = any(x["type"] == "char" and len(x["states"]) > 1 for x in assets)
        if need_char:
            pair_gate(P)
        faces = done_nodes(P, "p3a", a.scope, view="face")
        made = 0
        for x in assets:
            if x["type"] != "char" or len(x["states"]) < 2:
                continue
            if is_light(x):   # 45 号：轻资产不做完全换装新画报
                continue
            first = x["states"][0]["sid"]
            for s in x["states"][1:]:
                if is_reused(s) or not want(s["sid"]) or not is_full_change(P, s["sid"]):
                    continue
                if is_support(x):
                    continue      # 45 号：配角其余装造以首图画报为参考直出，不做额外画报
                if is_nonhuman(P, s["sid"]):
                    sys.exit(f"⛔ {s['sid']} 是非人类状态，不该标 full_change（非人类状态走 p3b 单张资产图）")
                body = sheet(P, s["sid"], (cfg.get("style_overrides") or {}).get(s["sid"]) or cfg["style"],
                             x["name"], look_of(cfg), cfg)
                add("p2x", s, x, t2i, AP.POSTER_FACE_REF + "\n\n" + body,
                    [{"name": f"p3a面部:{first}", "node_id": faces.get(first)}],
                    f"03_设定图/{s['sid']}.png", 0, params=single_params)
                jobs[-1]["modeType"] = "image2image"
                made += 1
        if not made:
            print("没有要出新画报的状态：配对表里没有 full_change=true 的状态（或都不在本次范围）")
        else:
            print(f"p2x 编译 {made} 张完全换装新画报（{t2i['model']}，参考＝首状态大头三视图，只锁脸）；"
                  "出完挑图后跑 asset_prompts --sid <sid> 出新面部提示词，再 --phase p3x。")

    elif a.phase == "p3x":
        # 完全换装的两段式：大头三视图 = [新画报(服装发型), 首状态大头(脸)]；全身三视图 = [新画报]，按原流程。
        posters = done_nodes(P, "p2x", a.scope)
        faces = done_nodes(P, "p3a", a.scope, view="face")
        SD = {"model": "doubao-seedream-5-5"}
        made = 0
        for x in assets:
            if x["type"] != "char" or len(x["states"]) < 2:
                continue
            if is_light(x):   # 45 号：轻资产不做 p3x
                continue
            first = x["states"][0]["sid"]
            for s in x["states"][1:]:
                sid = s["sid"]
                if is_reused(s) or not want(sid) or not is_full_change(P, sid):
                    continue
                fp, made_f = ensure_face_prompt(P, sid, full=True)
                bp, made_b = ensure_body_prompt(P, sid, posters.get(sid))
                if made_f or made_b:
                    print(f"  自动拼提示词 {sid}：" + "、".join(
                        x for x, m in ((f"{sid}_面部_21x9.txt", made_f), (f"{sid}_三视图_4x3.txt", made_b)) if m))
                ftxt = io.open(fp, encoding="utf-8").read().strip()
                if "延用其所有面部信息" not in ftxt:
                    sys.exit(f"⛔ {os.path.relpath(fp, P)} 是单参考的旧面部提示词：完全换装要挂两张参考，"
                             f"先确认配对表 {sid}.full_change=true，再重跑 asset_prompts.py --sid {sid}")
                poster = {"name": f"p2x:{sid}", "node_id": posters.get(sid)}
                lock = {"name": f"p3a面部:{first}", "node_id": faces.get(first)}
                # 2026-12-06：用户给的两参考面部模板里写的是 {{Image 1}}／{{Image 2}}，
                # 按 refs 顺序换成 {{Node <id>}}，保证平台认得出是哪两张图。
                body_txt = (ftxt.replace("{{Image 1}}", "{{Node %s}}" % poster["node_id"])
                                .replace("{{Image 2}}", "{{Node %s}}" % lock["node_id"]))
                add("p3x", s, x, SD, body_txt, [poster, lock],
                    f"04_精修/{sid}_面部.png", 1, view="face",
                    params={"quality": "3K", "ratio": "21:9", "count": 1})
                jobs[-1]["modeType"] = "image2image"
                add("p3x", s, x, SD, io.open(bp, encoding="utf-8").read().strip(), [poster],
                    f"04_精修/{sid}_三视图.png", 1, view="body",
                    params={"quality": "3K", "ratio": "4:3", "count": 1})
                jobs[-1]["modeType"] = "image2image"
                made += 1
        print(f"p3x 编译 {made} 个完全换装状态 × 2 张（面部 21:9 两张参考 / 三视图 4:3 参考新画报，Seedream 5.5 / 3K）；"
              "出完 stitch_assets.py 拼合图，以它为基准的后续状态再跑 p3b。")

    elif a.phase == "p3b":
        # 只有存在多状态角色时才依赖 p3a；纯场景/道具项目没有 p3a 作业文件，不能因此卡死
        need_char = any(x["type"] == "char" and len(x["states"]) > 1 for x in assets)
        if need_char:
            pair_gate(P)          # 2026-11-30 用户令：配对表不存在或 check 不过，一条多状态作业都不许编
        char_ref = done_nodes(P, "p3a", a.scope) if need_char else {}
        # 2026-12-06 用户令：非完全换装状态只用 Seedream 改状态，衣服沿用这套装造——参考必须带衣服，
        # 取「这套装造基准状态」（首状态或最近一个完全换装状态）的资产合图；只有面部的节点不带衣服，不再用。
        asset_nodes = char_asset_nodes(P, a.scope) if need_char else {}
        full_skipped = []
        base_ref = done_nodes(P, "p2", a.scope)
        # 首状态的 p3g 清理稿是 21:9 母版：后续状态优先拿它当参考图1，避免从 16:9 源图再扩一次。
        # 没跑 p3g 时退回 p2，由「后续状态」模板里的条件扩图句兜住。
        clean_ref = {}
        if (os.path.isfile(os.path.join(P, "_jobs", "p3g.json"))
                or os.path.isfile(os.path.join(P, "_jobs", "trial_p3g.json"))):
            clean_ref = done_nodes(P, "p3g", a.scope, visual_pass=True)
        for x in assets:
            if is_light(x):   # 45 号：轻资产多状态也不出三视图/合图
                continue
            first = x["states"][0]["sid"]
            for s in x["states"][1:]:
                if is_reused(s) or not want(s["sid"]):
                    continue
                if x["type"] == "char":
                    if is_nonhuman(P, s["sid"]):
                        # 非人类状态（兽形/宠物）：不出口人两段式，只出一张非人类资产图
                        # （主体完整占满，无剪影与刻度线），参考为空、纯文本起稿（2026-12-03）
                        add("p3b", s, x, t2i,
                            nonhuman_sheet(P, s["sid"], (cfg.get("style_overrides") or {}).get(s["sid"]) or cfg["style"],
                                           x["name"], look_of(cfg)),
                            [], f"03_设定图/{s['sid']}.png", 0, tag="非人类资产图", params=single_params)
                        continue
                    if is_full_change(P, s["sid"]) and not is_support(x):
                        # 完全换装：新画报（p2x）→ 新大头＋全身（p3x），不在这里改状态
                        full_skipped.append(s["sid"])
                        continue
                    bsid = base_state(P, x, s["sid"])
                    bnode = (asset_nodes.get(bsid) or {}).get("merge")
                    ref = [{"name": f"资产合图:{bsid}", "node_id": bnode}]
                    if not char_ref.get(first) and str(x.get("grade") or "").upper() == "C":
                        # C 级群众包首状态是兽形（犬）时没有 p3a 面部可参考；B 本来就是无头三视图，
                        # 装造全在文本里，允许纯文本起稿（2026-12-03）
                        ref = []
                    row = pair_row(P, s["sid"])
                    if two:   # 锁脸放在设计段，Seedream 只管成像（旧流程实测结论）；two-pass 只在用户点名时开
                        add("p3b", s, x, t2i, FACE_ONLY + "\n\n" + sheet(P, s["sid"], cfg["style"], x["name"], look_of(cfg), cfg),
                            ref, f"05_多状态/_设计稿/{s['sid']}.png", 0, params=single_params)
                        continue
                    # 2026-11-30 用户令：非首状态默认只出一种形态——无头全身三视图 B（4:3），只画这套装扮。
                    # 提示词由 asset_prompts.py --state 生成，不允许在 build_jobs 里拼一段剧情描述。
                    # 2026-12-06 21:01 用户新规：**装造未变、只是状态变**（受伤/湿身/脏污/破损/穿着状态调整）时，
                    # 以所属装造的合图为参考，用 Seedream 5.5 分别出「状态化全身三视图」与「状态化头部三视图」。
                    # 状态脸/状态合图一律带「状态」字样旁挂，不占 <sid>_面部.png / <sid>_资产合图.png 这两个老名字——
                    # 那两个名字在全系统里的含义是「这套装造的脸和合图」，占了会让 pair.verify、char_asset_nodes、
                    # 分镜绑定全部指错人。
                    if not row.get("no_costume"):
                        try:
                            ftxt2, btxt2 = AP.state_pair(P, s["sid"])
                            has_sv = True
                        except SystemExit:
                            has_sv = False
                        if has_sv:
                            add("p3b", s, x, STATE_B_MODEL, with_design_preservation(P, s["sid"], btxt2), ref,
                                f"04_精修/{s['sid']}_三视图.png", 1, tag="状态全身", headless=True)
                            add("p3b", s, x, STATE_FACE_MODEL, with_design_preservation(P, s["sid"], ftxt2), ref,
                                f"04_精修/{s['sid']}_状态面部.png", 1, tag="状态面部", view="state_face",
                                params={"quality": "3K", "ratio": "21:9", "count": 1})
                            jobs[-1]["modeType"] = "image2image"
                        else:
                            # 老项目没有 state_visual：退回只出无头 B，不阻断；状态脸留空，分镜仍用装造基准脸
                            bp = os.path.join(P, STATE_B_FILE.format(sid=s["sid"]))
                            if not os.path.isfile(bp):
                                sys.exit(f"⛔ {s['sid']} 缺多状态装造提示词 {os.path.relpath(bp, P)}："
                                         f"补总表 state_visual（身上/脸/头发三行）走新规，或先跑 asset_prompts --state 出老版 B。")
                            btxt = with_design_preservation(P, s["sid"], io.open(bp, encoding="utf-8").read().strip())
                            # 2026-12-07 用户示法：B 的参考用基准状态的无头三视图，不用合图
                            # （合图左列带脸，短提示词下模型会把头与脸画回来）
                            bn = asset_nodes.get(bsid) or {}
                            if bn.get("body"):
                                ref = [{"name": f"三视图:{bsid}", "node_id": bn["body"]}]
                            add("p3b", s, x, STATE_B_MODEL, btxt, ref,
                                f"04_精修/{s['sid']}_三视图.png", 1, tag="装造B", headless=True)
                            print(f"  · {s['sid']} 没写 state_visual：只出无头 B，未出状态面部（老项目兼容路径）")
                    # 只有配对表明确标了 union（头身同变：湿发、伤妆、展翼）才另出一张联合图 U，放额外生成区
                    if row.get("union"):
                        ux, uy = LAY.extra_slot(P, s["sid"] + "·联合图")
                        add("p3b", s, x, rf,
                            FACE_ONLY + "\n\n" + prompt_of(P, s["sid"]) + "\n\n" + STATE_FIG
                            + ("\n\n" + check_tension.preservation_block(P, s["sid"])
                               if check_tension.preservation_block(P, s["sid"]) else ""),
                            ref, f"05_多状态/{s['sid']}.png", 1, xy=(ux, uy), tag="联合图")
                elif x["type"] == "scene":   # 后续状态：Seedream 5.5 / 2K 以首状态 Image 稿为参考直接出终稿
                    c = cov_state(s["sid"])
                    if not c:
                        if only and s["sid"] in only:
                            sys.exit(f"⛔ {s['sid']} 没有 scene_coverage.json 记录；分境没用到的状态不出图")
                        continue
                    cov_gate()
                    if unresolved_cov(s["sid"]):
                        print(f"⚠ {s['sid']} coverage 有 unresolved，本次跳过：{unresolved_cov(s['sid'])}")
                        continue
                    d = scene_ok(x)
                    if d is None:
                        continue
                    if not isinstance(c.get("primary_view"), dict):
                        sys.exit(f"⛔ {s['sid']} coverage 缺 primary_view，拒绝猜机位")
                    # 后续状态是在首状态基准图上改状态，机位必须和首状态一致，否则参考图1角度对不上
                    pv0 = (cov_state(first) or {}).get("primary_view") or {}
                    pv = c["primary_view"]
                    if (pv.get("at"), pv.get("look")) != (pv0.get("at"), pv0.get("look")):
                        sys.exit(f"⛔ {s['sid']} 的 primary_view 与首状态 {first} 不同：后续状态图在首状态基准图上改，"
                                 "机位必须一致；要换角度请把该角度写进 supplemental_views")
                    d = camera_for_view(d, "front", pv)
                    ref_first = clean_ref.get(first) or base_ref.get(first)
                    ref_name = f"p3g:{first}" if clean_ref.get(first) else f"p2:{first}"
                    add("p3b", s, x, SD_SCENE, scene_prompt(P, cfg, x, s["sid"], "next", d),
                        [{"name": ref_name, "node_id": ref_first}, plan_ref(s["sid"])],
                        f"05_多状态/{s['sid']}.png", 1, params=dict(SD_SCENE_PARAMS))
                    jobs[-1]["modeType"] = "image2image"
                else:
                    kind, keep = {"scene": ("场景", "空间结构、建筑形制、门窗朝向与固定陈设位置"),
                                  "prop": ("道具", "形制、比例、结构与基础材质")}.get(
                                      x["type"], ("资产", "基础形态与结构"))
                    add("p3b", s, x, rf, SAME_SPACE.format(kind=kind, keep=keep) + "\n\n" + prompt_of(P, s["sid"]),
                        [{"name": f"p2:{first}", "node_id": base_ref.get(first)}], f"05_多状态/{s['sid']}.png", 1)
        if full_skipped:
            print(f"完全换装状态不在 p3b 里改状态（走 --phase p2x 新画报 → --phase p3x 新大头＋全身）："
                  f"{'、'.join(full_skipped)}")
        lack = sorted({r["name"].split(":", 1)[1] for j in jobs if j["type"] == "char"
                       for r in j["refs"] if r["name"].startswith("资产合图:") and not r.get("node_id")})
        if lack:
            print(f"⚠ 这些装造基准还没有资产合图节点，以它为基准的状态会标 skipped：{'、'.join(lack)}"
                  "（首状态跑完 p3a、完全换装跑完 p3x 后，stitch_assets.py 拼合图并上传登记，再重编 p3b）")

    elif a.phase == "p2b":      # 后置单机位补图：按 scene_coverage.json 的明确需求编译
        front = done_nodes(P, "p2", a.scope)
        clean = {}
        if (os.path.isfile(os.path.join(P, "_jobs", "p3g.json"))
                or os.path.isfile(os.path.join(P, "_jobs", "trial_p3g.json"))):
            clean = done_nodes(P, "p3g", a.scope, visual_pass=True)
        f3b = os.path.join(P, "_jobs", ("trial_" if a.scope == "trial" else "") + "p3b.json")
        later = done_nodes(P, "p3b", a.scope) if os.path.isfile(f3b) else {}
        for x in assets:
            if x["type"] != "scene":
                continue
            d = scene_ok(x)
            if d is None:
                continue
            for s in x["states"]:
                sid = s["sid"]
                if not want(sid):
                    continue
                c = cov_state(sid)
                if not c:
                    if only and sid in only:
                        sys.exit(f"⛔ {sid} 没有 scene_coverage.json 记录；不能编译补充视角")
                    continue
                cov_gate()
                if unresolved_cov(sid):
                    print(f"⚠ {sid} coverage 有 unresolved，本次跳过：{unresolved_cov(sid)}")
                    continue
                # 补充视角只参考「本状态」的基准图：首状态取 p3g 清理母版（没有则 p2），后续状态取 p3b，不借用别的状态
                if sid == x["states"][0]["sid"]:
                    front_node = clean.get(sid) or front.get(sid)
                else:
                    front_node = later.get(sid)
                base = c.get("primary_view") or {}
                for spec in requested_views(sid):
                    view = spec["view"]
                    if view not in ("back", "left", "right", "detail", "oblique"):
                        sys.exit(f"⛔ {sid} supplemental_views 不支持机位 {view}")
                    # 转角按 coverage 基准机位算（参考图1就是按它出的），不按档案旧 front
                    dv = camera_for_view(camera_for_view(d, "front", base), view, spec)
                    # 基准图缺失时 node_id 为空 → 作业标 skipped，不退化成只挂平面图出图
                    refs = [{"name": f"基准:{sid}", "node_id": front_node}, plan_ref(sid)]
                    add("p2b", s, x, SD_SCENE, scene_prompt(P, cfg, x, sid, view, dv, spec),
                        refs, f"03_设定图/{sid}_{space.VIEW_CN[view]}.png", 1,
                        params=dict(SD_SCENE_PARAMS), view=view)
                    jobs[-1]["modeType"] = "image2image"

    elif a.phase == "p3g":      # Seedream 5.5：首状态 Image 稿清理，并按原空间逻辑扩到 21:9
        cleanup_model = {"model": "doubao-seedream-5-5", "name": "Seedream 5.5",
                         "params": {"quality": "2K", "ratio": "21:9", "count": 1}}
        source_jobs = []
        prefixes = ("trial_", "") if a.scope == "full" else ("trial_",)
        for phase in ("p2", "p3b", "p2b"):
            for prefix_name in prefixes:
                jf = os.path.join(P, "_jobs", prefix_name + phase + ".json")
                if not os.path.isfile(jf):
                    continue
                try:
                    data = jload(jf)
                    if isinstance(data, dict) and isinstance(data.get("jobs"), list):
                        source_jobs.extend(j for j in data["jobs"] if isinstance(j, dict))
                except Exception:
                    continue
        source_jobs = [j for j in source_jobs if j.get("type") == "scene" and j.get("sid")
                       # 2026-12-03：默认只清首状态 p2 的 Image 稿。p3b 后续状态与 p2b 补充机位
                       # 已由 Seedream 5.5 以首状态为参考直接出 2K 终稿，本身即终稿，不再洗第二道。
                       # 旧项目里由 Lib Image 出的 p3b/p2b 源图仍收（它们没有 Seedream 终稿，不清就卡死）。
                       and (j.get("job_id", "").split(":", 1)[0] == "p2"
                            or (j.get("job_id", "").split(":", 1)[0] in ("p3b", "p2b")
                                and j.get("model") != "doubao-seedream-5-5"))
                       and j.get("state") == "done" and j.get("node_id") and
                       (not only or j.get("sid") in only or j.get("rid") in only)]
        if not source_jobs:
            sys.exit("⛔ 没有可清理的 Image 稿；先完成 p2 的场景作业（p3b/p2b 由 Seedream 直接出终稿，不进 p3g）")
        existing_names = set()
        # 清理图贴在对应源图正下方（2026-11-27）：审核时源图和终稿同屏，不用横向找
        _scene_w = max([min(len(a["states"]), LAY.PER_ROW) for a in assets if a["type"] == "scene"] or [1])
        LAY.ensure_zones(P, {"scene": _scene_w * (2 * W + GAP_IN + GAP_STATE) + 6 * (W + GAP_IN)})
        for ci, sj in enumerate(source_jobs):
            src_phase = sj.get("job_id", "").split(":", 1)[0]
            source_view = sj.get("view") or "primary"
            suffix = f"@{source_view}"
            source_tag = hashlib.sha1(sj["node_id"].encode("utf-8")).hexdigest()[:8]
            jid = f"p3g:{src_phase}:{sj['sid']}{suffix}:{source_tag}"
            if jid in existing_names:
                continue
            existing_names.add(jid)
            src_out = sj.get("out") or f"03_设定图/{sj['sid']}_基准.png"
            stem = os.path.splitext(os.path.basename(src_out))[0]
            out_path = f"03_设定图/_清理终稿/{stem}_{source_tag}_清理.png"
            jobs.append({
                "job_id": jid, "kind": "p3g",
                "name": f"{sj['sid']}·清理·" + (space.VIEW_CN.get(source_view) or "基准"),
                "rid": f"{sj['sid']}@{source_view}", "sid": sj["sid"],
                "asset": sj.get("asset", "场景"), "type": "scene", "model": cleanup_model["model"],
                "params": dict(cleanup_model["params"]),
                "prompt": fill(scene_tpl("清噪点色块"),
                               {"scene_kind": ("3D 漫剧场景图" if cfg.get("style") == "3d"
                                               else "真人实拍场景图")}),
                "refs": [{"name": f"Image源图:{sj['sid']}@{source_view}", "node_id": sj["node_id"]}],
                "out": out_path,
                # 贴在本状态源图正下方，源图与清理终稿同屏（2026-11-27）
                "x": (sj.get("x") or 0) if sj.get("view") in (None, "primary")
                     else (sj.get("x") or 0),
                "y": ((sj.get("y") or 0) + H + 96) if (sj.get("y") is not None) else (ci * ROW_H),
                "group": sj.get("group", GROUP_OF["scene"]),
                "view": sj.get("view"), "source_job_id": sj.get("job_id"),
                "source_phase": src_phase, "source_node_id": sj["node_id"], "source_out": src_out,
                "source_view": source_view
            })

    elif a.phase == "p3e":      # 拼版（2026-11-25 停用，保留代码）
        print("p3e 拼版已停用：新流程只生成分境明确需要的单机位场景图。")
        return
        front = done_nodes(P, "p2", a.scope)
        # 画布方向与成片相反：成片 9:16 用横画布（三格竖幅），成片 16:9 用竖画布（三格横幅）
        sheet_ratio = sheet_canvas_ratio(cfg.get("aspect"))
        for x in assets:
            s = x["states"][0]
            if x["type"] != "scene" or not want(s["sid"]):
                continue
            d = scene_ok(x)
            if d is None:
                continue
            if ((d.get("views") or {}).get("sheet") or {}).get("skip"):
                continue    # 走廊这类狭长空间不做拼版，只出正面和轴测
            add("p3e", s, x, rf, scene_prompt(P, cfg, x, s["sid"], "sheet", d),
                [{"name": f"p2:{s['sid']}", "node_id": front.get(s["sid"])}, plan_ref(s["sid"])],
                f"05_多状态/_拼版/{s['sid']}_拼版.png", None, view="sheet",
                params=dict(rf["params"], ratio=sheet_ratio))

    elif a.phase == "p3f":      # 可选轴测诊断图：必须由 coverage 点名
        front = done_nodes(P, "p2", a.scope)
        if not coverage:
            sys.exit("⛔ p3f 是可选诊断图；缺少 scene_coverage.json，禁止默认批量生成")
        if not only:
            sys.exit("⛔ p3f 必须配合 --only <单个状态>，一次只跑一个诊断状态")
        f3b = os.path.join(P, "_jobs", ("trial_" if a.scope == "trial" else "") + "p3b.json")
        later = done_nodes(P, "p3b", a.scope) if os.path.isfile(f3b) else {}
        for x in assets:
            if x["type"] != "scene":
                continue
            d = scene_ok(x)
            if d is None:
                continue
            for n, s in enumerate(x["states"]):
                sid = s["sid"]
                if not want(sid):
                    continue
                c = cov_state(sid) or {}
                if unresolved_cov(sid):
                    sys.exit(f"⛔ {sid} coverage 有 unresolved，禁止生成轴测：{unresolved_cov(sid)}")
                why = c.get("axon_diagnostic")
                if not why:
                    continue
                ax = (d.get("views") or {}).get("axon") or {}
                if not ax.get("enabled"):
                    sys.exit(f"⛔ {sid} coverage 请求轴测诊断，但空间档案 views.axon 未经复核启用")
                if not isinstance(why, str) or len(why.strip()) < 12:
                    sys.exit(f"⛔ {sid} axon_diagnostic 要说明具体诊断问题（至少 12 字）")
                base = front.get(sid) if n == 0 else later.get(sid)
                tag = f"p2:{sid}" if n == 0 else f"p3b:{sid}"
                back = done_nodes(P, "p2b", a.scope, "back")
                refs = [{"name": tag, "node_id": base}]
                if back.get(s["sid"]):
                    refs.append({"name": f"p2b:{s['sid']}", "node_id": back[s["sid"]]})
                refs.append(plan_ref(s["sid"]))
                add("p3f", s, x, rf, scene_prompt(P, cfg, x, sid, "axon", d) + "\n\n本图仅用于诊断：" + why, refs,
                    f"05_多状态/_自检/{sid}_轴测.png", None, view="axon")

    elif a.phase == "p3d":      # 多角度散图（2026-11-25 停用，保留代码）
        print("p3d 多角度散图已停用：补充机位走 p2b（按分境明确需要，Seedream 5.5 直接 2K 出终稿），"
              "不再按 tier 给每个场景批量铺视角。")
        return
        front = done_nodes(P, "p2", a.scope)
        for x in assets:
            s = x["states"][0]
            if x["type"] != "scene" or not want(s["sid"]):
                continue
            d = scene_ok(x)
            if d is None:
                continue
            tier, _ = space.tier_of(P, x, d)
            for v in space.TIER_VIEWS[tier][1:]:
                add("p3d", s, x, rf, scene_prompt(P, cfg, x, s["sid"], v, d),
                    [{"name": f"p2:{s['sid']}", "node_id": front.get(s["sid"])}, plan_ref(s["sid"])],
                    f"05_多状态/_多角度/{s['sid']}_{space.VIEW_CN[v]}.png", None, view=v)

    elif a.phase == "p4s":      # 站位图（references/33_站位图出图.md）
        jobs.extend(p4s_jobs(P, cfg, assets, a))

    else:  # p3c
        drafts = done_nodes(P, "p3b", a.scope)
        for x in assets:
            if x["type"] != "char":
                continue
            if is_light(x):   # 45 号：轻资产不走 two-pass
                continue
            for s in x["states"][1:]:
                if not is_reused(s) and want(s["sid"]):
                    preserve = check_tension.preservation_block(P, s["sid"])
                    add("p3c", s, x, rf,
                        REFINE_NOTE + "\n\n" + prompt_of(P, s["sid"]) + "\n\n" + STATE_FIG
                        + ("\n\n" + preserve if preserve else ""),
                        [{"name": f"p3b:{s['sid']}", "node_id": drafts.get(s["sid"])}],
                        f"05_多状态/{s['sid']}.png", 1)

    if no_arch:
        print(f"⚠ 这些场景没有空间档案，本阶段不编译它们的作业：{', '.join(sorted(set(no_arch)))}"
              "（先走空间档案，space.py check 0 ✗）")
    for j in jobs:
        j.setdefault("rid", j["sid"] + (f"@{j['view']}" if j.get("view") else ""))
        source_node_id = j.get("source_node_id", "")
        j["idempotency_key"] = key(cfg["title"], j["job_id"], j["model"], j["prompt"], source_node_id)
        missing = [r["name"] for r in j["refs"] if not r.get("node_id")]
        j["state"] = "skipped" if missing else "pending"
        if missing:
            j["error"] = "参考图节点缺失：" + ",".join(missing) + "（不允许退化成无参考出图）"

    tag = ("trial_" if a.scope == "trial" else "") + a.phase
    out = os.path.join(P, "_jobs", tag + ".json")
    redo = {x.strip() for x in a.redo.split(",") if x.strip()}
    held = []
    if os.path.isfile(out):
        old = {j["job_id"]: j for j in jload(out)["jobs"]}
        for j in jobs:
            o = old.get(j["job_id"])
            if not o:
                continue
            spent = o.get("spent_before", 0)
            same = o.get("idempotency_key") == j["idempotency_key"]
            asked = j["sid"] in redo or j["rid"] in redo
            if o.get("state") == "done" and not asked:
                # 出过图的一律不重出：提示词改了也只记 stale，等用户决定（--redo）
                j.update({k: o[k] for k in ("state", "node_id", "task_id", "url", "attempts", "submitted_at",
                                            "idempotency_key", "issues", "visual_verdict", "visual_note") if k in o})
                j["spent_before"] = spent
                if not same:
                    j["stale"] = "提示词在出图后改过；图未重出，待用户决定是否 --redo"
                    held.append(j["rid"])
            elif same and o.get("state") != "done":
                keep = ("attempts",) if o.get("state") in ("pending", "skipped") else (
                    "state", "node_id", "task_id", "url", "error", "error_kind", "attempts", "submitted_at")
                j.update({k: o[k] for k in keep if k in o})
                j["spent_before"] = spent
            else:
                # 用户 --redo 或未出图作业的提示词改了：新作业，已花张数继续计入预算
                j["spent_before"] = spent + o.get("attempts", 0)
                if o.get("state") == "done" or o.get("redo_of"):
                    n = o.get("redo_n", 0) + (1 if o.get("state") == "done" else 0)
                    j["redo_of"] = o.get("node_id") if o.get("state") == "done" else o.get("redo_of")
                    j["redo_n"] = n
                    # 节点名在分组内必须唯一：同一状态的画报和资产图都可能重出，名字里要带阶段
                    j["name"] = f"{j['name']}·{a.phase}重出{n}"
                    # 画布上不压旧图：重出放在该资产块底部预留的那一行，和原图同屏对比（2026-11-27）
                    _k = sum(1 for q in jobs if q.get("sid") == j["sid"] and q.get("redo_of"))
                    j["x"], j["y"] = LAY.redo_pos(P, j["sid"], _k)
                    j["idempotency_key"] = key(j["idempotency_key"], "redo", str(n))
    todo = sorted({j["sid"] for j in jobs if j.get("state") == "pending"})
    if todo and a.phase not in ("p3g", "p4s"):
        gate(P, "sids:" + ",".join(todo))   # 只查本次真要花钱的状态
    # 2026-11-30：多状态的形态变了（16:9 单图 → 无头三视图），job_id 跟着变。
    # 旧作业的 done/skipped 记录不能丢：留着当留档与视频参考，不参与本轮提交。
    if os.path.isfile(out):
        new_ids = {j["job_id"] for j in jobs}
        for jid, o in old.items():
            if jid in new_ids or o.get("type") != "char":
                continue
            # 资产合图不是生成的作业，是本地拼完上传的资源节点；不参与提交，也不该被标成旧形态留档。
            if "资产合图" in str(o.get("out") or ""):
                o = dict(o)
                o.setdefault("group", o.get("group") or "资产合图")
                jobs.append(o)
                continue
            if o.get("state") in ("done", "failed", "skipped"):
                o = dict(o)
                o["legacy"] = "上一版多状态形态的作业，仅留档；不参与本轮提交"
                o.setdefault("rid", o.get("sid", ""))
                o.setdefault("group", "旧形态留档")
                o.setdefault("x", 0)
                o.setdefault("y", 0)
                jobs.append(o)
    unknown = redo - {j.get("sid") for j in jobs} - {j.get("rid") for j in jobs}
    if unknown:
        sys.exit(f"⛔ --redo 里的 {sorted(unknown)} 不在本阶段作业里")
    groups = []
    for j in jobs:
        if j.get("legacy"):
            continue
        if j["group"] not in groups:
            groups.append(j["group"])
    jsave(out, {"schema": "manju-mcp-jobs/v1", "kind": tag, "groups": groups, "jobs": jobs})

    n = {}
    for j in jobs:
        if j.get("state") != "pending":
            continue
        m = j.get("model") or "?"
        n[m] = n.get(m, 0) + 1
    print(f"{out}\n  共 {len(jobs)} 条；待出图 " + ("，".join(f"{m}×{c}" for m, c in n.items() if c) or "0") +
          f"；skipped {sum(j['state'] == 'skipped' for j in jobs)}；画布分组 {len(groups)} 个")
    if held:
        print(f"  ⚠ {len(held)} 条已出过图、提示词后来改过，按规定不重出（记入报告，由用户决定）：{', '.join(held)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
