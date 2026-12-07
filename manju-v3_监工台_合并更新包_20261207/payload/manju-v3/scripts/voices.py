#!/usr/bin/env python3
"""流程③c 角色音色：设计 → 入库 → 绑角色卡 → 给视频节点挂参考音频。

为什么要这一步：Seedance 2.5 只靠提示词描述音色，每组视频各生成各的，同一个角色
在不同组里声音会变。mixed2video 支持参考音频（单条 1.7–30s，每节点最多 10 条），
所以给每个有台词的角色做一段固定的音色样本，凡是该角色开口的组都连上这段音频，
各组参考同一个声音来源。

文件
  07_音色/_台词/<cid>.txt   lines 抽出的该角色全部台词（给写音色卡的子任务读）
  07_音色/<cid>.md          音色卡（子任务写，门禁 check）
  07_音色/voice_jobs.json   音色设计作业（manju-mcp-jobs/v1，mcp_jobs.py 通用；
                            放在 07_音色/ 下，不计入 _jobs/ 的图像预算）
  07_音色/voices.json       绑定结果：cid → 音频节点 / voiceId / 角色卡

用法
  python -I voices.py lines  --project P            抽台词，列出需要音色的角色
  python -I voices.py check  --project P            音色卡门禁
  python -I voices.py jobs   --project P            编译音色设计作业
  python -I voices.py record --project P --cid C001 --audio-node a-xx --url U --duration 5.1
                             [--voice-id libtv_v_…] [--character-uuid …] [--character-version 1]
  python -I voices.py status --project P            绑定进度
  python -I voices.py gate   --project P --ep 1     该集每个开口角色是否都已绑定音色
退出码：0 通过；1 有不合格；2 文件缺失
"""
import argparse, hashlib, io, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_prompts import block, norm, sections, check_source, script_lock_error  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

VDIR = "07_音色"
MODEL = "minimax-voice-design"
GENDERS = ("男", "女")
AGES = ("儿童", "少年", "青年", "中年", "老年")
SAMPLE_MIN, SAMPLE_MAX = 15, 60          # 试听文本去标点后的字数（MiniMax 不保证逐字念完，实测出 5s 左右）
CROWD_RE = re.compile(r"[众群]|齐声|一起|同时")  # 说话人是群体：不算到任何个体角色头上
CROWD_NAME = re.compile(r"[众群]")        # 角色名本身就是群体（比丘众、舍卫城·众人）
FILL_TAG = re.compile(r"^\s*[\[【]补写[\]】]\s*")
DESC_MIN = 40
AUDIO_MIN, AUDIO_MAX = 1.7, 30.0         # Seedance 2.5 mediaConstraints.audio.duration
CLONE_RE = re.compile(r"模仿|克隆|复刻|像.{1,8}(的声音|那样)|配音演员|明星|声优")
DESC_NEED = {"音高": r"音高|音调|低沉|高亢|中低|中高|偏低|偏高",
             "质感": r"音色|嗓音|声线|质感|沙|哑|清|亮|厚|薄|气声|磁性",
             "语速": r"语速|节奏|慢|快|停顿"}
LINE_RE = re.compile(r"^[\s\u3000]*([^\s\u3000：:▲（(]{1,12})(?:[（(][^）)]*[）)])?\s*(?:vo|VO|os|OS)?\s*[：:](.+)$")


def jl(p):
    return json.load(io.open(p, encoding="utf-8"))


def js(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(d, io.open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def chars(P):
    a = jl(os.path.join(P, "01_总表", "assets.json"))
    out = []
    for x in a["assets"]:
        if x["type"] != "char":
            continue
        cid = x.get("id") or x["states"][0]["sid"].split("-")[0]
        out.append({"cid": cid, "name": x["name"], "grade": x.get("grade", "C"),
                    "aliases": [n for n in x.get("aliases") or [] if n and n != x["name"]]})
    return out


def speaker_lines(P, c):
    """剧本里该角色作为说话人的台词（说话人取冒号前，名字或别名全等）。

    2026-12-01：不再按行用 LINE_RE 匹配。有的剧本把整集压成一行（说话人之间只有空格），
    行首锚定的正则只能吃到这一行最前面那一个说话人，其余全被 `(.+)` 吞掉——
    《裁员裁到大动脉》实测 16 个角色抽出 0 句台词，整条音色链从这里就断了。
    改成全文扫「名字（情绪）：台词」，用「前面是行首/空白、不是 △」挡掉叙述行与台词里提到的名字。
    """
    text = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read()
    names = sorted({c["name"], *[a for a in c["aliases"] if a]}, key=len, reverse=True)
    hits, seen = [], set()
    for nm in names:
        rx = re.compile(r"(?:^|[\s\u3000])" + re.escape(nm)
                        + r"(?:[（(][^）)]{0,20}[）)])?\s*[：:]\s*([^△▲\n]{2,400})")
        for m in rx.finditer(text):
            if text[max(0, m.start() - 1):m.start()] in ("△", "▲"):
                continue          # 叙述行里提到的名字，不是说话人
            seg = m.group(0).strip()
            seg = re.split(r"[△▲【]", seg)[0].strip()                      # 切掉紧跟的旁白
            seg = re.split(r"\s{1,2}[^\s：:]{1,12}(?:[（(][^）)]{0,20}[）)])?\s*[：:]",
                           seg, maxsplit=1)[0].strip()                    # 切到下一个说话人
            ends = list(re.finditer(r"[。！？…”」]", seg))
            if ends and ends[-1].end() < len(seg):
                seg = seg[:ends[-1].end()].strip()                         # 切掉句末标点之后的场次头
            body = seg.split("：", 1)[-1] if "：" in seg else seg.split(":", 1)[-1]
            if seg in seen or len(norm(body)) < 2:
                continue
            seen.add(seg)
            hits.append((m.start(), seg))
    return [s for _, s in sorted(hits)]


def vpath(P, *a):
    return os.path.join(P, VDIR, *a)


def load_voices(P):
    f = vpath(P, "voices.json")
    return jl(f) if os.path.isfile(f) else {"schema": "manju-voices/v1", "voices": {}}


def save_voices(P, d):
    js(vpath(P, "voices.json"), d)


def sha1(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


# ---------- 音色卡 ----------
CARD_FMT = """# <cid> <角色名> · 音色卡
## 台词依据
- <剧本里该角色的台词原句，逐字复制，一行一句；至少 2 句（该角色全剧只有 1 句就写 1 句）>
- [推断] <结论> ｜依据：「剧本原句」 ｜推理：<过程>
## 基本属性
性别：男|女
年龄段：儿童|少年|青年|中年|老年
口音：<如 标准普通话>
## 音色描述
```
<给 MiniMax voice design 的描述，≥40 字：音高、音色质感、语速与停顿、情绪底色、说话习惯>
```
## 试听文本
```
<该角色的剧本台词原文 15–60 字，一行一句，可以把该角色的几句台词各占一行拼起来>
```
（该角色全剧台词合计不足 15 字时，才允许首行写 [补写]，后面按人设补写一段 15–60 字的话，
 不得出现其他角色名、不得引入剧本没有的剧情信息）"""


def parse_card(P, cid):
    f = vpath(P, f"{cid}.md")
    if not os.path.isfile(f):
        return None
    md = io.open(f, encoding="utf-8").read()
    sec = sections(md)
    attrs = {}
    for ln in sec.get("基本属性", "").splitlines():
        k, _, v = ln.strip(" -*").partition("：")
        if v:
            attrs[k.strip()] = v.strip()
    return {"file": f, "sec": sec, "attrs": attrs,
            "desc": block(sec.get("音色描述", "")), "sample": block(sec.get("试听文本", "")),
            "lines": [q.strip(" -*>\t") for q in sec.get("台词依据", "").splitlines() if q.strip(" -*>\t")]}


def card_prompt(card):
    a = card["attrs"]
    head = f"{a.get('性别', '')}性，{a.get('年龄段', '')}，{a.get('口音', '标准普通话')}。"
    return f"音色描述：{head}{card['desc']}\n试听文本：{card['sample']}"


LOW_AROUSAL = ("松垮", "懒散", "有气无力", "提不起劲", "昏沉", "困倦", "散漫", "萎靡", "绵软", "发虚")
SLOW_DRAG = re.compile(r"(偏慢|很慢|放慢).{0,12}(拖|坠|散|松)")


def card_warnings(P, c):
    """不拦，只提醒：这类写法会把固定预览句读成没精神，主角尤其要慎用。"""
    card = parse_card(P, c["cid"])
    if not card:
        return []
    d = card["desc"]
    w = []
    hit = [x for x in LOW_AROUSAL if x in d]
    if hit:
        w.append(f"音色描述有低唤醒词：{'、'.join(hit)}。样本念的是固定预览句，这些词会把整条参考音拖平；"
                 "只适合常态就这样的人，主角/需要爆发力的角色别用")
    if SLOW_DRAG.search(d):
        w.append("「慢 + 拖/坠/松」会被读成没精神；改成中等语速、句尾收住，或把这种状态只写进具体场次")
    return w


def card_errors(P, c, script, own=None):
    """own：该角色全部台词正文（norm 过、拼在一起），用于校验试听文本出自该角色本人。"""
    card = parse_card(P, c["cid"])
    if card is None:
        return ["缺音色卡"]
    e = []
    for k in ("台词依据", "基本属性", "音色描述", "试听文本"):
        if k not in card["sec"]:
            e.append(f"缺「{k}」节")
    if e:
        return e
    direct = [q for q in card["lines"] if not q.startswith(("[推断]", "【推断】"))]
    want = min(2, len(c.get("lines") or [None, None]))
    if len(direct) < want:
        e.append(f"台词依据至少 {want} 句剧本直接原文")
    for q in card["lines"]:
        e += check_source(q, script)   # 直接原文带说话人一起校，短台词（「开始了。」）也能过 4 字下限
    a = card["attrs"]
    if a.get("性别") not in GENDERS:
        e.append(f"性别只能是 {'/'.join(GENDERS)}")
    if a.get("年龄段") not in AGES:
        e.append(f"年龄段只能是 {'/'.join(AGES)}")
    d = card["desc"]
    if len(norm(d)) < DESC_MIN:
        e.append(f"音色描述不足 {DESC_MIN} 字")
    for k, rx in DESC_NEED.items():
        if not re.search(rx, d):
            e.append(f"音色描述没写{k}")
    if CLONE_RE.search(d):
        e.append("音色描述不得要求模仿/复刻真人或某位演员")
    s = card["sample"]
    fill = bool(FILL_TAG.match(s))
    body = FILL_TAG.sub("", s)
    n = len(norm(body))
    own = own if own is not None else ""
    if not SAMPLE_MIN <= n <= SAMPLE_MAX:
        e.append(f"试听文本 {n} 字，应在 {SAMPLE_MIN}–{SAMPLE_MAX} 字")
    elif fill:
        if len(own) >= SAMPLE_MIN:
            e.append(f"该角色台词合计 {len(own)} 字，够用，不许 [补写]，用剧本原句")
        others = [x for x in (getattr(card_errors, "names", None) or []) if x not in (c["name"], *c["aliases"])]
        hit = [x for x in others if x in body]
        if hit:
            e.append(f"[补写] 试听文本里出现了其他角色名：{'、'.join(hit)}")
    else:
        for seg in [x for x in body.splitlines() if norm(x)]:
            if norm(seg) not in own:
                e.append(f"试听文本这一句不是该角色的台词原文：{seg.strip()[:30]}")
    return e


# ---------- 台词说话人识别（视频组用） ----------
QUOTE_OPEN = re.compile(r"[「“]")   # 导演稿多用直角引号，旧稿用「」


PRONOUN = re.compile(r"(?<![其])[他她](?![们])")


def _last_name(seg, roster):
    best = None
    for c in roster:
        for n in [c["name"], *c["aliases"]]:
            i = seg.rfind(n)
            if i >= 0 and (best is None or i + len(n) > best[0]):
                best = (i + len(n), c["cid"])
    return best[1] if best else None


def speakers(text, roster, before=""):
    """在【声音与末态】这类文本里找开口说话的角色：每个「 前、上一个 ；。」 之后那一段里出现的名字/别名。
    那一段只有代词（他说：「…」）时，往前（含 before，即提示词前文）找离得最近的角色名。
    群体齐声没有代词也没有个体名，不会被算到个人头上。
    roster: [{cid, name, aliases}]；返回按出现顺序去重的 cid 列表。"""
    out = []
    for m in QUOTE_OPEN.finditer(text):
        seg = re.split(r"[；;。」”]", text[:m.start()])[-1]
        cid = _last_name(seg, roster)
        if cid is None and PRONOUN.search(seg):
            cid = _last_name(before + text[:m.start()], roster)
        if cid and cid not in out:
            out.append(cid)
    return out


def sound_text(prompt, style=""):
    """→ (声层文本, 代词回指用的前文)。
    洗稿时代读【声音与末态】；现在导演稿直通，读每镜开头的 声音／台词 行。
    3d 由 1026 的文本声线卡管声音，不识别、不挂音频边。"""
    if style == "3d":
        return "", ""
    m = re.search(r"【声音与末态】(.*?)(?=【|$)", prompt, re.S)
    if m:
        return m.group(1), prompt[:m.start()]
    lines = [ln.strip() for ln in prompt.split("\n")
             if re.match(r"^(?:声音|台词|台词／声源|台词/声源)[：:]", ln.strip())]
    if not lines:
        return "", ""
    return "\n".join(lines), prompt[:prompt.find(lines[0])]


def project_style(P):
    cf = os.path.join(P, "_config.json")
    if os.path.isfile(cf):
        try:
            return str(json.load(io.open(cf, encoding="utf-8")).get("style") or "").strip()
        except Exception:
            return ""
    return ""


# ---------- 命令 ----------
def is_crowd_name(name):
    """角色名本身是不是群体（含「众」「群」）。③c-1 与 ⑤ 视频门禁共用这一处判定。

    v3 口径（28_角色音色.md ③c-1）：角色名本身是群体的不做音色样本，齐声台词只靠提示词。
    所以视频门禁也不该为这类角色判「缺音色」——同一个规则不能两处各写一遍。
    """
    return bool(CROWD_NAME.search(name or ""))


def roster(P):
    """有台词的角色。群体台词（说话人是 群臣/观澜阁众/X齐声）不算到个体头上；
    角色名本身是群体（含 众/群）的不做音色，齐声台词只靠提示词。"""
    out = []
    for c in chars(P):
        crowd = is_crowd_name(c["name"])
        c.update({"lines": speaker_lines(P, c), "crowd": crowd})
        out.append(c)
    return out


def cmd_lines(P):
    os.makedirs(vpath(P, "_台词"), exist_ok=True)
    need = []
    for c in roster(P):
        if c["crowd"]:
            print(f"  ·  {c['cid']} {c['name']}：群体，不做音色（齐声台词只靠提示词）")
            continue
        if not c["lines"]:
            print(f"  ·  {c['cid']} {c['name']}：无台词，跳过")
            continue
        io.open(vpath(P, "_台词", f"{c['cid']}.txt"), "w", encoding="utf-8").write("\n".join(c["lines"]) + "\n")
        need.append(c)
        print(f"  ✓  {c['cid']} {c['name']}（{c['grade']}）台词 {len(c['lines'])} 句 → {VDIR}/_台词/{c['cid']}.txt")
    d = load_voices(P)
    d["need"] = [c["cid"] for c in need]
    save_voices(P, d)
    print(f"\n需要音色卡 {len(need)} 个：{'、'.join(c['cid'] for c in need)}")
    print("音色卡格式：\n" + CARD_FMT)
    return 0


def cmd_check(P, quiet=False):
    cfg = jl(os.path.join(P, "_config.json"))
    err = script_lock_error(P, cfg)
    if err:
        print(err)
        return 1
    script = norm(io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read())
    need = set(load_voices(P).get("need") or [])
    if not need:
        print("先跑 lines")
        return 2
    bad = 0
    ros = roster(P)
    card_errors.names = [c["name"] for c in ros]   # 只查正名；别名多是称谓（陛下/新皇/百官），补写里允许出现
    for c in ros:
        if c["cid"] not in need:
            continue
        own = "".join(norm(LINE_RE.match(q).group(2)) for q in c["lines"])
        e = card_errors(P, c, script, own)
        if e:
            bad += 1
            for x in e:
                print(f"  ✗ {c['cid']} {c['name']}：{x}")
        else:
            if not quiet:
                print(f"  ✓ {c['cid']} {c['name']}")
            for x in card_warnings(P, c):
                print(f"  ⚠ {c['cid']} {c['name']}：{x}")
    print(f"音色卡 {len(need) - bad}/{len(need)} 通过")
    return 1 if bad else 0


def cmd_jobs(P, redo):
    if cmd_check(P, quiet=True):
        print("⛔ 音色卡门禁没过，不编译作业")
        return 1
    cfg = jl(os.path.join(P, "_config.json"))
    jf = vpath(P, "voice_jobs.json")
    old = {j["sid"]: j for j in (jl(jf)["jobs"] if os.path.isfile(jf) else [])}
    need = load_voices(P)["need"]
    names = {c["cid"]: c["name"] for c in chars(P)}
    unknown = set(redo) - set(need)
    if unknown:
        sys.exit(f"⛔ --redo 里有不需要音色的编号：{'、'.join(sorted(unknown))}")
    jobs = []
    for cid in need:
        card = parse_card(P, cid)
        prompt = card_prompt(card)
        key = "mv-voice-" + sha1(f"{cfg['title']}|{cid}|{MODEL}|{prompt}")[:24]
        j = {"job_id": f"voice:{cid}", "name": f"{cid}·音色", "sid": cid, "asset": names[cid],
             "model": MODEL, "prompt": prompt, "refs": [], "out": f"{VDIR}/{cid}.mp3",
             "group": "角色音色", "idempotency_key": key, "state": "pending", "attempts": 0}
        o = old.get(cid)
        rec = load_voices(P)["voices"].get(cid, {})
        if not o and rec.get("audio_node") and cid not in redo:
            # 作业文件之外已出过样本（手工 record 进来的），视为 done，不再提交
            o = dict(j, state="done", attempts=1, node_id=rec["audio_node"], url=rec.get("url"),
                     idempotency_key=key if rec.get("card_sha") == sha1(prompt) else "external")
        if o and cid in redo:
            n = o.get("redo_n", 0) + 1
            j.update({"redo_n": n, "redo_of": o.get("node_id"), "name": f"{cid}·音色重做{n}",
                      "out": f"{VDIR}/{cid}_重做{n}.mp3",
                      "idempotency_key": "mv-voice-" + sha1(f"{key}|redo|{n}")[:24],
                      "spent_before": o.get("attempts", 0) + o.get("spent_before", 0)})
        elif o and o.get("state") == "done":
            o["stale"] = o.get("idempotency_key") != key and not o.get("redo_n")
            jobs.append(o)
            continue
        elif o and o.get("state") in ("submitting", "submitted"):
            jobs.append(o)
            continue
        elif o:
            j["spent_before"] = o.get("attempts", 0) + o.get("spent_before", 0)
            if o.get("idempotency_key") == key:
                j.update({k: o[k] for k in ("state", "attempts", "error", "error_kind") if k in o})
                j["spent_before"] = o.get("spent_before", 0)
        jobs.append(j)
    js(jf, {"schema": "manju-mcp-jobs/v1", "kind": "voice", "groups": ["角色音色"], "jobs": jobs})
    todo = [j["sid"] for j in jobs if j["state"] == "pending"]
    stale = [j["sid"] for j in jobs if j.get("stale")]
    print(f"写 {jf}：{len(jobs)} 条，待提交 {len(todo)} 条 {'、'.join(todo)}"
          + (f"；音色卡改过但已出样本（不自动重做）：{'、'.join(stale)}" if stale else ""))
    return 0


def cmd_record(P, a):
    d = load_voices(P)
    v = d["voices"].get(a.cid, {})
    if a.audio_node:
        if a.duration is None or not AUDIO_MIN <= a.duration <= AUDIO_MAX:
            sys.exit(f"⛔ 样本时长 {a.duration} 不在 Seedance 参考音频允许的 {AUDIO_MIN}–{AUDIO_MAX}s，"
                     "挂不到视频节点上。改试听文本后 jobs --redo 重做")
        if v.get("audio_node") and v["audio_node"] != a.audio_node:
            v.setdefault("history", []).append({k: v.get(k) for k in ("audio_node", "url", "voice_id", "duration")})
            v.pop("voice_id", None)
        card = parse_card(P, a.cid)
        v.update({"audio_node": a.audio_node, "url": a.url, "duration": round(a.duration, 2),
                  "card_sha": sha1(card_prompt(card)) if card else None})
    for k, val in (("voice_id", a.voice_id), ("character_uuid", a.character_uuid),
                   ("character_version", a.character_version), ("image_node", a.image_node)):
        if val:
            v[k] = val
    if not v.get("audio_node"):
        sys.exit("⛔ 先记录音频节点（--audio-node --url --duration），再记 voiceId / 角色卡")
    v["name"] = {c["cid"]: c["name"] for c in chars(P)}.get(a.cid, a.cid)
    d["voices"][a.cid] = v
    save_voices(P, d)
    print(f"{a.cid} {v['name']}：音频 {v.get('audio_node')} {v.get('duration')}s · "
          f"voiceId {v.get('voice_id') or '—'} · 角色卡 {v.get('character_uuid') or '—'}")
    return 0


def cmd_status(P):
    d = load_voices(P)
    need = d.get("need") or []
    miss = 0
    for cid in need:
        v = d["voices"].get(cid, {})
        steps = [("音频", v.get("audio_node")), ("入库", v.get("voice_id")), ("角色卡", v.get("character_uuid"))]
        ok = all(x for _, x in steps)
        miss += not ok
        card = parse_card(P, cid)
        stale = bool(card and v.get("card_sha") and v["card_sha"] != sha1(card_prompt(card)))
        print(f"  {'✓' if ok else '…'} {cid} {v.get('name', '')}  "
              + "  ".join(f"{n}{'✓' if x else '✗'}" for n, x in steps)
              + (f"  {v['duration']}s" if v.get("duration") else "")
              + ("  ⚠ 音色卡改过，样本是旧的" if stale else ""))
    print(f"{len(need) - miss}/{len(need)} 完成三步")
    return 1 if miss else 0


def ep_blocks(P, ep):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from build_video_nodes import parse_director  # noqa: E402
    gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
    if not (os.path.isfile(gj) and os.path.isfile(md)):
        sys.exit(f"缺输入：{md} 或 {gj}")
    return parse_director(md, ep, gj)


G_SHOT = re.compile(r"^镜头\s*\d+\s*[（(]")
G_TAG = re.compile(r"台词\s*(?:[（(]([^）)]*)[）)])?\s*[：:]\s*[\"“「『]([^\"”」』]+)[\"”」』]")
_OWN = {}


def _own_lines(P, roster):
    """{cid: 该角色全部台词正文（norm 后拼接）}，按项目缓存。"""
    key = (P, tuple(c["cid"] for c in roster))
    if key not in _OWN:
        out = {}
        for c in roster:
            out[c["cid"]] = "\n".join(norm(q.split("：", 1)[-1] if "：" in q else q.split(":", 1)[-1])
                                      for q in speaker_lines(P, c))
        _OWN[key] = out
    return _OWN[key]


def g_speakers(P, prompt, roster):
    """李元袖 G 组稿：逐个镜头行找开口的人。
    ① 台词原文在剧本里只属于一个角色 → 就是他（台词逐字照剧本，最硬）；
    ② 「台词（陈雪）」括号里写了名字 → 用它；
    ③ 「台词」前面这一段里最后出现的角色名（代词时往前找）。
    群体齐声（众人/齐声）不算到个人头上。返回按出现顺序去重的 cid。"""
    own = _own_lines(P, roster) if P else {}
    out, before = [], ""
    for ln in prompt.split("\n"):
        s = ln.strip()
        if not G_SHOT.match(s):
            # 【参考】行/参考表只列资产，里面的「迦陵」「毗罗」不是说话人。
            # 2026-12-03 实测：镜头行以「。」结尾时 seg 为空，会回退到 before，
            # 把参考表里的角色名认成开口人（EP04 有 10 组被误挂 C001）。
            if not s.startswith(("【参考】", "参考图", "［")):
                before += s + "\n"
            continue
        for m in G_TAG.finditer(s):
            note, text = (m.group(1) or "").strip(), m.group(2)
            if CROWD_RE.search(note):
                continue
            cid = None
            nt = norm(text)
            if len(nt) >= 2:
                hit = [c for c, body in own.items() if nt in body]
                if len(hit) == 1:
                    cid = hit[0]
            if cid is None and note:
                cid = _last_name(note, roster)
            if cid is None:
                seg = re.split(r"[。；;]", s[:m.start()])[-1]
                if CROWD_RE.search(seg):
                    continue
                cid = _last_name(seg, roster)
                # 只有出现代词（他/她）时才往前文找；seg 为空（镜头行以「。」结尾）
                # 不能回退——前文里的「母狗」是迦陵的别名，会把旁白认成她开口。
                if cid is None and (PRONOUN.search(seg) or PRONOUN.search(note)):
                    cid = _last_name(before + s[:m.start()], roster)
            if cid and cid not in out:
                out.append(cid)
        before += s + "\n"
    return out


def is_g_prompt(prompt):
    return "【生成需求】" in (prompt or "") and any(G_SHOT.match(x.strip()) for x in (prompt or "").split("\n"))


def voice_refs(P, prompt, d=None, style=""):
    """一组视频提示词里开口角色对应的音频节点：[(cid, name, audio_node)]，以及缺音色的开口角色。"""
    d = d or load_voices(P)
    need = set(d.get("need") or [])
    ros = [c for c in chars(P) if c["cid"] in need]
    got, miss = [], []
    if style != "3d" and is_g_prompt(prompt):
        who = g_speakers(P, prompt, ros)
    else:
        layer, before = sound_text(prompt, style)
        who = speakers(layer, ros, before)
    for cid in who:
        v = d["voices"].get(cid, {})
        name = next(c["name"] for c in ros if c["cid"] == cid)
        (got if v.get("audio_node") else miss).append((cid, name, v.get("audio_node")))
    return got, miss


def cmd_gate(P, ep):
    d = load_voices(P)
    if not d.get("need"):
        print("没有音色清单（voices.py lines 未跑）")
        return 1
    bad = 0
    style = project_style(P)
    for b in ep_blocks(P, ep):
        got, miss = voice_refs(P, b["prompt"], d, style)
        if miss:
            bad += 1
        print(f"  {'✗' if miss else '✓'} {b['g']}  开口：" + ("、".join(f"{n}({c})" for c, n, _ in got + miss) or "无")
              + (f"  缺音色：{'、'.join(n for _, n, _ in miss)}" if miss else ""))
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("lines", "check", "status"):
        sub.add_parser(n).add_argument("--project", required=True)
    p = sub.add_parser("jobs")
    p.add_argument("--project", required=True)
    p.add_argument("--redo", default="", help="用户点名重做的角色编号，逗号分隔")
    p = sub.add_parser("record")
    p.add_argument("--project", required=True); p.add_argument("--cid", required=True)
    p.add_argument("--audio-node"); p.add_argument("--url"); p.add_argument("--duration", type=float)
    p.add_argument("--voice-id"); p.add_argument("--character-uuid")
    p.add_argument("--character-version", type=int); p.add_argument("--image-node")
    p = sub.add_parser("gate")
    p.add_argument("--project", required=True); p.add_argument("--ep", type=int, required=True)
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    if a.cmd == "lines":
        return cmd_lines(P)
    if a.cmd == "check":
        return cmd_check(P)
    if a.cmd == "jobs":
        return cmd_jobs(P, {s.strip().upper() for s in a.redo.split(",") if s.strip()})
    if a.cmd == "record":
        return cmd_record(P, a)
    if a.cmd == "status":
        return cmd_status(P)
    if a.cmd == "gate":
        return cmd_gate(P, a.ep)


if __name__ == "__main__":
    sys.exit(main())
