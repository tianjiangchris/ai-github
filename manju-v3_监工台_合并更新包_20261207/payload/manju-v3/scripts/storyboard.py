#!/usr/bin/env python3
"""流程④ 唯一作者：派工单、封存、下游零改动核验。

manju 在流程④只做两件事：把项目事实交给所选分镜 skill；把 skill 的产出原样保留。
本脚本把这两件事变成可复核的文件，不写、不改任何分镜正文。

  brief       按 references/10_分镜派工模板.md 渲染本集派工单（只填项目事实）
              → $P/_jobs/storyboard/EP01.brief.txt，同时记下 skill 文件指纹
  seal        skill 写完 EP01.md 后封存：记 sha256、镜数、时长、派工单 sha、skill 指纹
              → $P/_jobs/storyboard/EP01.seal.json
  verify      核对 EP01.md 自封存后一字未动；④b、⑤ 开工前必须跑，不过就停该集
  rebaseline  用户手工改稿后重定基准（用户优先，2026-12-03 用户定）：先 seal --user-edit
              重封存，再按现有分组文件重跑 ④a 分组；未分组过的集只重封存，等 ④a 自然跑
  brief-diff  比两份派工单：除「产出：」一行外必须逐字相同（对照测试用）
  pick        （仅仿真人横屏＝real＋16:9，走 liyuanxiu-storyboard）全剧一次：渲染选型派工单，
              子任务用全剧本写 _jobs/storyboard/选型卡.md
  pick-adopt  读选型卡，自动采用推荐的主导＋借用 → pick.json；打印进度报告用的一行。
              李元袖路线的分集 brief 要求 pick.json 存在且选型卡没被改过

用法：
  python -I storyboard.py brief  --project "$P" --ep 1 [--out <覆盖产出路径，仅对照测试用>]
  python -I storyboard.py seal   --project "$P" --ep 1
  python -I storyboard.py verify --project "$P" --ep 1|1-3|all
  python -I storyboard.py brief-diff --a 甲.brief.txt --b 乙.brief.txt
退出码：0 通过；1 不通过；2 输入缺失
"""
import argparse, glob, hashlib, io, json, os, re, subprocess, sys, time

sys.stdout.reconfigure(encoding="utf-8")
S = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS = os.path.dirname(S)
TEMPLATE = os.path.join(S, "references", "10_分镜派工模板.md")

# 模式 → 分镜 skill（2026-11-28 用户定：按 style 选，不再按 genre）
# real 用 1024（真人写法），3d 用 1026（漫剧写法）；次世代 2026-11-30 已删除。
# 1024 没有 SKILL.md，是一组规则文档，按「规则包」接：path 指目录，指纹取目录内全部 .md。
BK = os.path.join(SKILLS, "baokuan-hpfj")
# 1024 改造版随 skill 走（references/分镜规则_1024改），原包不改
ROUTES_LIST = {
    "real":    [("storyboard-1024", os.path.join(S, "references", "分镜规则_1024改"))],
    "3d":      [("storyboard-1026", os.path.join(S, "references", "分镜规则_1026改"))],
}
MEDIA = {"real": "真人写实", "3d": "3D 漫剧"}
# 仿真人横屏（real＋16:9）走李元袖分镜（2026-12-03 用户定）：用 skill 推荐的导演手法，
# 全剧只出一次选型卡（pick），自动采用推荐，不停等拍板、不出样片。产出按 G 组自动装箱。
LYX_NAME = "liyuanxiu-storyboard"
# MANJU_LYX_DIR 只给门禁自测用：机器没装李元袖 skill 时也能量一遍这条链路的逻辑，
# 自测会在临时目录放一个最小 SKILL.md 指过来；生产不给这个环境变量，仍按同级目录找。
LYX = os.environ.get("MANJU_LYX_DIR") or os.path.join(SKILLS, LYX_NAME)
TEMPLATE_LYX = os.path.join(S, "references", "10b_分镜派工模板_李元袖.md")
TEMPLATE_PICK = os.path.join(S, "references", "10c_选型派工模板_李元袖.md")


def project_ratio(cfg):
    return (cfg.get("video") or {}).get("ratio") or cfg.get("aspect") or ""


def route_of(cfg):
    """real＋16:9 → liyuanxiu；其余按 style（real 9:16 → 1024，3d → 1026）。"""
    if cfg.get("style") == "real" and project_ratio(cfg) == "16:9":
        return "liyuanxiu"
    return cfg.get("style")
# 项目档位模式 → 分集档位（2026-11-30 用户定）
TIER_MODES = {"premium": "精品", "standard": "常规", "downmarket": "下沉世情"}


def tier_of(mode, ep):
    """精品＝全剧卡前；常规＝1–10 卡前、11 起卡后；下沉世情＝全剧卡后。"""
    if mode == "downmarket":
        return "卡后"
    if mode == "standard" and ep >= 11:
        return "卡后"
    return "卡前"


def tier_line(cfg, ep):
    mode = str(cfg.get("tier_mode") or "premium").strip()
    tier = tier_of(mode, ep)
    if mode == "premium":
        return f"本集按「{tier}」写（项目模式：精品，全剧卡前）"
    if mode == "downmarket":
        return f"本集按「{tier}」写（项目模式：下沉世情，全剧卡后）"
    return f"本集按「{tier}」写（项目模式：常规，1–10 集卡前、第 11 集起卡后）"
CN = "零一二三四五六七八九"
SHOT = re.compile(r"^#{3,4}\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒", re.M)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def jload(p):
    return json.load(io.open(p, encoding="utf-8"))


def jsave(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    io.open(p, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=1))


def sb_dir(P):
    return os.path.join(P, "_jobs", "storyboard")


def ep_md(P, ep):
    return os.path.join(P, "06_分镜", f"EP{ep:02d}.md")


def cn_num(n):
    if n < 10:
        return CN[n]
    if n < 20:
        return "十" + (CN[n % 10] if n % 10 else "")
    if n < 100:
        return CN[n // 10] + "十" + (CN[n % 10] if n % 10 else "")
    if n < 1000:
        h, r = divmod(n, 100)
        s = CN[h] + "百"
        if r == 0:
            return s
        return s + ("零" + CN[r] if r < 10 else cn_num(r))
    return str(n)


def ep_heading(lines, n):
    """剧本里第 n 集的标题行原文（第1集 / 第一集 / 第 1 集）。"""
    pats = [rf"^\s*第\s*0*{n}\s*集", rf"^\s*第{cn_num(n)}集",
            # 2026-12-01 补：本剧剧本第 1 集写成「一集 1-1 …」（无「第」字）
            rf"^\s*第?\s*0*{n}\s*集(?=[\s　]|$)", rf"^\s*第?{cn_num(n)}集(?=[\s　]|$)"]
    for ln in lines:
        if any(re.match(p, ln) for p in pats):
            return ln.strip()
    return None


def pick_skill(style):
    """按 style 选分镜 skill。有 SKILL.md 的走 skill，没有的走规则包（1024）。
    style 传 "liyuanxiu"（route_of 的结果）时走李元袖。"""
    if style == "liyuanxiu":
        md = os.path.join(LYX, "SKILL.md")
        return {"name": LYX_NAME, "path": md, "fallback": False} if os.path.isfile(md) else None
    for i, (name, path) in enumerate(ROUTES_LIST.get(style) or []):
        md = os.path.join(path, "SKILL.md")
        if os.path.isfile(md):
            return {"name": name, "path": md, "fallback": i > 0}
        if os.path.isdir(path) and glob.glob(os.path.join(path, "*.md")):
            return {"name": name, "path": path, "fallback": i > 0, "pack": True}
    return None



def skill_print(skill_path):
    """skill 指纹。两种形态：
    skill（有 SKILL.md）：SKILL.md + references/*.md，版本取 metadata.version；
    规则包（目录无 SKILL.md，如 1024）：目录内全部 .md。"""
    if os.path.isdir(skill_path):
        root = skill_path
        files = sorted(glob.glob(os.path.join(root, "*.md")))
        version = "规则包"
    else:
        root = os.path.dirname(skill_path)
        if os.path.basename(root) == LYX_NAME:
            # 李元袖的规则分在 references/base、styles、projects 子目录里，全部算进指纹
            files = [skill_path] + sorted(glob.glob(os.path.join(root, "references", "**", "*.md"),
                                                    recursive=True))
        else:
            files = [skill_path] + sorted(glob.glob(os.path.join(root, "references", "*.md")))
        text = io.open(skill_path, encoding="utf-8").read()
        version = "?"
        for ln in text.split("\n")[:12]:
            t = ln.strip()
            if t.startswith("version:"):
                version = t.split(":", 1)[1].strip().strip('"').strip("'") or "?"
                break
    return {"version": version,
            "files": {os.path.relpath(f, root).replace("\\", "/"): sha(f) for f in files}}



def render(P, ep, out_override=None):
    cfg = jload(os.path.join(P, "_config.json"))
    errs = []
    sp = os.path.join(P, "00_剧本.txt")
    if not os.path.isfile(sp):
        errs.append("缺 00_剧本.txt")
        return None, None, errs
    real_sha = sha(sp)
    if cfg.get("script_sha256") and cfg["script_sha256"] != real_sha:
        errs.append(f"剧本 sha256 与 _config.json 锁定值不一致（实际 {real_sha[:12]}…）")
    genre = cfg.get("genre")
    style = cfg.get("style")
    route = route_of(cfg)
    lyx = route == "liyuanxiu"
    if style not in MEDIA:
        errs.append(f"_config.json.style={style!r}：须为 real／3d")
    # 李元袖路线不分男女频、不分卡前卡后：这两行不进派工单，也不检查
    if not lyx and genre not in ("男频", "女频"):
        errs.append(f"_config.json.genre={genre!r}：须为「男频」或「女频」（1024／1026 内部按它选频道文件）")
    tier_mode = str(cfg.get("tier_mode") or "premium").strip()
    if not lyx and tier_mode not in TIER_MODES:
        errs.append(f"_config.json.tier_mode={tier_mode!r}：须为 premium／standard／downmarket")
    skill = pick_skill(route)
    if not skill:
        errs.append(f"_config.json.style={style!r} 用不了：" + (
            f"仿真人横屏要用户级 skill {LYX_NAME}（{LYX}）" if lyx else
            "real 要 references/分镜规则_1024改，3d 要 references/分镜规则_1026改"))
    card = None
    if lyx:
        card, why = pick_state(P)
        if not card:
            errs.append(why)
    lines = io.open(sp, encoding="utf-8").read().split("\n")
    head = ep_heading(lines, ep)
    if not head:
        errs.append(f"剧本里找不到第{ep}集的标题行")
    nxt = ep_heading(lines, ep + 1) or "剧本末尾"
    if errs:
        return None, None, errs
    snd = (cfg.get("video") or {}).get("sound") or (cfg.get("video") or {}).get("enableSound")
    prev = ep_md(P, ep - 1) if ep > 1 else None
    vals = {
        "skill_name": skill["name"],
        "skill_path": skill["path"].replace("\\", "/"),
        "title": cfg.get("title", os.path.basename(P)),
        "ep": str(ep),
        "script_path": sp.replace("\\", "/"),
        "script_sha": real_sha,
        "ep_heading": head,
        "next_heading": nxt,
        "prev_file": prev.replace("\\", "/") if prev and os.path.isfile(prev) else "无",
        "media": MEDIA[style],
        "ratio": (cfg.get("video") or {}).get("ratio") or cfg.get("aspect") or "未指定",
        "sound": "有声" if str(snd).lower() in ("on", "true", "1") else "无声",
        "genre": genre,
        "tier_line": "" if lyx else tier_line(cfg, ep),
        "asset_table": os.path.join(P, "01_总表", "资产总表.md").replace("\\", "/"),
        "out_path": (out_override or ep_md(P, ep)).replace("\\", "/"),
    }
    if lyx:
        if not isinstance(card, dict) or not card.get("card_path") or not card.get("line"):
            return None, None, [f"pick.json 缺 card_path/line（{pick_paths(P)[3]}）：重跑 pick-adopt，不要手写这一份"]
        vals["pick_card"] = card["card_path"]
        vals["pick_line"] = card["line"]
    tpath = TEMPLATE_LYX if lyx else TEMPLATE
    tpl = io.open(tpath, encoding="utf-8").read()
    left = set(re.findall(r"\{\{(\w+)\}\}", tpl)) - set(vals)
    if left:
        return None, None, [f"模板占位符没有对应事实：{sorted(left)}"]
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: vals[m.group(1)], tpl)
    meta = {"skill": skill["name"], "skill_path": vals["skill_path"], "fallback": skill["fallback"],
            "skill_print": skill_print(skill["path"]), "template_sha": sha(tpath),
            "script_sha": real_sha, "out_path": vals["out_path"], "route": route}
    if lyx:
        meta["pick_sha"] = card["sha256"]
    return text, meta, []


# ---------------- 选型卡（李元袖路线，全剧一次） ----------------
PICK_CARD = "选型卡.md"
LEAD = re.compile(r"\*\*\s*主导\s*[：:]\s*(.+?)\s*\*\*")
BORROW = re.compile(r"\*\*\s*借用\s*[：:]\s*(.+?)\s*\*\*")
NOREC = re.compile(r"\*\*\s*不推荐\s*[：:]\s*(.+?)\s*\*\*")


def pick_paths(P):
    d = sb_dir(P)
    return (os.path.join(d, PICK_CARD), os.path.join(d, "pick.brief.txt"),
            os.path.join(d, "pick.brief.json"), os.path.join(d, "pick.json"))


def pick_state(P):
    """派本集工单前必须有已采用的选型卡，且采用后卡没被改过。返回 (card, 错误)。"""
    card_p, _, _, pj = pick_paths(P)
    if not os.path.isfile(pj):
        return None, ("仿真人横屏走李元袖：全剧还没有选型卡。先 storyboard.py pick 出派工单 → 子任务用全剧本写选型卡 → "
                      "storyboard.py pick-adopt 自动采用推荐，再派分集")
    d = jload(pj)
    if not os.path.isfile(card_p) or sha(card_p) != d.get("sha256"):
        return None, f"选型卡在采用后被改过或不见了（{card_p}）：重跑 pick-adopt"
    return d, ""


def strip_md(s):
    return re.sub(r"\*\*|`", "", s).strip().rstrip("。.").strip()


def cmd_pick(a):
    """全剧一次：渲染选型派工单（全剧本），交给子任务用李元袖写选型卡。"""
    P = os.path.abspath(a.project)
    cfg = jload(os.path.join(P, "_config.json"))
    if route_of(cfg) != "liyuanxiu":
        print(f"✗ 本项目不走李元袖（style={cfg.get('style')!r}，画幅={project_ratio(cfg)!r}）：选型卡只用于仿真人横屏")
        return 2
    skill = pick_skill("liyuanxiu")
    sp = os.path.join(P, "00_剧本.txt")
    if not skill or not os.path.isfile(sp):
        print("✗ " + ("缺 00_剧本.txt" if skill else f"找不到用户级 skill {LYX}")); return 2
    card_p, bp, bj, pj = pick_paths(P)
    if os.path.isfile(pj) and not a.force:
        print(f"✗ 全剧已有采用中的选型卡（{card_p}）。选型卡全剧只做一次；确要重选加 --force，"
              "已写好的分集须全部重新派工"); return 1
    snd = (cfg.get("video") or {}).get("sound") or (cfg.get("video") or {}).get("enableSound")
    vals = {"skill_name": skill["name"], "skill_path": skill["path"].replace("\\", "/"),
            "title": cfg.get("title", os.path.basename(P)), "script_path": sp.replace("\\", "/"),
            "script_sha": sha(sp), "media": MEDIA["real"], "ratio": project_ratio(cfg),
            "sound": "有声" if str(snd).lower() in ("on", "true", "1") else "无声",
            "asset_table": os.path.join(P, "01_总表", "资产总表.md").replace("\\", "/"),
            "out_path": card_p.replace("\\", "/")}
    tpl = io.open(TEMPLATE_PICK, encoding="utf-8").read()
    left = set(re.findall(r"\{\{(\w+)\}\}", tpl)) - set(vals)
    if left:
        print(f"✗ 选型模板占位符没有对应事实：{sorted(left)}"); return 2
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: vals[m.group(1)], tpl)
    os.makedirs(os.path.dirname(bp), exist_ok=True)
    io.open(bp, "w", encoding="utf-8", newline="\n").write(text)
    jsave(bj, {"skill": skill["name"], "skill_path": vals["skill_path"],
               "skill_print": skill_print(skill["path"]), "template_sha": sha(TEMPLATE_PICK),
               "script_sha": vals["script_sha"], "brief_path": bp.replace("\\", "/"), "brief_sha": sha(bp),
               "out_path": vals["out_path"], "rendered_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    if a.force and os.path.isfile(pj):
        os.replace(pj, pj + time.strftime(".superseded_%Y%m%d_%H%M%S"))
    print(f"选型派工单 → {bp}\n写完后跑 storyboard.py pick-adopt --project \"{P}\"\n")
    print(text)
    return 0


def cmd_pick_adopt(a):
    """读选型卡，自动采用推荐（主导＋借用），归档 pick.json，打印进度报告用的一行。"""
    P = os.path.abspath(a.project)
    card_p, bp, bj, pj = pick_paths(P)
    if not os.path.isfile(bj):
        print("✗ 没有选型派工记录：先 storyboard.py pick"); return 2
    if not os.path.isfile(card_p):
        print(f"✗ 没有选型卡 {card_p}"); return 2
    meta = jload(bj)
    errs = []
    if sha(meta["brief_path"]) != meta["brief_sha"]:
        errs.append("选型派工单在派出后被改过")
    if os.path.getmtime(meta["brief_path"]) > os.path.getmtime(card_p) + 3:
        errs.append("选型派工单比选型卡新（疑似先写卡、后补派工单）")
    if skill_print(meta["skill_path"]) != meta["skill_print"]:
        errs.append("skill 文件在派工后变了，选型卡须按新版本重出")
    text = io.open(card_p, encoding="utf-8").read()
    lead = [strip_md(x) for x in LEAD.findall(text)]
    if not lead:
        errs.append("选型卡里找不到「**主导：某导演。**」：按 skill router.md 的选型卡模板写")
    if errs:
        for e in errs:
            print("✗ " + e)
        return 1
    borrow = [strip_md(x) for x in BORROW.findall(text)]
    norec = [strip_md(x) for x in NOREC.findall(text)]
    line = f"导演手法：主导 {lead[0]}" + (f"；借用 {'；'.join(borrow)}" if borrow else "；无借用") + \
           "（选型卡推荐，自动采用）"
    d = {"card_path": card_p.replace("\\", "/"), "sha256": sha(card_p), "lead": lead[0],
         "borrow": borrow, "not_recommended": norec, "line": line,
         "skill": meta["skill"], "skill_version": meta["skill_print"]["version"],
         "brief_sha": meta["brief_sha"], "adopted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
         "adopted_by": "auto（2026-12-03 用户定：采用推荐，不等拍板，不出样片）"}
    jsave(pj, d)
    print(f"已采用选型卡 → {pj}\n{line}")
    return 0


def ep_list(P, spec):
    if spec == "all":
        return sorted(int(m.group(1)) for f in glob.glob(os.path.join(sb_dir(P), "EP*.seal.json"))
                      for m in [re.search(r"EP(\d+)\.seal", f)] if m)
    out = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def cmd_brief(a):
    P = os.path.abspath(a.project)
    text, meta, errs = render(P, a.ep, a.out)
    if errs:
        for e in errs:
            print("✗ " + e)
        return 2
    d = sb_dir(P)
    tag = f"EP{a.ep:02d}" + (".alt" if a.out else "")
    bp = os.path.join(d, f"{tag}.brief.txt")
    os.makedirs(d, exist_ok=True)
    io.open(bp, "w", encoding="utf-8", newline="\n").write(text)
    meta.update({"brief_path": bp.replace("\\", "/"), "brief_sha": sha(bp),
                 "rendered_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    jsave(os.path.join(d, f"{tag}.brief.json"), meta)
    if meta["fallback"]:
        print(f"⚠ 用户级分镜 skill 不在，降级到 vendor/{meta['skill']}（须在报告里写明）")
    # 2026-11-28 用户令：派工单一律不带项目约束，也不带任何可能导致与单独调用不一致的内容。
    # 旧的 storyboard_constraints 字段保留在 _config.json 里不删（旧项目还在），但不再进派工单。
    if jload(os.path.join(P, "_config.json")).get("storyboard_constraints"):
        print("⚠ _config.json 有 storyboard_constraints，已忽略、未写进派工单："
              "派工单只允许项目事实，任何额外要求都会让子任务偏离 skill 自己的判断")
    if a.ep > 1 and "上一集分镜：无" in text.replace(" ", ""):
        # 上一集还没写出就出单：本集拿不到上一集终态，只能靠子任务事后互相回修（EP39/40、65/66 的根）。
        # 只有「链头」允许这样（默认 4 链并行，每条链的第一集）；其余集要等上一集写完再出单。
        print(f"⚠ EP{a.ep - 1:02d} 还没写出，本集派工单里上一集＝无。"
              f"若本集不是 4 条链之一的链头，等 EP{a.ep - 1:02d} 写完再出单")
    print(f"派工单 → {bp}\nskill {meta['skill']} v{meta['skill_print']['version']}；"
          f"brief sha256 {meta['brief_sha'][:12]}…\n")
    print(text)
    return 0


def _lyx():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import liyuanxiu as LY
    return LY


def count(md):
    t = io.open(md, encoding="utf-8").read()
    LY = _lyx()
    if LY.is_liyuanxiu(t):
        doc = LY.parse(t)
        return (sum(len(g["shots"]) for g in doc["groups"]),
                round(sum(g["seconds"] for g in doc["groups"]), 1))
    ms = SHOT.findall(t)
    return len(ms), round(sum(float(x[1]) for x in ms), 1)


def quoted_lines(md_text):
    """导演稿里按顺序拼起来的台词（规范化）。G 格式取「台词："…"」，旧格式取声音／台词行引号。"""
    import dialogue_audit as DA
    LY = _lyx()
    if LY.is_liyuanxiu(md_text):
        return "".join(DA.norm(DA.NOPAREN.sub("", d["text"])) for d in LY.all_dialogue(LY.parse(md_text)))
    body = DA.body_only(md_text)
    blocks = DA.shot_blocks(body, list(DA.SHOT.finditer(body)))
    return "".join(DA.norm(DA.NOPAREN.sub("", q)) for b in blocks for q in DA.quotes(b["voice"] or ""))


def cmd_seal(a):
    """封存。--ep 接受 5 / 1-4 / 5-79 / all（all＝所有有派工记录的集）。

    封存时机（v2.4，2026-11-26）：不按"文件多久没动"猜子任务写没写完。
    并行写稿时子任务之间会互相对齐交接（"按EP39终态回修"），首次报完成后还会改，
    mtime 等多久都可能封早。规则改成：首批单独封（体检要读），其余全部写稿子任务
    都已返回后一次性封；封完 verify 全量，之后谁再动就在 verify 上红。"""
    P = os.path.abspath(a.project)
    d = sb_dir(P)
    if a.ep == "all":
        eps = sorted(int(m.group(1)) for f in glob.glob(os.path.join(d, "EP*.brief.json"))
                     for m in [re.search(r"EP(\d+)\.brief\.json$", f)] if m)
    else:
        eps = ep_list(P, a.ep)
    if not eps:
        print("✗ 没有要封存的集"); return 2
    if len(eps) == 1:
        return seal_one(P, eps[0], user_edit=bool(getattr(a, "user_edit", False)))
    # 批量封存前的拦截：有稿子 60 秒内还在被写，说明还有子任务没返回。直接拒，不等。
    hot = [ep for ep in eps if os.path.isfile(ep_md(P, ep))
           and time.time() - os.path.getmtime(ep_md(P, ep)) < 60]
    if hot and not a.force:
        print("✗ 这些集 60 秒内还有写入，疑似还有分镜子任务没结束，整批不封："
              + "、".join(f"EP{x:02d}" for x in hot))
        print("  确认所有写稿子任务都已返回再封；确属误判加 --force")
        return 2
    rcs = {}
    for ep in eps:
        print(f"── EP{ep:02d}")
        rcs[ep] = seal_one(P, ep, user_edit=bool(getattr(a, "user_edit", False)))
    bad = [ep for ep, rc in rcs.items() if rc]
    print(f"\n封存 {len(eps) - len(bad)}/{len(eps)} 集" + ("；未封：" + "、".join(f"EP{x:02d}" for x in bad) if bad else ""))
    return 1 if bad else 0


def cmd_rebaseline(a):
    """用户手工改稿 → 把改稿变成新的基准（用户优先，2026-12-03 用户定）。

    跑两步：① seal --user-edit 重封存（内容门禁降级记录，不拦用户改动）；
    ② 这一集已经分过组（groups.json 存在）就重跑 ④a 分组，让节点文本能按新稿重建；
    没分过组的集只重封存——④a 之后自然按新稿跑，不提前越过阶段。
    退出码：0 成功；2 输入缺失 / 重分组失败。"""
    P = os.path.abspath(a.project)
    d = sb_dir(P)
    if a.ep == "all":
        eps = sorted(int(m.group(1)) for f in glob.glob(os.path.join(d, "EP*.seal.json"))
                     for m in [re.search(r"EP(\d+)\.seal\.json$", f)])
    else:
        eps = ep_list(P, a.ep)
    if not eps:
        print("✗ 没有要重定基准的集"); return 2
    rcs = {}
    for ep in eps:
        print(f"── EP{ep:02d}")
        gj = os.path.join(d, f"EP{ep:02d}.groups.json")
        had_groups = os.path.isfile(gj)
        rc = seal_one(P, ep, user_edit=True)
        if rc:
            rcs[ep] = rc
            continue
        if not had_groups:
            print(f"  · EP{ep:02d} 还没分过组：只重封存，等 ④a 按新稿分组")
            rcs[ep] = 0
            continue
        gs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "group_storyboard.py")
        r = subprocess.run([sys.executable, "-I", "-X", "utf8", gs, "--project", P, "--ep", str(ep)],
                           capture_output=True, text=True, encoding="utf-8")
        out = (r.stdout or "").strip()
        if out:
            print(out)
        if r.returncode not in (0, 1):
            err = (r.stderr or "").strip()
            print(f"✗ EP{ep:02d} 重分组失败（exit {r.returncode}）" + (f"：{err[:300]}" if err else ""))
            print("  改稿已保存并重封存；节点文本暂时还是旧分组——修掉上面的结构问题后再跑一次 rebaseline")
            rcs[ep] = 2
            continue
        if r.returncode == 1:
            print(f"⚠ EP{ep:02d} 分组带 flag（见上）：节点可按新稿建，但这些 flag 要人看过")
        rcs[ep] = 0
    bad = [ep for ep, rc in rcs.items() if rc]
    print(f"\n重定基准 {len(eps) - len(bad)}/{len(eps)} 集" + ("；未完成：" + "、".join(f"EP{x:02d}" for x in bad) if bad else ""))
    return 2 if bad else 0


def seal_one(P, ep, user_edit=False):
    """封存。user_edit=True 是用户手工改稿通道（用户优先，2026-12-03 用户定）：
    内容门禁（派工单 / 选型卡 / 台词审核 / 台词自检 / 唯一作者时间序）全部降级成记录，不拦；
    seal 里写 user_edit{at, previous_sha256, waived}，下游按新 sha 认这一版。
    未封存过的集不用这条通道：直接 seal 就是用户的版本。"""
    class _A:
        pass
    a = _A(); a.ep = ep
    d = sb_dir(P)
    bj = os.path.join(d, f"EP{a.ep:02d}.brief.json")
    md = ep_md(P, a.ep)
    if not os.path.isfile(bj):
        print(f"✗ 没有派工记录 {bj}：先跑 brief，再调用 skill"); return 2
    if not os.path.isfile(md):
        print(f"✗ 没有 {md}"); return 2
    meta = jload(bj)
    errs = []
    try:
        if sha(meta["brief_path"]) != meta["brief_sha"]:
            errs.append("派工单在派出后被改过")
        now = skill_print(os.path.join(os.path.dirname(meta["skill_path"]), "SKILL.md"))
        if now != meta["skill_print"]:
            errs.append("skill 文件在派工后变了（版本或 references 有改动），本集须按新版本重新派工")
        if meta.get("route") == "liyuanxiu":
            card, why = pick_state(P)
            if not card:
                errs.append(why)
            elif card["sha256"] != meta.get("pick_sha"):
                errs.append("本集派工后选型卡换过：须按现行选型卡重新派工")
            LY = _lyx()
            t = io.open(md, encoding="utf-8").read()
            if not LY.is_liyuanxiu(t):
                errs.append("仿真人横屏走李元袖，但稿子不是 G 组格式（没有「### G1｜」或【生成需求】）")
            else:
                for lv, msg in LY.check(LY.parse(t)):
                    if lv == "err":
                        errs.append("G 组结构：" + msg)
    except Exception as e:
        errs.append(f"门禁自检跑不起来：{e}")
    # ④c 台词审核是硬门禁：没跑过、或还有未解决的漏词，不许封存
    dj = os.path.join(d, f"EP{a.ep:02d}.dialogue.json")
    if not os.path.isfile(dj):
        errs.append("没跑台词审核：先 dialogue_audit.py check → apply/verify，再封存")
    else:
        try:
            rep = jload(dj)
            left = [x for x in rep.get("issues") or []
                    if x.get("kind") in ("missing", "replace") and not x.get("resolved")]
            if left:
                errs.append(f"台词审核还有 {len(left)} 条未解决（漏词或错句），先 apply 或人工处理")
        except Exception:
            errs.append("台词审核报告无法解析")
    # 不互信：台词是否漏，自己从 md 重算一遍，不看 dialogue.json 的结论
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import dialogue_audit as DA
        allq = quoted_lines(io.open(md, encoding="utf-8").read())
        miss = [x["text"] for x in DA.speakers(P, a.ep) if DA.norm(x["text"]) not in allq]
        if miss:
            errs.append(f"剧本还有 {len(miss)} 句没进导演稿正文（封存自检直接重算，不读 dialogue.json）：{miss[0][:24]}")
    except SystemExit:
        raise
    except Exception as e:
        errs.append(f"台词自检跑不起来：{e}")
    # 唯一作者的硬证据：派工单必须先于导演稿存在。先写稿再补 brief 的，内容可能一致，但流程不成立。
    try:
        if os.path.getmtime(meta["brief_path"]) > os.path.getmtime(md) + 3:
            errs.append("派工单比导演稿新（疑似先写稿、后补派工单）：唯一作者不成立，重跑 brief 并重新派子任务")
    except OSError:
        pass
    if errs and not user_edit:
        for e in errs:
            print("✗ " + e)
        return 1
    try:
        n, sec = count(md)
    except Exception as e:
        print(f"⚠ 稿子解析失败（{e}）：按用户优先仍重封存，但 ④a/⑤ 很可能跟着失败，先把结构改回来")
        n, sec = 0, 0.0
    seal = {"ep": a.ep, "file": md.replace("\\", "/"), "sha256": sha(md), "shots": n, "seconds": sec,
            "brief_sha": meta["brief_sha"], "skill": meta["skill"],
            "skill_version": meta["skill_print"]["version"], "fallback": meta["fallback"],
            "sealed_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    if meta.get("route") == "liyuanxiu":
        seal["route"] = "liyuanxiu"
        seal["pick_sha"] = meta.get("pick_sha")
        try:
            seal["groups"] = len(_lyx().load(md)["groups"])
        except Exception:
            seal["groups"] = None
    if user_edit:
        old = None
        sp = os.path.join(d, f"EP{a.ep:02d}.seal.json")
        if os.path.isfile(sp):
            try:
                old = jload(sp)
            except Exception:
                old = None
        seal["user_edit"] = {"at": seal["sealed_at"], "source": "user",
                             "previous_sha256": (old or {}).get("sha256"), "waived": list(errs)}
        if old is not None:
            seal["user_edit"]["previous_shots"] = old.get("shots")
            seal["user_edit"]["previous_seconds"] = old.get("seconds")
    # ④c 台词审核的痕迹：有就记 sha 和修改条数，方便追责“这一句是谁补的”
    aj = os.path.join(d, f"EP{a.ep:02d}.dialogue_audit.json")
    if os.path.isfile(aj):
        try:
            seal["dialogue_audit"] = {"sha256": sha(aj),
                                      "edits": len(jload(aj).get("edits") or [])}
        except Exception:
            pass
    jsave(os.path.join(d, f"EP{a.ep:02d}.seal.json"), seal)
    if user_edit:
        print(f"已按用户优先重封存 EP{a.ep:02d}.md：{n} 镜 / {sec}s，sha256 {seal['sha256'][:12]}…"
              f"（上一版 {(seal['user_edit']['previous_sha256'] or '无')[:12]}…）")
    else:
        print(f"已封存 EP{a.ep:02d}.md：{n} 镜 / {sec}s，sha256 {seal['sha256'][:12]}…")
    return 0


def cmd_verify(a):
    P = os.path.abspath(a.project)
    eps = ep_list(P, a.ep)
    if not eps:
        print("✗ 没有任何封存记录"); return 2
    bad = 0
    for ep in eps:
        sp = os.path.join(sb_dir(P), f"EP{ep:02d}.seal.json")
        md = ep_md(P, ep)
        if not os.path.isfile(sp):
            print(f"✗ EP{ep:02d} 未封存：skill 产出后须先 seal"); bad += 1; continue
        try:
            seal = jload(sp)
            bp = os.path.join(sb_dir(P), f"EP{ep:02d}.brief.txt")
            if seal.get("brief_sha") and os.path.isfile(bp) and sha(bp) != seal["brief_sha"]:
                print(f"✗ EP{ep:02d} 派工单封存后被改过（seal 里的 sha 对不上）：须重跑 brief 并重新派子任务")
                bad += 1
        except Exception:
            pass
        seal = jload(sp)
        if not os.path.isfile(md):
            print(f"✗ EP{ep:02d}.md 不见了"); bad += 1; continue
        if sha(md) != seal["sha256"]:
            print(f"✗ EP{ep:02d}.md 封存后被改动（{seal['sealed_at']} 封存）。"
                  f"不得带改动进入下游；若改动来自用户手工改稿（用户优先），"
                  f"跑 storyboard.py rebaseline --project <P> --ep {ep} 重封存并重分组；"
                  f"改动若来自用户点名的 skill 修订，须重新 brief→skill→seal")
            bad += 1; continue
        print(f"✓ EP{ep:02d}.md 与封存一致（{seal['shots']} 镜 / {seal['seconds']}s，{seal['skill']} v{seal['skill_version']}）")
    return 1 if bad else 0


def cmd_brief_diff(a):
    def body(p):
        return [ln for ln in io.open(p, encoding="utf-8").read().split("\n") if not ln.startswith("- 产出：")]
    A, B = body(a.a), body(a.b)
    if A == B:
        print("✓ 两份派工单除产出路径外逐字相同"); return 0
    for i, (x, y) in enumerate(zip(A, B), 1):
        if x != y:
            print(f"✗ 第{i}行不同：\n  甲 {x}\n  乙 {y}"); return 1
    print(f"✗ 行数不同：甲 {len(A)}，乙 {len(B)}"); return 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief"); b.add_argument("--project", required=True); b.add_argument("--ep", type=int, required=True)
    b.add_argument("--out", help="覆盖产出路径（只给对照测试用，产物不进项目流程）")
    s = sub.add_parser("seal"); s.add_argument("--project", required=True)
    s.add_argument("--ep", required=True, help="5 / 1-4 / 5-79 / all")
    s.add_argument("--force", action="store_true", help="批量封存时忽略「60 秒内有写入」拦截")
    s.add_argument("--user-edit", dest="user_edit", action="store_true",
                   help="用户手工改稿通道（用户优先）：内容门禁降级为记录，不拦")
    rb = sub.add_parser("rebaseline")
    rb.add_argument("--project", required=True)
    rb.add_argument("--ep", required=True, help="5 / 1-4 / all；已分组的集自动重分组")
    v = sub.add_parser("verify"); v.add_argument("--project", required=True); v.add_argument("--ep", required=True)
    d = sub.add_parser("brief-diff"); d.add_argument("--a", required=True); d.add_argument("--b", required=True)
    p = sub.add_parser("pick"); p.add_argument("--project", required=True)
    p.add_argument("--force", action="store_true", help="全剧已有选型卡时强制重选（已写分集须重派）")
    pa = sub.add_parser("pick-adopt"); pa.add_argument("--project", required=True)
    a = ap.parse_args()
    return {"brief": cmd_brief, "seal": cmd_seal, "verify": cmd_verify, "brief-diff": cmd_brief_diff,
            "pick": cmd_pick, "pick-adopt": cmd_pick_adopt, "rebaseline": cmd_rebaseline}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
