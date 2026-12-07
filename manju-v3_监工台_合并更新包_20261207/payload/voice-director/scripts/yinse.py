#!/usr/bin/env python3
"""角色音色卡：起草、门禁、全剧撞音检查、词库查询、试听台账。

定位：这是「写提示词」的工具，不调生成接口。生成仍由 manju-v3 ③c 或宿主 MCP 负责。
产出的音色卡是 manju-v3/scripts/voices.py 的超集：四节名不变（台词依据 / 基本属性 /
音色描述 / 试听文本），多出来的「听感预期」「实测」两节 voices.py 会忽略。

文件
  <project>/07_音色/<cid>.md        音色卡
  <project>/07_音色/_实测.jsonl     该项目的试听台账（每行一条）
  ~/.workbuddy/skills/voice-director/ledger.jsonl   跨项目台账（同一份内容，方便复用）

用法
  python -I yinse.py draft  --cid C001 --name 沈砚 --gender 女 --age 青年
                            [--accent 标准普通话（大陆）] [--register 女中音]
                            [--persona 夜班急诊护士] [--lines <_台词/C001.txt>] [--out …]
  python -I yinse.py check  --project P [--cid C001] [--strict]
  python -I yinse.py check  --card 07_音色/C001.md
  python -I yinse.py prompt --project P --cid C001     打印可直接喂 design_voice 的一段话
  python -I yinse.py matrix --project P                全剧音色分布 + 撞音
  python -I yinse.py lexicon [--dim 质感] [--risk safe|warn|ban] [--md]
  python -I yinse.py log    --project P --cid C001 --model minimax-voice-design
                            --words 清亮,元气 --verdict 情绪跑偏 [--expected …] [--actual …]
  python -I yinse.py stats  [--project P]
退出码：0 通过；1 有不合格；2 文件缺失或参数不对
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import types
from collections import Counter, defaultdict
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
LEX = os.path.join(HERE, "lexicon.json")
LEDGER = os.path.join(SKILL, "ledger.jsonl")
VDIR = "07_音色"
GENDERS = ("男", "女")
AGES = ("儿童", "少年", "青年", "中年", "老年")
DIM_ORDER = ("音域", "质感", "语速节奏", "咬字尾音", "情绪底色", "人设")
DESC_MIN, DESC_MAX = 45, 200
SAMPLE_MIN, SAMPLE_MAX = 15, 60
PUNCT = re.compile(r"[\s\u3000，。！？；：、,.!?;:—…·\"'“”‘’（）()《》【】\[\]「」]")
INFER = re.compile(r"^\s*[\[【]推断[\]】]")
FILL = re.compile(r"^\s*[\[【]补写[\]】]\s*")
# ban 组的处置等级：模仿真人、自创混合直接拦；其余给警告，因为偶尔是合理用法
BAN_LEVEL = {"模仿真人": "error", "自创混合": "error",
             "主观评价": "warn", "效果词": "warn", "场景描写": "warn"}
NEG = re.compile(r"(不要|别太|不太|不带|避免|切忌|没那么|不显得|不要那么)")
DIGIT = re.compile(r"\d")
LATIN = re.compile(r"[A-Za-z]{3,}")
SHOUT = re.compile(r"！{2,}|!{2,}|吼|喊|尖叫|咆哮|嘶吼")
VERDICTS = ("达标", "偏老", "偏年轻", "偏尖", "偏闷", "偏小", "不稳", "情绪跑偏", "读错字", "噪声")


# ---------- 基础 ----------
def jl(p):
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def norm(s):
    return PUNCT.sub("", s or "")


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


def fenced(text):
    m = re.search(r"```[^\n]*\n(.*?)```", text or "", re.S)
    return (m.group(1) if m else text or "").strip()


def bigrams(s):
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


def jaccard(a, b):
    A, B = bigrams(a), bigrams(b)
    return len(A & B) / max(1, len(A | B))


def load_lex():
    return jl(LEX)


def find_words(lex, text):
    """描述里命中了词库哪些词（按最长匹配，避免「沙哑」又命中「哑」）。"""
    hit = defaultdict(list)
    for dim, cfg in lex["dimensions"].items():
        for w in sorted(cfg["words"], key=lambda x: -len(x["w"])):
            if w["w"] in text and w["w"] not in hit[dim]:
                hit[dim].append(w["w"])
    return hit


# ---------- 音色卡 ----------
def parse_card(path):
    if not os.path.isfile(path):
        return None
    md = io.open(path, encoding="utf-8").read()
    sec = sections(md)
    attrs = {}
    for ln in sec.get("基本属性", "").splitlines():
        k, _, v = ln.strip(" -*\t").partition("：")
        if v.strip():
            attrs[k.strip()] = v.strip()
    m = re.match(r"^#\s+\S+\s+(.+?)\s*(?:[·・]|$)", md)
    if m and m.group(1).strip():
        attrs.setdefault("角色名", m.group(1).strip())
    return {"file": path, "sec": sec, "attrs": attrs,
            "desc": fenced(sec.get("音色描述", "")),
            "sample": fenced(sec.get("试听文本", "")),
            "lines": [q.strip(" -*>\t") for q in sec.get("台词依据", "").splitlines()
                      if q.strip(" -*>\t")]}


def card_prompt(card):
    """与 manju-v3/scripts/voices.py 的 card_prompt 完全一致，保证提交内容不漂移。"""
    a = card["attrs"]
    head = "%s性，%s，%s。" % (a.get("性别", ""), a.get("年龄段", ""),
                            a.get("口音", "标准普通话"))
    return "音色描述：%s%s\n试听文本：%s" % (head, card["desc"], card["sample"])


# ---------- 检查 ----------

SPECIFIC_ORDER = ("人设", "情绪底色", "咬字尾音", "语速节奏", "音域", "质感")


def dim_lines(desc, lex):
    """把描述按行归到六格。先认有明确标记的格（人设/情绪/咬字/语速/音域），
    剩下的才归质感——否则「字尾收得干净」会被「干净」抢去当质感。"""
    out = defaultdict(list)
    for ln in [x.strip() for x in (desc or "").splitlines() if x.strip()]:
        hit = [d for d in SPECIFIC_ORDER[:-1]
               if re.search(lex["dimensions"][d]["detect"], ln)]
        if hit:
            for d in hit:
                out[d].append(ln)
        elif re.search(lex["dimensions"]["质感"]["detect"], ln):
            out["质感"].append(ln)
    return out


def check_desc(lex, desc, attrs):
    err, warn, info = [], [], []
    if re.search(r"[〈〉]|TODO|XX", desc):
        err.append("描述里还有没填的占位符（〈〉）—— draft 只铺骨架，六格要逐行填")
    n = len(norm(desc))
    if n < DESC_MIN:
        err.append("音色描述 %d 字，至少 %d 字（缺锚点，模型只能给默认嗓子）" % (n, DESC_MIN))
    elif n > DESC_MAX:
        err.append("音色描述 %d 字，超过 %d 字（注意力被稀释，删掉重复修饰）" % (n, DESC_MAX))

    hit = find_words(lex, desc)
    missing = [d for d in DIM_ORDER
               if not re.search(lex["dimensions"][d]["detect"], desc)]
    for d in missing:
        cfg = lex["dimensions"][d]
        if cfg["mandatory"]:
            err.append("缺「%s」—— %s" % (d, cfg["why"]))
        else:
            warn.append("缺「%s」—— %s" % (d, cfg["why"]))
    got = [d for d in DIM_ORDER if d not in missing]
    info.append("六格：" + " ".join(("%s" % d) if d in got else ("·%s" % d) for d in DIM_ORDER))

    for group, cfg in lex["ban"].items():
        hits = []
        for m in re.finditer(cfg["detect"], desc):
            if m.group(0) not in hits:
                hits.append(m.group(0))
        if hits:
            msg = "用了「%s」（%s）：%s" % ("、".join(hits[:3]), group, cfg["why"])
            (err if BAN_LEVEL.get(group) == "error" else warn).append(msg)

    for p in lex["pairs"]:
        if all(w in desc for w in p["words"]):
            msg = "「%s」与「%s」同时出现：%s" % (p["words"][0], p["words"][1], p["why"])
            (err if p["risk"] == "high" else warn).append(msg)

    m = NEG.search(desc)
    if m:
        warn.append("有否定句「%s」—— 模型对「不要什么」的服从度远低于「要什么」，改成正面说法" % m.group(0))

    lines = [x for x in desc.splitlines() if norm(x)]
    if lines and not re.search(lex["dimensions"]["音域"]["detect"], "".join(lines[:2])):
        warn.append("音域没在前两行出现 —— 音域是最硬的锚点，先定声部再写质感")

    for ln in lines:
        for seg in re.split(r"[，。；、,;]", ln):
            if len(norm(seg)) > 45:
                warn.append("这一句 %d 字没断句，模型容易只执行前半段：%s…" % (len(norm(seg)), seg[:18]))
                break

    # 与基本属性打架
    g = attrs.get("性别")
    if g == "女" and re.search(r"男声|男性|男人嗓|男嗓", desc):
        err.append("基本属性写女，描述里出现男声")
    if g == "男" and re.search(r"女声|女性|女人嗓|女嗓", desc):
        err.append("基本属性写男，描述里出现女声")

    a = attrs.get("年龄段")
    if a and a not in AGES:
        err.append("年龄段只能是 %s" % "/".join(AGES))
    if g and g not in GENDERS:
        err.append("性别只能是 %s" % "/".join(GENDERS))
    if not attrs.get("口音"):
        warn.append("没写口音 —— 不写语言底子，标普和方言之间模型自己猜")
    else:
        for w in lex["口音"]["words"]:
            if w["risk"] == "warn" and attrs["口音"].strip() == w["w"]:
                warn.append("口音写的是「%s」—— 太模糊，模型给不出具体调值，写省份或具体腔调" % w["w"])

    hard = len([x for x in err if x.startswith("缺「")])
    other = len(err) - hard
    score = 100 - 14 * hard - 15 * other - 5 * len(warn)
    score = max(0, min(100, score))
    return err, warn, info, score, hit


def check_sample(sample, attrs, desc):
    err, warn = [], []
    body = FILL.sub("", sample)
    n = len(norm(body))
    if not SAMPLE_MIN <= n <= SAMPLE_MAX:
        err.append("试听文本 %d 字，应在 %d–%d 字（样本要落在 1.7–30s 内）"
                   % (n, SAMPLE_MIN, SAMPLE_MAX))
    if DIGIT.search(body):
        warn.append("试听文本有阿拉伯数字 —— TTS 容易读错，会把错误读法一起锚进样本，改成汉字")
    if LATIN.search(body):
        warn.append("试听文本有英文 —— 中文音色念英文容易走调，除非角色本来就要中英混")
    if SHOUT.search(body) and re.search(r"克制|冷淡|沉静|温吞|疏离|疲惫|隐忍", desc):
        warn.append("试听文本里有高强度语气（吼/喊/！！），但情绪底色写的是克制/疲惫类 —— "
                    "样本会把这一下的表演一起锚住，换一句常态语气的台词")
    return err, warn


def check_card(path, lex, strict=False):
    """返回 (code, errs, warns, score, info)。"""
    card = parse_card(path)
    if card is None:
        return 2, ["缺文件 %s" % path], [], 0, []
    err, warn = [], []
    for k in ("台词依据", "基本属性", "音色描述", "试听文本"):
        if k not in card["sec"]:
            err.append("缺「%s」节" % k)
    if err:
        return 1, err, [], 0, []
    e, w, info, score, hit = check_desc(lex, card["desc"], card["attrs"])
    err += e
    warn += w
    es, ws = check_sample(card["sample"], card["attrs"], card["desc"])
    err += es
    warn += ws
    lines_file = os.path.join(os.path.dirname(path), "_台词", os.path.basename(path)[:-3] + ".txt")
    if os.path.isfile(lines_file):
        own = "".join(norm(x) for x in io.open(lines_file, encoding="utf-8").read().splitlines())
        for seg in [x for x in FILL.sub("", card["sample"]).splitlines() if norm(x)]:
            if norm(seg) in own:
                continue
            parts = [x for x in re.split(r"[。！？!?]", seg) if norm(x)]
            if parts and all(norm(x) in own for x in parts):
                warn.append("这一行拼了多句，按一句一行拆开（下游 voices.py 逐行核对台词归属）：%s" % seg.strip()[:24])
            else:
                warn.append("试听文本这一句不在 _台词 里，像别人的台词：%s" % seg.strip()[:24])
    if strict:
        err += warn
        warn = []
    return (1 if err else 0), err, warn, score, info


def warn_from_ledger(desc, records, proj=""):
    """台账里出过问题的词，写进新卡时提前提醒。分清本项目与其他项目。"""
    bad = defaultdict(lambda: defaultdict(set))
    for r in records:
        v = r.get("verdict")
        if v and v != "达标":
            for w in r.get("words") or []:
                bad[w][v].add(r.get("project") or "")
    out = []
    for w in bad:
        if w and w in desc:
            bits = []
            for v, projs in bad[w].items():
                where = "本项目" if proj and proj in projs else "、".join(sorted(x for x in projs if x)) or "其他项目"
                bits.append("%s（%s）" % (v, where))
            out.append("「%s」之前出过：%s" % (w, "；".join(bits)))
    return out


def project_cards(P):
    d = os.path.join(P, VDIR)
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        if f.endswith(".md") and re.match(r"^[A-Za-z]+\d+", f):
            c = parse_card(os.path.join(d, f))
            if c:
                c["cid"] = f[:-3]
                out.append(c)
    return out


def _read_jsonl(p):
    recs = []
    if os.path.isfile(p):
        for ln in io.open(p, encoding="utf-8"):
            ln = ln.strip()
            if ln:
                try:
                    recs.append(json.loads(ln))
                except Exception:
                    pass
    return recs


def ledger_records(P):
    """项目台账优先；同时并入全局里属于别的项目的记录，避免同一条被两个文件重复算。"""
    if not P:
        return _read_jsonl(LEDGER)
    proj = os.path.basename(P)
    mine = _read_jsonl(os.path.join(P, VDIR, "_实测.jsonl"))
    seen = {(r.get("ts"), r.get("cid"), r.get("verdict"), tuple(r.get("words") or [])) for r in mine}
    for r in _read_jsonl(LEDGER):
        if r.get("project") != proj:
            key = (r.get("ts"), r.get("cid"), r.get("verdict"), tuple(r.get("words") or []))
            if key not in seen:
                mine.append(r)
    return mine


def casting_warnings(cards):
    """全剧视角：两个角色听起来会不会是同一个人。"""
    out = []
    for i in range(len(cards)):
        for j in range(i + 1, len(cards)):
            a, b = cards[i], cards[j]
            sim = jaccard(a["desc"], b["desc"])
            ra, rb = a["attrs"].get("音域", ""), b["attrs"].get("音域", "")
            same_reg = bool(ra) and ra == rb
            if sim >= 0.55 or (same_reg and sim >= 0.4):
                out.append("%s《%s》与 %s《%s》撞音（相似度 %.0f%%%s）—— 同剧两个角色会被听成一个人，"
                           "至少改动音域、咬字或语速其中一格"
                           % (a["cid"], a["attrs"].get("角色名", a["cid"]), b["cid"],
                              b["attrs"].get("角色名", b["cid"]), sim * 100,
                              "，同为" + ra if same_reg else ""))
    return out


# ---------- 命令 ----------
def cmd_draft(a):
    name = a.name
    lines = []
    if a.lines and os.path.isfile(a.lines):
        lines = [x.strip() for x in io.open(a.lines, encoding="utf-8") if x.strip()][:3]
    body = """# {cid} {name} · 音色卡
## 台词依据
{lines}
## 基本属性
性别：{gender}
年龄段：{age}
口音：{accent}
音域：{register}
## 音色描述
```
〈第 1 行  音域：{register}，加一句年龄的听感（三十出头 / 四十上下）〉
〈第 2 行  质感：两个到三个词，从词库挑，别自创〉
〈第 3 行  语速节奏：偏快/适中/偏慢 + 快慢发生在哪里 + 停顿时长〉
〈第 4 行  咬字尾音：咬字紧还是松、字头字尾怎么收〉
〈第 5 行  情绪底色：两三个词，写常态不写本场〉
〈第 6 行  人设：两到五个词，这个人是谁〉
```
## 试听文本
```
〈15–60 字，该角色本人台词原文，选常态语气的那几句，别选最激烈的一句〉
```
## 听感预期
- 第一耳朵应该：
- 不该出现：
## 实测
""".format(cid=a.cid, name=name, gender=a.gender, age=a.age,
           accent=a.accent or "标准普通话（大陆）",
           register=a.register or "〈男低音 / 男中音 / 男高音 / 女低音 / 女中音 / 女高音〉",
           lines="\n".join("- " + x for x in lines) or "- 〈剧本原句，逐字复制，至少 2 句〉")
    if a.persona:
        body = body.replace("〈第 6 行  人设：两到五个词，这个人是谁〉", "人设：%s" % a.persona)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        io.open(a.out, "w", encoding="utf-8").write(body)
        print("写 %s" % a.out)
    else:
        print(body)
    return 0


def cmd_check(a):
    lex = load_lex()
    P = os.path.abspath(a.project) if a.project else None
    if a.card:
        code, errs, warns, score, info = check_card(a.card, lex, a.strict)
        print("%s  %s  %d 分" % ("✗" if code else "✓", os.path.basename(a.card), score))
        for m in info:
            print("    " + m)
        for m in errs:
            print("    ✗ " + m)
        for m in warns:
            print("    ! " + m)
        return code
    if not P:
        sys.exit("⛔ 给 --project 或 --card")
    cards = project_cards(P)
    if a.cid:
        cards = [c for c in cards if c["cid"].upper() == a.cid.upper()]
    if not cards:
        print("⛔ %s 下没有音色卡" % os.path.join(P, VDIR))
        return 2
    recs = ledger_records(P)
    bad = 0
    for c in cards:
        code, errs, warns, score, info = check_card(c["file"], lex, a.strict)
        warns = warns + warn_from_ledger(c["desc"], recs, os.path.basename(P))
        bad += bool(code)
        print("%s %s《%s》 %d 分" % ("✗" if code else "✓", c["cid"],
                                    c["attrs"].get("角色名") or c["attrs"].get("姓名") or "", score))
        for m in info:
            print("    " + m)
        for m in errs:
            print("    ✗ " + m)
        for m in warns:
            print("    ! " + m)
    if len(cards) > 1:
        for w in casting_warnings(cards):
            print("    ! " + w)
    print("音色卡 %d/%d 通过" % (len(cards) - bad, len(cards)))
    return 1 if bad else 0



def manju_voices():
    """定位 manju 的 voices.py：manju-v3（v2 已删除）；MANJU_VOICES 可覆盖。"""
    env = os.environ.get("MANJU_VOICES")
    if env:
        return env
    root = os.path.join(os.path.expanduser("~"), ".workbuddy", "skills")
    for name in ("manju-v3", "manju-v2"):
        p = os.path.join(root, name, "scripts", "voices.py")
        if os.path.isfile(p):
            return p
    return os.path.join(root, "manju-v3", "scripts", "voices.py")


def cmd_gate(a):
    """③c-2 的单入口：先过写法门禁，再跑流水线门禁。两个都过才算过。"""
    P = os.path.abspath(a.project)
    code = cmd_check(types.SimpleNamespace(project=P, cid=a.cid, card=None, strict=a.strict))
    print()
    vp = manju_voices()
    if not os.path.isfile(vp):
        print("… 跳过 voices.py check：没找到 %s（设 MANJU_VOICES 指定路径）" % vp)
        return code
    if not os.path.isfile(os.path.join(P, "_config.json")):
        print("… 跳过 voices.py check：%s 不是 manju 项目（缺 _config.json）" % P)
        return code
    print("=== voices.py check（流水线规则）===")
    r = subprocess.run([sys.executable, "-I", vp, "check", "--project", P],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    sys.stdout.write(r.stdout or "")
    sys.stderr.write(r.stderr or "")
    return 1 if (code or r.returncode) else 0


def cmd_prompt(a):
    P = os.path.abspath(a.project)
    path = os.path.join(P, VDIR, "%s.md" % a.cid)
    card = parse_card(path)
    if card is None:
        sys.exit("⛔ 缺 %s" % path)
    print(card_prompt(card))
    return 0


def cmd_matrix(a):
    P = os.path.abspath(a.project)
    cards = project_cards(P)
    if not cards:
        print("⛔ %s 下没有音色卡" % os.path.join(P, VDIR))
        return 2
    lex = load_lex()
    rows = []
    for c in cards:
        at = c["attrs"]
        dl = dim_lines(c["desc"], lex)
        tex = "、".join(find_words(lex, " ".join(dl.get("质感", []))).get("质感", [])[:2])
        spd = re.split(r"[，,。]", " ".join(dl.get("语速节奏", [])))[0][:14]
        emo = re.sub(r"^情绪底色[：:]\s*", "", " ".join(dl.get("情绪底色", [])))
        emo = emo.rstrip("。 ")[:12]
        rows.append((c["cid"], at.get("角色名") or "", at.get("性别", ""),
                     at.get("年龄段", ""), at.get("音域", "") or re.split(r"[，,。]", " ".join(dl.get("音域", [])))[0][:10],
                     tex, spd, emo))
    head = ("编号", "角色", "性别", "年龄", "音域", "质感", "语速", "情绪")
    w = [max(len(str(r[i])) for r in rows + [head]) for i in range(len(head))]
    print("  ".join(str(h) + " " * (w[i] - len(h)) for i, h in enumerate(head)))
    for r in rows:
        print("  ".join(str(v) + " " * (w[i] - len(v)) for i, v in enumerate(r)))
    print()
    ws = casting_warnings(cards)
    for x in ws:
        print("  ! " + x)
    if not ws:
        print("  没有撞音")
    # 分布：同一年龄段+性别扎堆也提醒
    cnt = Counter((r[2], r[3]) for r in rows)
    for (g, ag), n in cnt.items():
        if n >= 3:
            print("  ! %s%s 有 %d 个，注意把这几个的音域和咬字错开" % (ag, g, n))
    return 0


def cmd_lexicon(a):
    lex = load_lex()
    if a.md:
        print("# 六格词库\n")
        print("> 由 `scripts/lexicon.json` 生成。改词库改 json，不要直接改这份。\n")
        for dim in DIM_ORDER:
            cfg = lex["dimensions"][dim]
            print("## %s%s\n" % (dim, "（必填）" if cfg["mandatory"] else ""))
            print(cfg["why"] + "\n")
            print("| 词 | 英文 | 风险 | 说明 |")
            print("|---|---|---|---|")
            for w in cfg["words"]:
                print("| %s | %s | %s | %s |" % (w["w"], w.get("en", ""), w["risk"], w.get("note", "")))
            print()
        print("## 口音\n")
        print("| 写法 | 风险 | 说明 |")
        print("|---|---|---|")
        for w in lex["口音"]["words"]:
            print("| %s | %s | %s |" % (w["w"], w["risk"], w.get("note", "")))
        print()
        print("## 别同时写（交互效应）\n")
        print("| 组合 | 等级 | 原因 |")
        print("|---|---|---|")
        for p in lex["pairs"]:
            print("| %s | %s | %s |" % (" + ".join(p["words"]), p["risk"], p["why"]))
        print()
        print("## 不许出现\n")
        for g, cfg in lex["ban"].items():
            print("- **%s**（%s）：%s" % (g, BAN_LEVEL.get(g, "warn"), cfg["why"]))
        return 0
    dims = [a.dim] if a.dim else list(DIM_ORDER)
    for dim in dims:
        cfg = lex["dimensions"].get(dim)
        if not cfg:
            print("没有这一格：%s（可选 %s）" % (dim, "/".join(DIM_ORDER)))
            continue
        print("## %s%s" % (dim, "（必填）" if cfg["mandatory"] else ""))
        print(cfg["why"])
        for w in cfg["words"]:
            if a.risk and w["risk"] != a.risk:
                continue
            print("  %-12s %-4s %s" % (w["w"], w["risk"], w.get("note", "")))
        print()
    return 0


def cmd_log(a):
    P = os.path.abspath(a.project) if a.project else None
    if a.verdict not in VERDICTS:
        sys.exit("⛔ verdict 只能是 %s" % "/".join(VERDICTS))
    rec = {"ts": datetime.now().strftime("%Y-%m-%d %H:%M"),
           "model": a.model, "cid": a.cid, "words": [x.strip() for x in a.words.split(",") if x.strip()],
           "expected": a.expected, "actual": a.actual, "verdict": a.verdict, "note": a.note,
           "project": os.path.basename(P) if P else ""}
    line = json.dumps(rec, ensure_ascii=False)
    paths = [LEDGER]
    if P:
        paths.insert(0, os.path.join(P, VDIR, "_实测.jsonl"))
    for p in paths:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with io.open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    print("记 %s：%s（%s）" % (a.cid, a.verdict, "、".join(rec["words"])))
    return 0


def cmd_stats(a):
    P = os.path.abspath(a.project) if a.project else None
    recs = ledger_records(P)
    if not recs:
        print("台账还是空的。试听完用 log 记一条，词→效果的对照只有自己跑才有。")
        return 0
    print("共 %d 条" % len(recs))
    print("\n问题分布：")
    for v, n in Counter(r.get("verdict") for r in recs).most_common():
        print("  %-6s %d" % (v, n))
    bad = defaultdict(Counter)
    for r in recs:
        if r.get("verdict") != "达标":
            for w in r.get("words") or []:
                bad[w][r["verdict"]] += 1
    if bad:
        print("\n词→问题（按出现次数）：")
        for w, c in sorted(bad.items(), key=lambda kv: -sum(kv[1].values())):
            print("  %-10s %s" % (w, "、".join("%s×%d" % (k, v) for k, v in c.most_common())))
    bymodel = Counter(r.get("model") for r in recs)
    if len(bymodel) > 1:
        print("\n按模型：")
        for m, n in bymodel.most_common():
            print("  %-24s %d" % (m, n))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("draft")
    p.add_argument("--cid", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--gender", required=True, choices=GENDERS)
    p.add_argument("--age", required=True, choices=AGES)
    p.add_argument("--accent")
    p.add_argument("--register")
    p.add_argument("--persona")
    p.add_argument("--lines")
    p.add_argument("--out")

    p = sub.add_parser("check")
    p.add_argument("--project")
    p.add_argument("--cid")
    p.add_argument("--card")
    p.add_argument("--strict", action="store_true", help="警告也算不合格")

    p = sub.add_parser("gate")
    p.add_argument("--project", required=True)
    p.add_argument("--cid")
    p.add_argument("--strict", action="store_true")

    p = sub.add_parser("prompt")
    p.add_argument("--project", required=True)
    p.add_argument("--cid", required=True)

    p = sub.add_parser("matrix")
    p.add_argument("--project", required=True)

    p = sub.add_parser("lexicon")
    p.add_argument("--dim")
    p.add_argument("--risk", choices=("safe", "warn", "ban"))
    p.add_argument("--md", action="store_true")

    p = sub.add_parser("log")
    p.add_argument("--project")
    p.add_argument("--cid", required=True)
    p.add_argument("--model", default="minimax-voice-design")
    p.add_argument("--words", default="")
    p.add_argument("--expected", default="")
    p.add_argument("--actual", default="")
    p.add_argument("--verdict", required=True)
    p.add_argument("--note", default="")

    p = sub.add_parser("stats")
    p.add_argument("--project")

    a = ap.parse_args()
    return {"draft": cmd_draft, "check": cmd_check, "prompt": cmd_prompt,
            "gate": cmd_gate, "matrix": cmd_matrix, "lexicon": cmd_lexicon, "log": cmd_log,
            "stats": cmd_stats}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
