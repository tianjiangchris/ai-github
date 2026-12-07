#!/usr/bin/env python3
"""流程④a 视频节点分组：从已封存的导演稿算出分组与资产绑定，写进独立文件，不碰导演稿。

导演稿 EPxx.md 是分镜 skill 的唯一产物，manju 不往里加段头、【参考】、【光感】。
视频节点需要的分组和绑定全部放在 $P/_jobs/storyboard/EPxx.groups.json：
  - 分组只在导演稿已有的镜头之间切，不并镜、不拆镜、不改镜序
  - 切点（Z1）只落在：场次转换、入画/出画（主体变化）、话轮转换（发声人变化）
  - 组长按折算秒数判定：原始镜秒求和×0.7；档位 `_config.video.pack_mode`，20-30 或 10-15
  - 一个场次折算后不足下限的独立成组并标 short，不跨场次合并
  - 绑定：主体名 → 本场次所在 beat 的角色状态；场次标题 → 场景状态；正文提到的道具/其他 → 本 beat 的状态
  - 光感：场景状态在空间档案的 light.line 原样带出
认不出或有歧义的一律写进 flags，不猜。

李元袖 G 组稿（仿真人横屏，real＋16:9）走 g_main：一个「### G编号｜」就是一组，
秒数用稿内时间轴半秒向上取整，不折算、不重装；参考由【参考】行的［名称］解析，［站位图X］记进 blocking。

一镜一段导演稿写了「### 站位1-1A｜…」小节（1024，2026-12-03 起）：站位交界和场次一样是硬边界，
组不跨站位码；每组的 blocking＝它所在的那个站位码，p4s 按它出站位图、⑤ 按它挂图。

用法：
  python -I group_storyboard.py --project "$P" --ep 1 [--dry]
退出码：0 写出且无 flag；1 写出但有 flag 需要看；2 导演稿未封存或已改动
"""
import argparse, collections, hashlib, io, json, math, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blocking as BK  # noqa: E402

SCALE = 0.7                                     # 分镜秒数 → 成片秒数：记账、装箱、节点 duration 全用折算值
PACK = {"20-30": (20.0, 30.0), "10-15": (10.0, 15.0)}
# 20-30 档专属放宽：30s 内确实没有合法切点时，允许落到 15–30s（2026-11-30 用户令）。
# 10-15 档不放宽。
RELAX = {"20-30": 15.0}
PACK_DEFAULT = "20-30"
SCENE = re.compile(r"^##\s+(.+?)\s*$")
SHOT = re.compile(r"^#{3,4}\s*镜头?\s*(\d+)\s*[｜|]\s*([\d.]+)\s*秒")
BEAT = re.compile(r"(\d+-\d+)")
SPEAKER = re.compile(r"([^\s：:，。；、（(「“]{1,8}?)(?:（[^）]*）)?\s*(?:同期|VO|OS|vo|os)")


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def parse(md):
    """→ [{no, dur, scene, beat, subjects, speakers, text}]。遇到一级标题（如「# 审计」）即止。"""
    lines = io.open(md, encoding="utf-8").read().split("\n")
    shots, scene, beat, cur, started = [], None, None, None, False
    for ln in lines:
        s = ln.strip()
        if s.startswith("# ") and started:
            break
        m = SCENE.match(s)
        if m and not s.startswith("###"):
            started = True
            scene = m.group(1)
            b = BEAT.search(scene)
            beat = b.group(1) if b else None
            cur = None
            continue
        m = SHOT.match(s)
        if m:
            started = True
            cur = {"no": int(m.group(1)), "dur": float(m.group(2)), "scene": scene, "beat": beat,
                   "subjects": [], "speakers": [], "text": ""}
            shots.append(cur)
            continue
        if BK.HEAD.match(s) or BK.LOOSE.match(s):
            cur = None          # 站位小节写给站位图，不算上一镜的正文
            continue
        if cur is None:
            continue
        cur["text"] += s + "\n"
        if re.match(r"^主体[：:]", s):
            cur["subjects"] = [x.strip() for x in re.split(r"[、，,]", s.split("：", 1)[-1]) if x.strip()]
        if re.match(r"^画面[：:]", s):
            cur["pic"] = s.split("：", 1)[-1] if "：" in s else s
        if re.match(r"^(?:声音|台词)", s):
            body = s.split("：", 1)[-1] if "：" in s else s
            cur["speakers"] = [x for x in SPEAKER.findall(body) if not x.startswith("无")]
    blk = BK.parse("\n".join(lines))["shot"]
    for x in shots:
        x["blk"] = blk.get(x["no"])
    return shots


# 画面行开头的场景头：skill 在每个新场第一镜写「夜，内，温晚柠卧室。」或「日内车内，…」
HEAD_A = re.compile(r"^(?:夜|日|晨|昏|傍晚|清晨|黄昏|凌晨|深夜|午后)\s*[，,]\s*(?:内|外)\s*[，,]\s*([^。；;，,\n]{2,30})")
HEAD_B = re.compile(r"^(?:夜|日|晨|昏|傍晚|清晨|黄昏|凌晨|深夜|午后)\s*(?:内|外)\s*([^。；;，,\n]{2,30})")


def _canon_place(t):
    t = re.sub(r"^\d+-\d+\s*", "", (t or "").strip())
    return re.sub(r"[\s，,。；;、·\-—－_“”「」：:（）()]", "", t)


SID_IN_HEAD = re.compile(r"([CSPO]\d{3}[A-Z]?-\d+)")


def _beat_order(b):
    try:
        return tuple(int(x) for x in b.split("-"))
    except Exception:
        return (9999, 9999)


def anchor_beats(P, ep, shots):
    """用画面行的场景头归场：比台词反推可靠，且不用 skill 额外标场次。

    场景头可能带状态号（温氏集团大楼门口（S067-1）），也可能只有地名；
    先按状态号查总表，再按场景资产名/别名查，最后才按剧本场次地名比。
    返回 (场景头定场镜数, 没对上的 [(镜号, 头)])。
    """
    lines = _ep_lines(P, ep)
    beats = _beats_of(lines)
    if not beats:
        return 0, [(x["no"], "") for x in shots]
    assets = index_assets(P)
    scenes = [a for a in assets if a["type"] == "scene"]
    sid_beats = {st["sid"]: list(st.get("beats") or []) for a in scenes for st in a["states"]}
    name_beats = {}
    for a in scenes:
        bs = {b for st in a["states"] for b in (st.get("beats") or [])}
        for n in [a["name"]] + list(a.get("aliases") or []):
            c = _canon_place(n)
            if c:
                name_beats.setdefault(c, set()).update(bs)
    beat_idx = collections.defaultdict(list)       # 同一 beat 可有多段（接1-2）
    for i, b in enumerate(beats):
        beat_idx[b["beat"]].append(i)

    def pick(cand_beats, cur):
        idx = sorted({i for b in cand_beats for i in beat_idx.get(b, [])})
        if not idx:
            return None
        later = [i for i in idx if i >= cur]
        return (later or idx)[0]

    hit, bad = 0, []
    cur = 0
    for sh in shots:
        if sh.get("beat"):
            continue          # 旁路 scenes.json 已指定，不再按场景头猜
        pic = sh.get("pic") or ""
        m = HEAD_A.match(pic) or HEAD_B.match(pic)
        if not m:
            continue
        raw = m.group(1)
        i = None
        sm = SID_IN_HEAD.search(raw)
        if sm and sm.group(1) in sid_beats:
            i = pick(sid_beats[sm.group(1)], cur)
        place = _canon_place(SID_IN_HEAD.sub("", raw))
        if i is None and place:
            # 资产名要完整出现在场景头里才算；反过来会把「温晚柠卧室」匹配到「温晚柠卧室门口」
            ks = [k for k in name_beats if k and (k == place or k in place)]
            if not ks:
                ks = [k for k in name_beats if k and place in k]
            # 取最长（最具体）的那个资产；它对不上本剧场次就判定解析失败，
            # 不许再退到更短的「温晚柠卧室」上，把走廊静默并进卧室
            for k in sorted(ks, key=len, reverse=True):
                i = pick(name_beats[k], cur)
                break
        if i is None and place:
            cands = []
            from difflib import SequenceMatcher
            for j, b in enumerate(beats):
                bp = _canon_place(b["place"])
                if not bp:
                    continue
                if bp == place or bp in place or place in bp or SequenceMatcher(None, bp, place).ratio() >= 0.7:
                    cands.append(j)
            if cands:
                later = [j for j in cands if j >= cur]
                i = (later or cands)[0]
        if i is None:
            bad.append((sh["no"], raw))
            continue
        place_h = SID_IN_HEAD.sub("", raw).strip()
        scene_name = beats[i]["place"]
        kp = _canon_place(place_h)
        if kp and any(kp and _canon_place(n) in kp for a in scenes
                      for n in [a["name"]] + list(a.get("aliases") or [])):
            scene_name = re.sub(r"[（(].*$", "", place_h).strip() or beats[i]["place"]
        sh["beat"], sh["scene"] = beats[i]["beat"], f"{beats[i]['beat']} {scene_name}"
        cur = i
        hit += 1
    # 场景头只写在场次第一镜：后面的镜头按上一个头往后继承，开头几个镜头往前借第一个头
    order = [sh["no"] for sh in shots]
    last = None
    for sh in shots:
        if sh.get("beat"):
            last = sh
        elif last:
            sh["beat"], sh["scene"] = last["beat"], last["scene"]
    first = next((sh for sh in shots if sh.get("beat")), None)
    if first:
        for sh in shots:
            if sh.get("beat"):
                break
            sh["beat"], sh["scene"] = first["beat"], first["scene"]
    return hit, bad


QUOTED = re.compile(r"[「“\"]([^」”\"]{2,})[」”\"]")


def _ep_lines(P, ep):
    """剧本第 ep 集的正文行。"""
    import storyboard as SB
    lines = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read().split("\n")
    h = SB.ep_heading(lines, ep)
    if not h:
        return []
    start = next(i for i, x in enumerate(lines) if x.strip() == h)
    nxt = re.compile(r"^\s*第\s*[0-9一二三四五六七八九十百]+\s*集")
    for j in range(start + 1, len(lines)):
        if nxt.match(lines[j]):
            return _split_heads(lines[start:j])
    # 返回切过场次头的行：_beats_of 的下标和这里的下标必须是同一份列表
    return _split_heads(lines[start:])


TIME_WORDS = r"(?:日|夜|晨|昏|傍晚|清晨|黄昏|凌晨|深夜|午后)"
# 一行里夹着的场次头：前面不能紧挨数字，否则「31-1 夜」会在「1-1 夜」处再切一刀（T6 就是这么坏的）
HEAD_SPLIT = re.compile(rf"(?<![\d-])(?=\d+-\d+\s+{TIME_WORDS})")
HEAD_NUM = re.compile(r"^\s*(\d+-\d+)\s+(.+?)\s*$")
# 没编号的场次头：「日 外 奥林匹斯山露天神殿」「夜内 寿宴大厅」。只认短行，时间在前、内外紧跟
HEAD_BARE = re.compile(rf"^\s*{TIME_WORDS}\s*[，,、/]?\s*(?:内|外)[\s，,、/]+([^\s：:。▲].{{0,30}}?)\s*$")
# 剧本自己声明的穿插：（接1-2）／【闪回（接1-2）】／【闪回】…【闪回结束】
RESUME = re.compile(r"^\s*[（(【\[]\s*(?:闪回\s*[（(]?\s*)?接\s*(\d+-\d+)\s*[）)】\]]*\s*$")
FLASH_OPEN = re.compile(r"^\s*[【\[(（]\s*闪回\s*[】\])）]\s*$")
FLASH_CLOSE = re.compile(r"^\s*[【\[(（]\s*闪回(?:结束|完|止)\s*[】\])）]\s*$")


def _split_heads(lines):
    """把一行里夹着的场次头切开（`第十一集 11-1 日 内 ... 11-2 ...`）。

    **空行原样保留**：调用方拿 `_ep_lines` 的下标去 `_beats_of` 的区间里查台词落在哪场，
    两边必须是同一份列表。2026-12-01 版在这里用 `if x.strip()` 丢了空行，`_beats_of` 的
    下标比原文少了一截，台词被判进后一场（宙斯 EP01「这里是北境，银风城」判成 1-5）。
    本函数幂等：已经切过的行再切一次结果不变。"""
    out = []
    for l in lines:
        parts = [x for x in HEAD_SPLIT.split(l) if x != ""]
        out.extend(parts or [l])
    return out


def _beats_of(lines):
    """剧本按顺序切成「段」：[{beat, place, i, end, kind}]，i/end 是 `lines` 的下标。

    段的来源：
      head   `1-1 日 内 酒店房间` / `39-1 夜内 寿宴大厅`
      bare   没编号的场次头 `日 外 奥林匹斯山露天神殿`：按前后编号补成 `E-n`（多见于每集第一场）
      resume 剧本写明的穿插 `（接1-2）`，或 `【闪回结束】` 回到闪回前那一场
    同一个 beat 可以出现多段（1-2 → 1-3 → 接1-2 → 接1-3）。下游按「段的顺序」判场次前后，
    不按 beat 编号大小，剧本自己声明的来回切不算倒走。
    """
    lines = _split_heads(lines)
    raw = []
    for i, l in enumerate(lines):
        m = HEAD_NUM.match(l)
        if m:
            rest = m.group(2).split()
            if rest and rest[0].startswith(("场景", "人物", "【")):
                continue
            # 时间与内外景有时分写（夜 内 X），有时并写（夜内 X）；地点取最后一段
            place = rest[-1] if len(rest) <= 2 else " ".join(rest[2:])
            raw.append({"beat": m.group(1), "place": place.strip(), "i": i, "kind": "head"})
            continue
        m = HEAD_BARE.match(l)
        if m and len(l.strip()) <= 40 and not re.search(r"[：:。！？▲]", l):
            raw.append({"beat": None, "place": m.group(1).strip(), "i": i, "kind": "bare"})
            continue
        m = RESUME.match(l)
        if m:
            raw.append({"beat": m.group(1), "place": None, "i": i, "kind": "resume"})
            continue
        if FLASH_OPEN.match(l):
            raw.append({"beat": None, "place": None, "i": i, "kind": "flash_open"})
            continue
        if FLASH_CLOSE.match(l):
            raw.append({"beat": None, "place": None, "i": i, "kind": "flash_close"})
    # 没编号的头：前后有编号就按顺序补；本集只有它一个时按集号补不了，跳过（仍然当边界用）
    nums = [r for r in raw if r["kind"] == "head"]
    for k, r in enumerate(raw):
        if r["kind"] != "bare":
            continue
        prev = next((x for x in reversed(raw[:k]) if x["kind"] == "head"), None)
        nxt = next((x for x in raw[k + 1:] if x["kind"] == "head"), None)
        guess = None
        if prev:
            e, n = prev["beat"].split("-")
            guess = f"{e}-{int(n) + 1}"
        elif nxt:
            e, n = nxt["beat"].split("-")
            if int(n) >= 2:
                guess = f"{e}-{int(n) - 1}"
        if guess and not any(x["beat"] == guess for x in nums):
            r["beat"] = guess
    place_of = {}
    for r in raw:
        if r["kind"] in ("head", "bare") and r["beat"] and r["beat"] not in place_of:
            place_of[r["beat"]] = r["place"]
    # 闪回：开头记住当前场次，结束时回到它
    cur, before_flash = None, None
    out = []
    for r in raw:
        k = r["kind"]
        if k == "flash_open":
            before_flash = cur
            continue
        if k == "flash_close":
            if before_flash:
                r = dict(r, beat=before_flash, kind="resume")
                before_flash = None
            else:
                continue
        if k == "resume" or r["kind"] == "resume":
            r = dict(r, place=place_of.get(r["beat"]) or "")
        if not r["beat"]:
            continue       # 补不出编号的无号头（同集已有这个号）：不当边界，正文仍归上一段
        out.append(r)
        cur = r["beat"]
    for k, b in enumerate(out):
        b["end"] = out[k + 1]["i"] if k + 1 < len(out) else len(lines)
    out = [b for b in out if b["beat"]]
    for k, b in enumerate(out):
        b["seg"] = k
    return out


def norm_cn(t):
    return "".join(re.findall(r"[\u4e00-\u9fff]", t or ""))


def _grams(t):
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _segs_of_beat(beats, beat):
    return [b["seg"] for b in beats if b["beat"] == beat]


def derive_beats(P, ep, shots):
    """导演稿没有段头时（skill 是「一镜一段」格式），用台词在剧本里的位置反推每镜的场次。

    1) 每镜「声音」里的引号台词，逐字在剧本里找，落在哪个场次区间就属于哪个 beat；
    2) 没台词的镜头，先继承前一镜；若画面里出现别的场次地名，按地名改判；
    3) 都判不出的保持 None，交给 flags，不猜。
    """
    from check_prompts import norm
    lines = _ep_lines(P, ep)
    beats = _beats_of(lines)
    if not beats:
        return
    nl = [norm(x) for x in lines]

    def line_of(q):
        nq = norm(q)
        if len(nq) < 4:
            return None
        for i, x in enumerate(nl):
            if nq and nq in x:
                return i
        return None

    def beat_at(i):
        for b in beats:
            if b["i"] <= i < b["end"]:
                return b
        return None

    for sh in shots:
        if sh.get("beat"):
            continue          # 场景头已经定了场，不拿台词覆盖
        qs = QUOTED.findall(sh["text"])
        got = next((beat_at(line_of(q)) for q in qs if line_of(q) is not None), None)
        if got:
            sh["beat"], sh["scene"] = got["beat"], f"{got['beat']} {got['place']}"

    last = None
    for sh in shots:
        if sh["beat"]:
            last = sh["beat"]
            continue
        pick = None
        text = norm(sh["text"])
        # 场次是顺序推进的：只看当前及以后的场次，避免「酒店」这种前缀把后面的镜头拉回第一场
        start = next((i for i, b in enumerate(beats) if b["beat"] == last), 0) if last else 0
        for b in beats[start:]:
            np = norm(b["place"])
            if np and np in text:
                pick = b
                break
        if pick:
            sh["beat"], sh["scene"] = pick["beat"], f"{pick['beat']} {pick['place']}"
            last = pick["beat"]   # 地名改判后，后面无证据的镜头跟新场次走，不许继承回上一场
        elif last:
            b = next((x for x in beats if x["beat"] == last), None)
            sh["beat"] = last
            sh["scene"] = f"{last} {b['place'] if b else ''}".strip()

    # 开头的静场镜头：往前借第一个已知场次，别让第一组没有 beat
    first = next((x for x in shots if x.get("beat")), None)
    if first:
        for sh in shots:
            if sh.get("beat"):
                break
            b = next((x for x in beats if x["beat"] == first["beat"]), None)
            sh["beat"] = first["beat"]
            sh["scene"] = f"{first['beat']} {b['place'] if b else ''}".strip()

    # 兜底：中间还漏的（画面既没地名也没台词），跟上一镜走，别留 None 让整组绑不上
    last = None
    for sh in shots:
        if not sh.get("beat") and last:
            b = next((x for x in beats if x["beat"] == last), None)
            sh["beat"] = last
            sh["scene"] = f"{last} {b['place'] if b else ''}".strip()
        if sh.get("beat"):
            last = sh["beat"]


def dialogue_beats(P, ep, shots, segs=None, kinds=None):
    """每镜的台词原文在剧本里落在哪个场次 → {镜号: beat}。

    这是场次最硬的证据：台词逐字照剧本，位置不会错。
    一句台词在本集出现在两个场次里（重复的口头禅、OS 回声）就不当证据。
    segs 传 dict 时顺带填 {镜号: 段序号}：同一 beat 可能有多段（1-2 → 1-3 → 接1-2），
    判前后要看段序，不能看 beat 编号。"""
    from check_prompts import norm
    lines = _ep_lines(P, ep)
    beats = _beats_of(lines)
    nl = [norm(x) for x in lines]

    def where_seg(q):
        nq = norm(q)
        if len(nq) < 4:
            return None
        got = set()
        for i, x in enumerate(nl):
            if nq in x:
                got.update(b["seg"] for b in beats if b["i"] <= i < b["end"])
        return got.pop() if len(got) == 1 else None

    def where(q):
        s = where_seg(q)
        return beats[s]["beat"] if s is not None else None

    # 主体行里 skill 自己写的状态号（车厢内（S046-7））也是硬证据：
    # 状态在总表里只挂本集一个场次时，这镜就属于那一场
    ep_beats = {b["beat"] for b in beats}
    sid_beat = {}
    for a in index_assets(P):
        for st in a["states"]:
            bs = set(st.get("beats") or []) & ep_beats
            if len(bs) == 1:
                sid_beat[st["sid"]] = next(iter(bs))
    SUBJ_SID = re.compile(r"[（(]([CSPO]\d{3}[A-Z]?-\d+)[）)]")
    # 主体名本身也是证据：一个角色/场景在本集只有一个场次挂了状态（哈迪斯、亡灵军团只在 1-2），
    # 它出现在画面里，这镜就只能是那一场。宙斯这种本集多场都有的不算证据。
    # 2026-12-02：宙斯 EP01 镜028–035 没台词，原来只靠继承，整段空战被留在 1-1 神殿。
    name_beat = {}
    for a in index_assets(P):
        if a.get("type") not in ("char", "scene"):
            continue
        bs = {b for st in a["states"] for b in (st.get("beats") or [])} & ep_beats
        for n in names(a):
            if n and len(n) >= 2:
                name_beat.setdefault(n, set()).update(bs)
    name_beat = {n: next(iter(bs)) for n, bs in name_beat.items() if len(bs) == 1}

    ev, last_seg = {}, -1
    for sh in shots:
        qs = QUOTED.findall(sh["text"])
        seg_hit = {s for s in (where_seg(q) for q in qs) if s is not None}
        hit = {beats[s]["beat"] for s in seg_hit}
        hit |= {sid_beat[s] for n in sh["subjects"] for s in SUBJ_SID.findall(n) if s in sid_beat}
        kind = "台词/状态号"
        if not hit:
            hit = {name_beat[b] for b in (re.sub(r"[（(].*", "", n).strip() for n in sh["subjects"])
                   if b in name_beat}
            kind = "主体"
        if len(hit) == 1:
            b = hit.pop()
            ev[sh["no"]] = b
            if kinds is not None:
                kinds[sh["no"]] = kind
            if segs is not None:
                if len(seg_hit) == 1:
                    s = next(iter(seg_hit))
                else:
                    # 只有状态号证据：取这个 beat 在当前位置之后的第一段
                    cand = _segs_of_beat(beats, b)
                    s = next((x for x in cand if x >= last_seg), cand[-1] if cand else None)
                if s is not None:
                    segs[sh["no"]] = s
                    last_seg = max(last_seg, s)
    return ev, {b["beat"]: b["place"] for b in beats}


def beat_conflict_problems(ep, assets, shots, rooms_auto=False):
    """同一 beat 被 ≥2 个场景状态声明覆盖 → (硬错, 提示)。

    rooms 已声明的降为提示（人已经说了这集哪几镜在哪间）；没声明就是硬错。
    这一条不属于「多房间场次」：多房间是同一处宅子的餐厅/走廊，能被逐镜认出来；
    两个不同地点同时挂一个 beat，只可能是闪回/插叙插进来，或者状态挂错。
    EP06 就是这样：6-1 同时挂接待室(S005-1)与订婚典礼现场(S006-1)，
    静默取一个 → 全 8 组绑 S006-1，画面变成宴会厅。"""
    conf = beat_scene_conflicts(assets)
    used = {str(sh["beat"]) for sh in shots if sh.get("beat")}
    pinned = {str(sh["beat"]) for sh in shots if sh.get("room_pin")}
    if rooms_auto:
        pinned = used
    hard, notes = [], []
    for b in sorted(conf, key=_beat_order):
        if b not in used:
            continue
        det = "、".join(f"{sid}（{nm}）" for sid, nm in conf[b])
        if b in pinned:
            notes.append(f"场次 {b} 被 {len(conf[b])} 个场景状态同时声明（{det}）："
                         f"{'已声明 rooms_auto，按画面证据逐镜认房间' if rooms_auto else '已按 scenes.json 的 rooms 逐镜指定'}")
            continue
        hard.append(beat_conflict_msg(b, conf[b], ep) + f"——场次 {b} 被 {len(conf[b])} 个场景状态同时声明：{det}，"
                    f"闪回/局部场景必须按镜指定")
    return hard, notes


def reconcile_beats(P, ep, shots, rooms_auto=False):
    """场次只许往前走，且必须和台词证据一致。

    场景头/台词反推各管一段，单独看都可能错：「车厢内」能撞到 76-1 豪华车厢，
    也能撞到 76-2 车厢内；没台词的镜头继承上一镜，会把整段拖回上一场。
    一集之内剧本场次是顺序推进的，所以：
      - 有台词证据的镜头，场次以台词为准；
      - 两条同场次证据之间的镜头，只能是这一场；
      - 两个不同场次证据之间的过渡区，按原判夹到这两场之间，且不许倒走；
      - 台词证据自己就倒走（闪回、复述），或过渡区内倒走 → 硬错，人写 scenes.json。
      - 同一 beat 被 ≥2 个场景状态声明覆盖、而这集又没写 rooms → 硬错。
        这一条不属于「多房间场次」：多房间是同一处宅子的餐厅/走廊，可以被逐镜认出来；
        两个不同地点同时挂一个 beat，只可能是闪回/插叙插进来，或者状态挂错。
        EP06 就是这样：6-1 同时挂接待室(S005-1)与订婚典礼现场(S006-1)，
        静默取一个 → 全 8 组绑 S006-1，画面变成宴会厅。
    返回 (改判镜数, 其它硬错, 提示列表, 致命硬错)。
    致命硬错＝同 beat 多场景状态覆盖 + 闪回倒走。这两类只可能是「人没声明」或「状态挂错」，
    --allow-unresolved 也不放行，必须写 EPxx.scenes.json 才往下走。"""
    hard, fatal, notes = [], [], []
    # ① 同 beat 多场景状态覆盖：先于台词证据判，跟这集有没有台词证据无关
    h, n = beat_conflict_problems(ep, index_assets(P), shots, rooms_auto)
    fatal += h
    notes += n
    # 2026-12-02：前后按「剧本段序」判，不按 beat 编号。剧本写了（接1-2）／【闪回】…【闪回结束】
    # 的来回切是声明过的，不算倒走；没声明的往回走仍是致命硬错。
    beats = _beats_of(_ep_lines(P, ep))
    segs, kinds = {}, {}
    ev, place = dialogue_beats(P, ep, shots, segs, kinds)
    strong = {no: segs[no] for no in ev if kinds.get(no) != "主体" and no in segs}
    order = sorted(strong)
    for a, b in zip(order, order[1:]):
        if strong[b] < strong[a]:
            fatal.append(f"闪回倒走：镜{a:03d} 的台词属 {ev[a]}，镜{b:03d} 的台词属 {ev[b]}——台词证据往回走，"
                         f"剧本里也没有（接{ev[b]}）或【闪回】声明；写 EP{ep:02d}.scenes.json 的 rooms 或 cuts 按镜指定")
    # ② 场景头/继承出来的场次往回走：按段序贪心对位，对不上（剧本没声明回到这一场）才算倒走
    run = -1
    for sh in shots:
        b = sh.get("beat")
        cand = _segs_of_beat(beats, b) if b else []
        if not cand:
            continue
        nxt = [s for s in cand if s >= run]
        if not nxt:
            prev = next((x for x in reversed(shots[:shots.index(sh)]) if x.get("beat")), None)
            fatal.append(f"闪回倒走：镜{prev['no'] if prev else 0:03d}→{sh['no']:03d} 场次从 "
                         f"{prev['beat'] if prev else '?'} 退回 {b}——剧本没有（接{b}）或【闪回】声明，"
                         f"只能是闪回插叙；写 EP{ep:02d}.scenes.json 的 cuts 或 rooms 指定")
            break
        run = nxt[0]
    if fatal or not ev:
        return 0, hard, notes, fatal

    # ③ 主体证据（只在本集一个场次出现的人/景）：必须落在前后台词证据之间，落不进就是硬错
    allev, run = {}, -1
    for sh in shots:
        no = sh["no"]
        if no in strong:
            allev[no] = strong[no]
            run = max(run, strong[no])
            continue
        if kinds.get(no) != "主体":
            continue
        hi = min((strong[x] for x in order if x > no), default=None)
        cand = [s for s in _segs_of_beat(beats, ev[no]) if s >= run and (hi is None or s <= hi)]
        if cand:
            allev[no] = cand[0]
            run = cand[0]
        else:
            lo_b = beats[run]["beat"] if run >= 0 else "集首"
            hi_b = beats[hi]["beat"] if hi is not None else "集尾"
            hard.append(f"镜{no:03d} 的主体只在 {ev[no]} 出场，但前后台词证据是 {lo_b}…{hi_b}，"
                        f"剧本没写（接{ev[no]}）：是闪回就写 EP{ep:02d}.scenes.json 按镜指定，否则查主体是否写错")
    # ④ 两条证据之间夹着无证据的过渡区、且两头不是同一段：拿画面对剧本原文找切点。
    #    只数「只在一个候选段里出现」的二字词，镜序单调（段只往后走），平局留在前一段。
    #    宙斯 EP01 镜090–096 打铁：没台词、宙斯多场都在，原来继承成 1-4 卧室。
    lines = _ep_lines(P, ep)
    seg_text = [norm_cn("".join(lines[b["i"]:b["end"]])) for b in beats]
    eorder0 = sorted(allev)
    for a, b in zip(eorder0, eorder0[1:]):
        lo, hi = allev[a], allev[b]
        gap = [sh for sh in shots if a < sh["no"] < b]
        if not gap or hi <= lo:
            continue
        cands = list(range(lo, hi + 1))
        grams = {s: _grams(seg_text[s]) for s in cands}
        cnt = collections.Counter(g for s in cands for g in grams[s])
        uniq = {s: {g for g in grams[s] if cnt[g] == 1} for s in cands}
        sc = [[len(_grams(norm_cn(sh.get("pic") or "")) & uniq[s]) for s in cands] for sh in gap]
        # DP：best[k][j] = 前 k 镜、第 k 镜落在 cands[j] 的最高分（段只往后走）
        n, m = len(gap), len(cands)
        best = [[0] * m for _ in range(n)]
        back = [[0] * m for _ in range(n)]
        for j in range(m):
            best[0][j] = sc[0][j]
        for k in range(1, n):
            run_b, run_j = -1, 0
            for j in range(m):
                if best[k - 1][j] > run_b:
                    run_b, run_j = best[k - 1][j], j
                best[k][j], back[k][j] = run_b + sc[k][j], run_j
        j = max(range(m), key=lambda x: (best[n - 1][x], -x))
        path = [0] * n
        for k in range(n - 1, -1, -1):
            path[k] = j
            j = back[k][j]
        if sum(sc[k][path[k]] for k in range(n)) == 0:
            continue          # 画面跟两边剧本都对不上：保持原判，下面的提示会让人看一眼
        for sh, j in zip(gap, path):
            allev[sh["no"]] = cands[j]
            kinds[sh["no"]] = "画面对剧本"
    changed = 0

    def setseg(sh, s):
        nonlocal changed
        beat = beats[s]["beat"]
        sh["seg"] = s
        if sh.get("beat") != beat:
            changed += 1
            sh["beat"], sh["scene"] = beat, f"{beat} {place.get(beat, '')}".strip()

    eorder = sorted(allev)
    run = -1       # 已经走到的段：场次不回头
    for sh in shots:
        n = sh["no"]
        prev = max((x for x in eorder if x <= n), default=None)
        nxt = min((x for x in eorder if x >= n), default=None)
        lo = allev[prev] if prev is not None else None
        hi = allev[nxt] if nxt is not None else None
        if n in allev:
            s = allev[n]
        elif lo is not None and lo == hi:
            s = lo
        else:
            floor = max(run, lo if lo is not None else -1)
            cur = sh.get("beat")
            cand = [x for x in (_segs_of_beat(beats, cur) if cur else [])
                    if x >= floor and (hi is None or x <= hi)]
            s = cand[0] if cand else (floor if floor >= 0 else hi)
        if s is None:
            continue
        setseg(sh, s)
        run = max(run, s)
    # 过渡区里没有任何场景头，切点只能落在新场次第一句台词上：提示人看一眼
    for a, b in zip(order, order[1:]):
        if ev[a] != ev[b] and b - a > 1:
            gap = [sh for sh in shots if a < sh["no"] < b]
            if gap and all(sh.get("beat") == ev[a] for sh in gap):
                notes.append(f"{ev[a]}→{ev[b]} 的切点按台词定在镜{b:03d}（镜{a + 1:03d}—{b - 1:03d} 无场景头），"
                             f"若中间有新场次的过场镜，写 scenes.json")
    return changed, hard, notes, fatal


def apply_scene_file(P, ep, shots):
    """人工/旁路对齐的场次文件，优先级最高：
    {"cuts":[{"from":1,"beat":"1-1"},{"from":36,"beat":"1-2"}]}
    或 {"shots":{"36":"1-2"}}。场次名从剧本场次头取，不重复写。"""
    f = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.scenes.json")
    if not os.path.isfile(f):
        return 0
    d = json.load(io.open(f, encoding="utf-8"))
    lines = _ep_lines(P, ep)
    beats = {b["beat"]: b["place"] for b in _beats_of(lines)}
    cuts = d.get("cuts")
    if cuts is None and isinstance(d.get("shots"), dict):
        cuts = [{"from": int(k), "beat": v} for k, v in d["shots"].items()]
    cuts = sorted(cuts or [], key=lambda x: int(x["from"]))
    if not cuts:
        return 0
    n = 0
    for i, sh in enumerate(shots):
        pick = None
        for c in cuts:
            if int(c["from"]) <= sh["no"]:
                pick = c
        if not pick:
            continue
        beat = str(pick["beat"])
        # 人工指定的 place 优先于剧本场次头：剧本常把一个大区域写成一场
        # （「3-1 温馨之家副本」），实际这场戏在哪个房间，只有人知道。
        if pick.get("place"):
            place = str(pick["place"])
        elif beat in beats:
            place = beats[beat]
        else:
            raise SystemExit(f"EP{ep:02d}.scenes.json 里的 {beat} 在剧本里没有这个场次（可加 place 指定地点）")
        sh["beat"], sh["scene"] = beat, f"{beat} {place}"
        n += 1
    return n


def apply_room_file(P, ep, shots):
    """人工房间声明，只定房间、不动场次和分组：
    {"rooms": {"68": "S006-1"}} —— 从镜 68 起按 S006-1 的场景算，到本场次下一条指定或下一处直接证据为止。
    {"rooms_auto": true} —— 人看过这集确实是同一处宅子的多房间场次，允许脚本按画面证据逐镜认房间。
    两个键都可同时给：给了 rooms 的抽次由 rooms 定，其余交给 rooms_auto。
    → (指定条数, 是否自动认房间)"""
    f = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.scenes.json")
    if not os.path.isfile(f):
        return 0, False
    d = json.load(io.open(f, encoding="utf-8"))
    rooms = d.get("rooms") or {}
    by = {sh["no"]: sh for sh in shots}
    for k, sid in rooms.items():
        if int(k) not in by:
            raise SystemExit(f"EP{ep:02d}.scenes.json rooms 里的镜 {k} 不存在")
        by[int(k)]["room_pin"] = str(sid)
    return len(rooms), bool(d.get("rooms_auto"))


def can_cut(a, b):
    if a["scene"] != b["scene"]:
        return "场次"
    if a.get("blk") != b.get("blk"):
        return "站位"
    if set(a["subjects"]) != set(b["subjects"]):
        return "入出画"
    if a["speakers"] and b["speakers"] and a["speakers"][-1] != b["speakers"][0]:
        return "话轮"
    return None


def group(shots, pack=PACK_DEFAULT):
    """同一场次、同一站位内按折算秒数装箱：原始镜秒求和×0.7 落在 [下限, 上限] 之间。
    场次和站位码都是硬边界（站位码没写时 blk 全是 None，等于只按场次切）。
    只在已有镜头之间收口，不并镜、不拆镜、不改镜序。"""
    lo, hi = PACK.get(pack, PACK[PACK_DEFAULT])
    groups, flags = [], []
    i = 0
    while i < len(shots):
        key = (shots[i]["scene"], shots[i].get("blk"))
        j = i
        while j < len(shots) and (shots[j]["scene"], shots[j].get("blk")) == key:
            j += 1
        run = shots[i:j]
        k = 0
        while k < len(run):
            raw, end, best, best_ok = 0.0, k, None, None
            while end < len(run) and (raw + run[end]["dur"]) * SCALE <= hi + 1e-9:
                raw += run[end]["dur"]
                end += 1
                if end < len(run) and can_cut(run[end - 1], run[end]):
                    best = end
                    if raw * SCALE >= lo - 1e-9:
                        best_ok = end
            if end == k:  # 单镜折算后已超上限
                flags.append(f"镜{run[k]['no']:03d} 单镜 {run[k]['dur']}s（折算 {run[k]['dur'] * SCALE:.1f}s）"
                             f"超过 {hi:g}s，无法装进一个节点")
                end = k + 1
            elif end < len(run):
                if best_ok:
                    end = best_ok
                elif best and best > k:
                    end = best
                else:
                    flags.append(f"镜{run[end-1]['no']:03d}/{run[end]['no']:03d} 之间被迫切开："
                                 f"{hi:g}s 内没有场次/入出画/话轮切点")
            groups.append(run[k:end])
            k = end
        i = j
    return groups, flags


def index_assets(P):
    d = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))
    return d["assets"]


def names(a):
    return [a["name"]] + list(a.get("aliases") or [])


def state_for(a, beat):
    hit = [s for s in a["states"] if beat in s.get("beats", [])]
    return hit


def rep_shot(g):
    """组内代表镜头：按多数镜头的场次取，跨场次时取更靠后的那场。
    开头一两个静场过渡镜不该把整组标到上一场。"""
    beats = [s["beat"] for s in g if s.get("beat")]
    if not beats:
        return g[0]
    c = collections.Counter(beats)
    best = max(c.values())
    cands = [b for b, n in c.items() if n == best]
    cands.sort(key=lambda b: tuple(int(x) for x in b.split("-") if x.isdigit()))
    want = cands[-1]
    return next((s for s in g if s.get("beat") == want), g[0])


TIME_HEAD = re.compile(r"^(?:夜|日|晨|昏|傍晚|清晨|黄昏|凌晨|深夜|午后)\s*[，,。]?\s*(?:内|外)?\s*[，,。]?\s*")
CAM = re.compile(r"机位(?:在|贴|退到|架在|放在|沿)([^，。；、]{0,14})")
MOVE = re.compile(r"(?:切回|切到|切|回到|背景回到|背景是)([^，。；]{0,12})")
ENTER = re.compile(r"(?:推开|走进|跨进|踏进|闯进|进入|进了|钻进)([^，。；]{0,10})")
ENTER_VERB = re.compile(r"走进|跨进|踏进|闯进|进门|进屋|进来|跨过[^，。；]{0,8}门")
SID_ANY = re.compile(r"(S\d{3}[A-Z]?-\d+)")


def room_keys(a):
    """场景名/别名去括号；带「·」的取后半；再取末两字（走廊、病房、大厅）。
    末两字只在机位/首句短语里用，而且必须在候选里唯一才算。"""
    full, tail = set(), set()
    for n in names(a):
        n = re.sub(r"[（(].*?[）)]", "", n).strip()
        if len(n) >= 2:
            full.add(n)
        if "·" in n:
            full.add(n.split("·")[-1])
    for n in list(full):
        if n.endswith("房间") and len(n) >= 4:
            full.add(n[:-1])            # 「少女房间」→「少女房」，认「推开少女房门」
    for n in list(full):
        if len(n) >= 3:
            tail.add(n[-2:])
    full = {k for k in full if len(k) >= 2}
    return sorted(full, key=len, reverse=True), tail


def beat_conflict_msg(beat, states, ep=None):
    """同 beat 多场景状态覆盖的统一措辞（状态号列表 + 去哪写 rooms）。
    beat_rooms 的退出和 main 的硬错列表共用这一句，不许两边各写一种说法。"""
    ep_lab = f"EP{ep:02d}" if isinstance(ep, int) else "EPxx"
    return (f"⛔ beat {beat} 被多个场景状态覆盖：{'、'.join(sid for sid, _ in states)}；"
            f"请写 _jobs/storyboard/{ep_lab}.scenes.json 的 rooms 按镜指定")


def beat_rooms(assets, beat, ep=None, pinned=False):
    """这个 beat 挂着的场景资产。

    同一 beat 被 ≥2 个场景状态声明覆盖就直接 SystemExit，不再返回列表让调用方
    挑一个或逐个认房间：这种情形不是「多房间场次」（一间宅子里的餐厅/走廊），
    是同一场戏落在两个地点——闪回插叙、或状态挂错。原来这里静默取第一个，
    EP06 因此把整集绑成宴会厅。
    pinned=True 只给「已经按镜声明过 rooms」的调用方（逐镜分房间、接缝诊断）用，不是放行开关。"""
    R = [a for a in assets if a["type"] == "scene" and state_for(a, beat)]
    if len(R) >= 2 and not pinned:
        states = [(st["sid"], a["name"]) for a in R for st in state_for(a, beat)]
        det = "、".join(f"{sid}（{nm}）" for sid, nm in states)
        raise SystemExit(
            beat_conflict_msg(beat, states, ep) + "\n"
            f"   {det}：两个地点挂同一个场次，不能静默取一个。\n"
            f"   确认是同一处宅子的多房间场次（餐厅/走廊/书房），在同一文件写 {{\"rooms_auto\": true}} 放行逐镜认房间；\n"
            f"   或改 01_总表/assets.json：场景状态只声明整场，闪回/局部场景不写进 beats。")
    return R


def beat_scene_conflicts(assets):
    """→ {beat: [(状态号, 场景名)...]}，只留被 ≥2 个场景状态声明覆盖的 beat。
    总表层的事实，与这集分镜里有没有用到无关；table.py check 也用同一口径告警。"""
    seen = collections.OrderedDict()
    for a in assets:
        if a["type"] != "scene":
            continue
        for st in a["states"]:
            for b in st.get("beats") or []:
                seen.setdefault(str(b), []).append((st["sid"], a["name"]))
    return {b: v for b, v in seen.items() if len(v) >= 2}


def shot_room(sh, R):
    """→ (场景资产, 依据) 或 (None, None)。只认直接写出来的地方，不猜。"""
    sid_of = {st["sid"]: a for a in R for st in a["states"]}
    for t in sh["subjects"]:
        for m in SID_ANY.findall(t):
            if m in sid_of:
                return sid_of[m], "主体状态号"
        base = re.sub(r"[（(].*", "", t).strip()
        for a in R:
            if base and base in room_keys(a)[0]:
                return a, "主体"
    pic = sh.get("pic") or ""
    for m in SID_ANY.findall(pic[:40]):
        if m in sid_of:
            return sid_of[m], "场景头状态号"

    def uniq(txt, tails):
        hit = {id(a): a for a in R if any(k in txt for k in room_keys(a)[0])}
        if not hit and tails:
            hit = {id(a): a for a in R if any(k in txt for k in room_keys(a)[1])}
            # 末两字在候选里重名（两个都叫「走廊」）就不算
            tl = [k for a in R for k in room_keys(a)[1]]
            if any(tl.count(k) > 1 and k in txt for k in tl):
                return None
        return next(iter(hit.values())) if len(hit) == 1 else None

    clause = re.split(r"[，。；：]", TIME_HEAD.sub("", pic), maxsplit=1)[0]
    a = uniq(clause, False)
    if a:
        return a, "画面首句"
    for rx, why in ((MOVE, "切回"), (ENTER, "进入"), (CAM, "机位")):
        for m in rx.finditer(pic):
            a = uniq(m.group(1), True)
            if a:
                return a, why
    return None, None


def resolve_rooms(P, assets, shots, ep, flags, pinned_beats=None, strict_ep=None):
    """多房间场次（一个 beat 挂了两个以上场景）逐镜定房间，写到 sh["room"]。
    依据优先级：人工 rooms 指定 > 本镜直接证据 > 同角色上一次有证据的房间 > 上一镜。
    插入的空镜/别处群演不往下带：沿用只看共享角色。"""
    pinned_beats = pinned_beats or set()
    # 群演/路人（C 级）到处都有，不能拿来带房间
    chars = {n for a in assets if a["type"] == "char" and a.get("grade") != "C" for n in names(a)}
    sid_scene = {st["sid"]: a for a in assets if a["type"] == "scene" for st in a["states"]}
    cast = lambda sh: {re.sub(r"[（(].*", "", x).strip() for x in sh["subjects"]} & chars
    by_beat = collections.OrderedDict()
    for sh in shots:
        if sh.get("beat"):
            by_beat.setdefault(sh["beat"], []).append(sh)
    for beat, ss in by_beat.items():
        R = beat_rooms(assets, beat, ep=strict_ep, pinned=beat in pinned_beats)
        if len(R) < 2:
            continue
        last_of, prev, pin = {}, None, None
        for sh in ss:
            if sh.get("room_pin"):
                a = sid_scene.get(sh["room_pin"])
                if not a or a not in R:
                    raise SystemExit(f"EP{ep:02d}.scenes.json rooms 指定镜 {sh['no']} 为 {sh['room_pin']}，"
                                     f"它不是 {beat} 的场景状态")
                pin = a
            a, why = shot_room(sh, R)
            if a:
                pin = None          # 直接证据出现，人工指定到此为止
            elif pin:
                a, why = pin, "人工指定"
            else:
                c = cast(sh)
                hit = [last_of[n] for n in c if n in last_of]
                rooms_here = list(dict.fromkeys(h[0]["name"] for h in hit))
                if len(rooms_here) > 1 and prev and ENTER_VERB.search(sh.get("pic") or ""):
                    # 同框的人上次在不同房间、本镜写了进门：进的是另一个人所在的那间
                    other = [h[0] for h in hit if h[0] is not prev]
                    a, why = other[0], "进门（随同框角色）"
                elif hit:
                    # 同镜多人上次在不同房间：取最近一次
                    hit.sort(key=lambda x: x[1])
                    a, why = hit[-1][0], "沿用（同角色）"
                elif prev:
                    a, why = prev, "沿用（上一镜）"
            sh["room"], sh["room_why"] = (a, why) if a else (None, None)
            if a:
                prev = a
                for n in cast(sh):
                    last_of[n] = (a, sh["no"])
        # 场次开头几镜没证据：按本场次最长的一段补，不拿后面那段的房间往前拖。
        # 闪回是短的插入段（EP06 镜015–019 订婚典礼），把它的房间往前补会把整集带成宴会厅。
        lead = []
        for sh in ss:
            if sh.get("room"):
                break
            lead.append(sh)
        if lead:
            runs, cur = [], []
            for sh in ss:
                if not sh.get("room"):
                    continue
                if cur and cur[-1]["room"] is not sh["room"]:
                    runs.append(cur)
                    cur = []
                cur.append(sh)
            if cur:
                runs.append(cur)
            if runs:
                base = max(runs, key=len)[0]["room"]
                for sh in lead:
                    sh["room"], sh["room_why"] = base, "前补（场次开头无证据，按本场次最长段）"
                if runs[0][0]["room"] is not base:
                    flags.append(f"EP{ep:02d} 镜{lead[0]['no']:03d}–{lead[-1]['no']:03d} 没有房间证据，"
                                 f"按本场次最长段补成「{base['name']}」；若这几镜其实在「{runs[0][0]['room']['name']}」，"
                                 f"写 EP{ep:02d}.scenes.json 的 rooms 指定")


def bind(P, assets, g, ep, flags, tag, pinned_beats=None, strict_ep=None):
    rep = rep_shot(g)
    beat = rep["beat"]
    refs = []
    if not beat:
        flags.append(f"{tag} 场次标题里认不出 beat 号（如 1-1），无法绑定资产")
        return refs, None, []

    def add(a, why):
        st = state_for(a, beat)
        if len(st) == 1:
            if st[0]["sid"] not in refs:
                refs.append(st[0]["sid"])
        elif not st:
            flags.append(f"{tag} {a['name']}（{why}）在 {beat} 没有挂状态")
        else:
            body = "".join(x["text"] for x in g) + rep["scene"]

            def score(x):
                lab = re.sub(r"[（）()·、，,。；;：:\s]", "", x["label"])
                return sum(1 for i in range(len(lab) - 1) if lab[i:i + 2] in body)

            ranked = sorted(st, key=score, reverse=True)
            pick = ranked[0]
            flags.append(f"{tag} {a['name']} 在 {beat} 有多个状态，按组内文本选了 "
                         f"{pick['sid']}（{pick['label']}）")
            if pick["sid"] not in refs:
                refs.append(pick["sid"])

    # 主体可能带状态号：温晚柠（C002-2）。拆开，状态号直接用，别拿整串去比名字
    SUBJ = re.compile(r"^(.+?)[（(]([CSPO]\d{3}[A-Z]?-\d+)[）)]$")
    subj = {}
    for s in g:
        for n in s["subjects"]:
            m = SUBJ.match(n)
            if m:
                subj[m.group(1)] = m.group(2)
            else:
                subj.setdefault(n, None)
    text = "".join(s["text"] for s in g) + rep["scene"]
    chars = [a for a in assets if a["type"] == "char"]
    sid_owner = {st["sid"]: a for a in assets for st in a["states"]}
    for n, sid in sorted(subj.items()):
        if sid and sid in sid_owner:
            if sid not in refs:
                refs.append(sid)
            continue
        hit = [a for a in chars if n in names(a)]
        if hit:
            add(hit[0], "主体")
        elif not any(n in x for a in chars for x in names(a)):
            flags.append(f"{tag} 主体「{n}」在总表里没有对应角色")
    scenes = [a for a in assets if a["type"] == "scene"]
    R = beat_rooms(assets, beat, ep=strict_ep, pinned=beat in (pinned_beats or set()))
    if len(R) >= 2:
        # 多房间场次：场景按镜头里的房间绑，不按场次标题猜
        seen, rooms = [], []
        for s in g:
            if s.get("beat") != beat:
                continue
            a = s.get("room")
            if not a:
                continue
            if a not in seen:
                seen.append(a)
            # 组内来回换房间也要新起一段：只看「和上一段不同」，
            # 不能因为这间在本组前面出现过就并回第一段（组变长后 6→7 镜切回原房间很常见）
            if not rooms or rooms[-1]["scene"] != a["name"]:
                rooms.append({"scene": a["name"], "from": s["no"], "why": s["room_why"]})
        if not seen:
            flags.append(f"{tag} {beat} 是多房间场次（{'、'.join(a['name'] for a in R)}），本组镜头里认不出在哪间："
                         f"写 EP{ep:02d}.scenes.json 的 rooms 指定")
        for a in seen:
            add(a, "场景")
        weak = [r for r in rooms if not r["why"].startswith(("主体", "场景头", "画面首句", "切回", "进入", "进门", "机位", "人工"))]
        if weak and weak[0]["from"] == g[0]["no"]:
            flags.append(f"{tag} {beat} 开头没有房间证据，{weak[0]['why']}「{weak[0]['scene']}」；⑤ 按 groups.json 的 refs 挂场景图")
        g_rooms = rooms
    else:
        g_rooms = None
    key = re.sub(r"^\d+-\d+\s*", "", rep["scene"])
    key = re.sub(r"[\s·．・\-—－_（）()]", "", key)
    hits = []
    for a in scenes:
        for n in names(a):
            cn = re.sub(r"[\s·．・\-—－_（）()]", "", n)
            if not cn:
                continue
            if cn in key:                      # 资产名完整出现在场次里，最可信
                hits.append((2, len(cn), a))
                break
            if key and key in cn:              # 场次名是资产名的前缀（场次写短了）
                hits.append((1, -len(cn), a))
                break
    hits.sort(key=lambda x: (x[0], x[1]), reverse=True)
    sc = [a for _, _, a in hits]
    if g_rooms is not None:
        sc = None
    elif not sc and len(R) == 1:
        # 名字对不上，但总表里该场次只挂了这一个场景：按总表的 beat 绑定走，不是按正文猜。
        # （剧本场次头「旅馆三楼」、资产名「血色旅馆·三楼大床房」这类写法差异）
        flags.append(f"{tag} 场次「{rep['scene']}」名字对不上场景资产，按总表 {beat} 唯一绑定的 {R[0]['name']} 挂")
        sc = R
    elif not sc:
        # 场次名在资产表里一个都对不上：不按正文猜。
        # 猜会把别的场次的景挂进来（EP14 林枫家挂到「阳间城市」，EP28 院长办公室挂 5 张废弃医院图），
        # 而且挂错不拦，会一路带到视频节点。宁可硬错，让人写 scenes.json 或补别名。
        flags.append(f"{tag} 场次「{rep['scene']}」对不上任何场景资产：补别名或写 EP{ep:02d}.scenes.json")
        sc = []
    withst = [a for a in (sc or []) if state_for(a, beat)]
    if sc is None:
        sc = []
    elif sc and not withst:
        # 匹配到的场景在该场次没挂状态（多为「温馨之家副本」这类地点总称撞到某一间房）。
        # 按组内正文再选一次：只认在该 beat 有状态、且名字/片段在正文出现的场景；选不到才硬错。
        body = "".join(x["text"] for x in g) + rep["scene"]
        cands = []
        for a in scenes:
            if a in sc or not state_for(a, beat):
                continue
            kws = set(names(a))
            for n in names(a):
                kws.update(x for x in re.split(r"[·・\-—（）()]", n) if len(x) >= 2)
            cnt = sum(body.count(k) for k in kws if k)
            if cnt:
                cands.append((cnt, a))
        cands.sort(key=lambda x: -x[0])
        if cands:
            flags.append(f"{tag} 场次「{rep['scene']}」先撞到 {sc[0]['name']}（该 beat 无状态），"
                         f"按组内正文改绑 {cands[0][1]['name']}")
            sc = [cands[0][1]]
            withst = [sc[0]]
        else:
            flags.append(f"{tag} 场景 {sc[0]['name']} 没有 {beat} 状态：给资产补 state，或写 EP{ep:02d}.scenes.json 指定")
            sc = []
    for a in (withst[:1] or sc[:1]):
        add(a, "场景")
    other = [a["name"] for a in scenes if a not in sc[:1] and state_for(a, beat)]
    if other and sc and g_rooms is None:
        flags.append(f"{tag} {beat} 还挂着场景 {'、'.join(other)}，本组只绑了 {sc[0]['name']}；若本组镜头在那里拍，需人工补")
    for a in assets:
        if a["type"] in ("prop", "other") and any(x in text for x in names(a)) and state_for(a, beat):
            add(a, "正文提及")
    light = None
    scene_sid = next((r for r in refs if r.startswith("S")), None)
    if scene_sid:
        try:
            import space
            f = space.arch_path(P, scene_sid.split("-")[0])
            if os.path.isfile(f):
                light = space.light_line(space.jload(f), scene_sid) or None
        except Exception:
            light = None
        if not light:
            flags.append(f"{tag} 场景 {scene_sid} 没有空间档案光感")
    return refs, light, g_rooms


# ---------------- 李元袖 G 组稿（仿真人横屏，2026-12-03） ----------------
# 稿子自己装好了箱：一个「### G编号｜…」＝一组＝一个 video 节点，秒数用稿里的时间轴，
# 不折算 0.7、不按 pack_mode 重装。参考从【参考】行的［名称］解析到总表状态号；
# ［站位图2-A］记进 blocking，⑤ 按它挂 p4s 站位图（只挂审过的）。
KIND_TYPE = {"人物": ("char",), "场景": ("scene",), "道具": ("prop",), "群演": ("other", "char")}
NAME_NORM = re.compile(r"[\s·．・\-—－_（）()「」“”\"]")


def g_ceil(sec):
    """节点秒数：半秒向上取整（13.5→14）；整数不动。"""
    return int(math.ceil(round(float(sec), 3) - 1e-9))


def _ep_of(beat):
    m = re.match(r"(\d+)-", str(beat or ""))
    return int(m.group(1)) if m else None


SID_TAIL = re.compile(r"[（(]\s*([A-Za-z]{1,3}\d{3}-\d+)\s*[）)]\s*$")


def g_find_asset(assets, name, kind):
    """［陈雪］／［场景·办公区外走廊］→ 总表资产。
    先认括号里的状态号（［迦陵·犬形·第十世·街市母狗（C001-8）］这种写法是精确标识，
    按名称模糊匹配会被「街市」「钵」这类字样带去别的资产），再精确（名/别名），再去符号精确，再唯一包含。"""
    m = SID_TAIL.search(name)
    if m:
        sid = m.group(1)
        types = KIND_TYPE.get(kind, ("char", "scene", "prop", "other"))
        for a in assets:
            if any(s["sid"] == sid for s in a["states"]):
                if a["type"] not in types:
                    return None, f"［{name}］状态号 {sid} 属于 {a['name']}（{a['type']}），与参考类型「{kind}」不符"
                return a, ""
        return None, f"［{name}］状态号 {sid} 在总表里不存在"
    bare = name.split("·", 1)[1] if kind in ("场景", "道具", "群演") and "·" in name else name
    types = KIND_TYPE.get(kind, ("char", "scene", "prop", "other"))
    pool = [a for a in assets if a["type"] in types]
    for key in (name, bare):
        hit = [a for a in pool if key in names(a)]
        if len(hit) == 1:
            return hit[0], ""
    nb = NAME_NORM.sub("", bare)
    hit = [a for a in pool if any(NAME_NORM.sub("", n) == nb for n in names(a))]
    if len(hit) == 1:
        return hit[0], ""
    if len(nb) >= 2:
        hit = [a for a in pool if any(nb in NAME_NORM.sub("", n) or
                                      (len(NAME_NORM.sub("", n)) >= 2 and NAME_NORM.sub("", n) in nb)
                                      for n in names(a))]
        if len(hit) == 1:
            return hit[0], f"［{name}］按名称包含对到 {hit[0]['name']}"
        if len(hit) > 1:
            return None, f"［{name}］对到多个资产（{'、'.join(a['name'] for a in hit[:4])}）：给资产补别名或改稿里的名称"
    return None, f"［{name}］在总表里找不到（{kind}）"


def g_pick_state(a, beat, text):
    """按 beat 取状态。多个时按状态名片段在本组文字里出现的次数挑；
    本 beat 没挂：只有一个状态就用它，否则取 beat 最近的一个往前的状态（跨集复用）。返回 (sid, 说明)。"""
    st = state_for(a, beat)
    if len(st) == 1:
        return st[0]["sid"], ""
    if len(st) > 1:
        def score(x):
            lab = re.sub(r"[（）()·、，,。；;：:\s]", "", x["label"])
            return sum(1 for i in range(len(lab) - 1) if lab[i:i + 2] in text)
        pick = sorted(st, key=score, reverse=True)[0]
        return pick["sid"], f"{a['name']} 在 {beat} 有多个状态，按组内文字选了 {pick['sid']}（{pick['label']}）"
    if len(a["states"]) == 1:
        return a["states"][0]["sid"], f"{a['name']} 在 {beat} 没挂状态，只有一个状态，用 {a['states'][0]['sid']}"
    key = _beat_order(beat)
    before = [(max((_beat_order(b) for b in s.get("beats", []) if _beat_order(b) <= key), default=None), s)
              for s in a["states"]]
    before = [(k, s) for k, s in before if k is not None]
    if before:
        s = max(before, key=lambda x: x[0])[1]
        return s["sid"], f"{a['name']} 在 {beat} 没挂状态，按最近一次往前的状态用 {s['sid']}（{s['label']}）"
    return None, f"{a['name']} 在 {beat} 及之前都没挂状态"


def g_main(a, P, md, seal):
    import liyuanxiu as LY
    doc = LY.parse(io.open(md, encoding="utf-8").read())
    probs = [m for lv, m in LY.check(doc) if lv == "err"]
    if probs:
        for m in probs:
            print("  ✗ " + m)
        print("✗ G 组稿结构有错，拒写 groups.json"); return 2
    assets = index_assets(P)
    print(f"李元袖 G 组稿：按稿子自己的装箱，一个 G 一个节点；秒数＝稿内时间轴，半秒向上取整；不折算、不重装")
    out, flags, hard = [], [], []
    for g in doc["groups"]:
        tag = g["g"]
        beat = g["beat"]
        if not beat:
            hard.append(f"{tag} 前面没有「### 1-1 场次名」行，判不出场次")
        elif _ep_of(beat) != a.ep:
            flags.append(f"{tag} 场次 {beat} 不属于第{a.ep}集")
        text = g["block"] or ""
        refs, blocking = [], []
        for r in g["refs"]:
            if r["kind"] == "站位图":
                code = re.sub(r"^站位图\s*", "", r["name"]).strip()
                if code and code not in blocking:
                    blocking.append(code)
                continue
            asset, why = g_find_asset(assets, r["name"], r["kind"])
            if not asset:
                (flags if r["kind"] == "群演" else hard).append(f"{tag} {why}")
                continue
            if why:
                flags.append(f"{tag} {why}")
            sid, why = g_pick_state(asset, beat, text) if beat else (None, "无场次")
            if not sid:
                hard.append(f"{tag} {why}")
                continue
            if why:
                flags.append(f"{tag} {why}")
            if sid not in refs:
                refs.append(sid)
        if not any(x.startswith("S") for x in refs):
            R = beat_rooms(assets, beat, ep=None if a.allow_unresolved else a.ep) if beat else []
            if len(R) == 1:
                sid, _ = g_pick_state(R[0], beat, text)
                if sid:
                    refs.append(sid)
                    flags.append(f"{tag} 【参考】里没有场景，按总表 {beat} 唯一的场景 {R[0]['name']} 挂")
            if not any(x.startswith("S") for x in refs):
                hard.append(f"{tag} 没挂到场景资产：【参考】里写［场景·资产名］，或给 {beat} 挂场景状态")
        scenes = [x for x in refs if x.startswith("S")]
        if len(scenes) > 1:
            flags.append(f"{tag} 挂了 {len(scenes)} 个场景（{'、'.join(scenes)}）：组内换场，出片后留意")
        if not blocking:
            flags.append(f"{tag} 【参考】里没有［站位图…］")
        light = None
        if scenes:
            try:
                import space
                f = space.arch_path(P, scenes[0].split("-")[0])
                if os.path.isfile(f):
                    light = space.light_line(space.jload(f), scenes[0]) or None
            except Exception:
                light = None
        sec = g_ceil(g["seconds"])
        a0, b0 = g["shots"][0]["seq"], g["shots"][-1]["seq"]
        item = {"g": tag, "scene": f"{beat} {g['scene']}".strip(), "beat": beat,
                "shots": [a0, b0], "seconds": sec, "raw_seconds": g["seconds"],
                "head": f"{tag}｜{sec}s｜{beat or '?'}｜原镜 {a0:03d}—{b0:03d}",
                "refs": refs, "light": light, "blocking": blocking, "title": g["title"],
                "ref_names": [r["name"] for r in g["refs"]]}
        if sec < 4 or sec > 30:
            hard.append(f"{tag} {g['seconds']}s 不在 Seedance 2.5 的 4–30s 内")
        out.append(item)
    res = {"ep": a.ep, "source": md.replace("\\", "/"), "source_sha256": seal["sha256"],
           "route": "liyuanxiu", "groups": out, "flags": flags}
    for x in out:
        print(f"{x['head']}  稿内 {x['raw_seconds']:g}s  参考 {','.join(x['refs']) or '—'}"
              f"  站位图 {','.join(x['blocking']) or '—'}")
    total = round(sum(g["seconds"] for g in doc["groups"]), 1)
    print(f"\n共 {sum(len(g['shots']) for g in doc['groups'])} 镜 → {len(out)} 组；稿内 {total:g}s → 节点合计 "
          f"{sum(x['seconds'] for x in out)}s；flag {len(flags)}，硬错 {len(hard)}")
    for f in flags:
        print("  ⚠ " + f)
    for f in hard:
        print("  ✗ " + f)
    if hard and not a.allow_unresolved:
        print("✗ 参考没解析全，拒写 groups.json（确认要带病写出加 --allow-unresolved）")
        return 2
    if not a.dry:
        p = os.path.join(P, "_jobs", "storyboard", f"EP{a.ep:02d}.groups.json")
        io.open(p, "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False, indent=1))
        print(f"→ {p}")
    return 1 if flags else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", type=int, required=True)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--allow-unresolved", action="store_true",
                    help="场次/场景资产解析不到时仍然写出（默认拒写，失败显性）")
    ap.add_argument("--rebind", action="store_true",
                    help="组边界照现有 groups.json，只重算参考（场景/角色/道具）；总表改过时用")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    cfg = {}
    cf = os.path.join(P, "_config.json")
    if os.path.isfile(cf):
        cfg = json.load(io.open(cf, encoding="utf-8"))
    pack = str((cfg.get("video") or {}).get("pack_mode") or PACK_DEFAULT)
    if pack not in PACK:
        print(f"⚠ _config.json video.pack_mode={pack!r} 不认识，按 {PACK_DEFAULT} 算")
        pack = PACK_DEFAULT
    lo, hi = PACK[pack]
    md = os.path.join(P, "06_分镜", f"EP{a.ep:02d}.md")
    seal_p = os.path.join(P, "_jobs", "storyboard", f"EP{a.ep:02d}.seal.json")
    if not os.path.isfile(seal_p):
        print(f"✗ EP{a.ep:02d} 未封存：先 storyboard.py seal"); return 2
    seal = json.load(io.open(seal_p, encoding="utf-8"))
    if sha(md) != seal["sha256"]:
        print(f"✗ EP{a.ep:02d}.md 封存后被改动，停止分组")
        print(f"  用户手工改稿（用户优先）：先 python -I storyboard.py rebaseline --project \"{P}\" --ep {a.ep}"
              f" 重封存，再重跑本命令；不得拿旧分组硬建节点。")
        return 2
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import liyuanxiu as LY
    if LY.is_liyuanxiu(io.open(md, encoding="utf-8").read()):
        return g_main(a, P, md, seal)
    print(f"装箱档 {pack}：组秒数＝原始镜秒求和×{SCALE:g}，落在 {lo:g}–{hi:g}s")
    shots = parse(md)
    if not shots:
        print("✗ 导演稿里没有认出镜头标题"); return 2
    bdoc = BK.parse(io.open(md, encoding="utf-8").read())
    any_blk = bool(bdoc["defs"])
    if any_blk:
        print(f"站位小节 {len(bdoc['defs'])} 个（{'、'.join(bdoc['defs'])}）：组不跨站位码")
        for lv, msg in bdoc["problems"]:
            print(("  ✗ 站位 " if lv == "err" else "  ⚠ 站位 ") + msg)
    # 场次：旁路 scenes.json > 画面行场景头 > 台词位置反推
    file_hit = apply_scene_file(P, a.ep, shots)
    anchor_hit, anchor_bad = anchor_beats(P, a.ep, shots)
    if any(not x.get("beat") for x in shots):
        derive_beats(P, a.ep, shots)
    guess_hit = sum(1 for x in shots if x.get("beat")) - anchor_hit
    hard = []
    fatal = []      # --allow-unresolved 也不放行的硬错：同 beat 多场景、闪回倒走
    anchor_warn = []
    # 人工 rooms 先落，冲突判定和逐镜分房间都要看它（rooms 是人对"这一场戏落在哪间"的声明）
    assets = index_assets(P)
    room_pins, rooms_auto = apply_room_file(P, a.ep, shots)
    # 人声明过的 beat：写了 rooms（按镜指定）或 rooms_auto（确认这是多房间场次，交给画面证据）
    declared_beats = {str(x["beat"]) for x in shots if x.get("room_pin") and x.get("beat")}
    if rooms_auto:
        declared_beats = {str(x.get("beat")) for x in shots}
    if anchor_bad:
        hard += [f"镜{no:03d} 的场景头「{pl}」对不上剧本场次；写 EP{a.ep:02d}.scenes.json 指定，别让它静默继承"
                 for no, pl in anchor_bad]
    # 人写了 scenes.json 的集，场次以人为准，不再按台词校正（人可能有意改了场次号，如 EP62/71 的原稿笔误）
    fixed, rec_notes = 0, []
    if not file_hit:
        fixed, rec_hard, rec_notes, rec_fatal = reconcile_beats(P, a.ep, shots, rooms_auto)
        hard += rec_hard
        fatal += rec_fatal
    else:
        # 写了 cuts 的集不走台词校正，但"两个地点挂一个场次"跟场次怎么定无关，照样要判
        h, n = beat_conflict_problems(a.ep, assets, shots, rooms_auto)
        fatal += h
        rec_notes += n
    no_beat = [x["no"] for x in shots if not x.get("beat")]
    if no_beat:
        hard.append("这些镜头判不出场次：" + "、".join(f"{n:03d}" for n in no_beat[:12]))
    print(f"场次解析：旁路定场 {file_hit} 镜，场景头定场 {anchor_hit} 镜，台词反推 {guess_hit} 镜，"
          f"按台词校正 {fixed} 镜，未解析 {len(no_beat)} 镜")
    strict_ep = None if a.allow_unresolved else a.ep
    if fatal:
        # 这两类只可能是「人没声明」或「状态挂错」，带病写出就是错画面：--allow-unresolved 不放行
        for f in fatal:
            print("  ✗ " + f)
        print(f"✗ 场次/场景声明有致命硬错（同 beat 多场景、闪回倒走），拒写 groups.json；"
              f"--allow-unresolved 不放行这条，须写 _jobs/storyboard/EP{a.ep:02d}.scenes.json 的 rooms")
        return 2
    if hard and not a.allow_unresolved:
        # 场次层就判死了（含同 beat 多场景、闪回倒走）：不往下算分组，先把话说清楚
        for f in hard:
            print("  ✗ " + f)
        print("✗ 场次/场景声明有硬错，拒写 groups.json")
        return 2
    if a.rebind:
        # 只重挂参考：组边界照现有 groups.json（节点已按它建过，不能因为重算参考而改边界）
        gj_old = os.path.join(P, "_jobs", "storyboard", f"EP{a.ep:02d}.groups.json")
        if not os.path.isfile(gj_old):
            print(f"✗ --rebind 需要现有 {gj_old} 提供组边界；没有就先跑一次分组"); return 2
        old_groups = json.load(io.open(gj_old, encoding="utf-8")).get("groups") or []
        bounds = [(int(x["shots"][0]), int(x["shots"][1])) for x in old_groups]
        if not bounds:
            print("✗ 现有 groups.json 里没有组"); return 2
        by = {x["no"]: x for x in shots}
        groups, flags = [], []
        for lo, hi in bounds:
            g = [by[n] for n in range(lo, hi + 1) if n in by]
            if not g:
                print(f"✗ 现有组 原镜 {lo:03d}—{hi:03d} 在导演稿里没有镜头"); return 2
            groups.append(g)
        cov = [x["no"] for g in groups for x in g]
        if cov != [x["no"] for x in shots]:
            print("✗ 现有 groups.json 的组没有按顺序不重不漏地覆盖导演稿全部镜头，不能 --rebind"); return 2
    else:
        groups, flags = group(shots, pack)
    flags = anchor_warn + rec_notes + flags
    resolve_rooms(P, assets, shots, a.ep, flags, declared_beats, strict_ep)
    # 冲突 beat 逐镜分完房间后仍有镜头没房间：不给默认值，硬错
    for b, det in beat_scene_conflicts(assets).items():
        if str(b) not in {str(x.get("beat")) for x in shots}:
            continue
        miss = [x["no"] for x in shots if str(x.get("beat")) == str(b) and not x.get("room")]
        if miss:
            hard.append(f"场次 {b} 有 {len(det)} 个场景状态，镜 " + "、".join(f"{n:03d}" for n in miss[:10])
                        + f" 认不出在哪间（{'、'.join(s for s, _ in det)}）；写 EP{a.ep:02d}.scenes.json 的 rooms 指定")
    sid_name = {st["sid"]: x["name"] for x in assets if x["type"] == "scene" for st in x["states"]}
    out = []
    for i, g in enumerate(groups, 1):
        tag = f"G{i:02d}"
        beats_in_g = {x["beat"] for x in g if x.get("beat")}
        if len(beats_in_g) > 1 and a.rebind:
            # 现有分组已定边界、不能动：每个场次各挂各的场景，合并参考
            parts = collections.OrderedDict()
            for x in g:
                parts.setdefault(x.get("beat"), []).append(x)
            refs, light, g_rooms = [], None, []
            for sub in parts.values():
                r_, l_, gr_ = bind(P, assets, sub, a.ep, flags, tag, declared_beats, strict_ep)
                refs += [r for r in r_ if r not in refs]
                light = light or l_
                g_rooms += gr_ or [{"scene": next((sid_name.get(r) for r in r_ if r in sid_name), "?"),
                                    "from": sub[0]["no"], "why": "跨场次分挂"}]
            flags.append(f"{tag} 现有分组的这一组跨场次 {sorted(beats_in_g)}，两边场景都挂上了；"
                         "视频会在组内换场，出片后留意")
        else:
            if len(beats_in_g) > 1:
                hard.append(f"{tag} 跨场次 {sorted(beats_in_g)}：一条视频装不下两个场地")
            refs, light, g_rooms = bind(P, assets, g, a.ep, flags, tag, declared_beats, strict_ep)
        if not any(r.startswith("S") for r in refs):
            hard.append(f"{tag} 场次「{rep_shot(g)['scene']}」没挂到场景资产")
        raw = round(sum(s["dur"] for s in g), 1)
        sec = round(raw * SCALE, 1)
        rep = rep_shot(g)
        item = {"g": tag, "scene": rep["scene"], "beat": rep["beat"],
                "shots": [g[0]["no"], g[-1]["no"]], "seconds": sec, "raw_seconds": raw,
                "head": f"{tag}｜{round(sec)}s｜{rep['beat'] or '?'}｜原镜 {g[0]['no']:03d}—{g[-1]['no']:03d}",
                "refs": refs, "light": light}
        blk = list(dict.fromkeys(x["blk"] for x in g if x.get("blk")))
        if blk:
            item["blocking"] = blk
            if len(blk) > 1:
                flags.append(f"{tag} 跨了 {len(blk)} 个站位（{'、'.join(blk)}）：现有分组是站位写进稿子之前定的，"
                             "两张站位图都挂上；要按站位切组就去掉 --rebind 重分")
        elif any_blk:
            flags.append(f"{tag} 没落在任何站位小节里，不挂站位图")
        if g_rooms is not None:
            item["rooms"] = g_rooms
        floor = RELAX.get(pack, lo)
        # 判定按节点实际提交的整数秒（⑤ 用 round），14.8s 提交就是 15s，不该算不足
        node_sec = int(round(sec))
        if node_sec < round(lo) and node_sec >= round(floor):
            # 装箱时已经优先取 ≥下限的切点；落到这里说明 30s 内没有合法切点，按放宽下限接受
            item["relaxed"] = f"20–30s 内无合法切点，按 {floor:g}s 下限放宽"
        elif node_sec < round(floor):
            k0 = (g[0]["scene"], g[0].get("blk"))
            gi = i - 1          # i 从 1 起数（组号用），取前后组要换回 0 起的下标
            prev_same = gi > 0 and (groups[gi - 1][0]["scene"], groups[gi - 1][0].get("blk")) == k0
            next_same = gi + 1 < len(groups) and (groups[gi + 1][0]["scene"], groups[gi + 1][0].get("blk")) == k0
            if prev_same or next_same:
                item["short"] = f"本场次剩余折算后不足 {floor:g}s"
            elif any_blk and any(x["scene"] == g[0]["scene"] and x.get("blk") != g[0].get("blk") for x in shots):
                item["short"] = f"本站位折算后不足 {floor:g}s，不跨站位合并"
            else:
                item["short"] = f"场次折算后不足 {floor:g}s，不跨场次合并"
        out.append(item)
    res = {"ep": a.ep, "source": md.replace("\\", "/"), "source_sha256": seal["sha256"],
           "groups": out, "flags": flags}
    for x in out:
        print(f"{x['head']}  折算 {x['seconds']}s（原 {x['raw_seconds']}s）  参考 {','.join(x['refs']) or '—'}"
              + (f"  站位 {','.join(x['blocking'])}" if x.get("blocking") else "")
              + ("  [relaxed]" if x.get("relaxed") else "")
              + (f"  [short] {x['short']}" if x.get("short") else ""))
    raw_all = round(sum(s["dur"] for s in shots), 1)
    n_relax = sum(1 for x in out if x.get("relaxed"))
    print(f"\n共 {len(shots)} 镜 → {len(out)} 组；原文 {raw_all}s → 成片 {round(raw_all * SCALE, 1)}s；"
          f"flag {len(flags)}，放宽 {n_relax} 组，硬错 {len(hard)}")
    for f in flags:
        print("  ⚠ " + f)
    for f in hard:
        print("  ✗ " + f)
    if hard and not a.allow_unresolved:
        print("✗ 场次或场景资产没解析全，拒写 groups.json（确认要带病写出加 --allow-unresolved）")
        return 2
    if not a.dry:
        p = os.path.join(P, "_jobs", "storyboard", f"EP{a.ep:02d}.groups.json")
        io.open(p, "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False, indent=1))
        print(f"→ {p}")
    return 1 if flags else 0


if __name__ == "__main__":
    sys.exit(main())
