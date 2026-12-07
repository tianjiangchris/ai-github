#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流程⑤ 视频节点放行门禁（2026-12-01 用户令：最严格、无法绕行）。

用户原话：「确保下次再进入到视频生成节点时，先集中所有算力和注意力，去校对每一个视频节点
所对应的合图版角色资产、场景资产、角色声音都对不对，全部确认完后，再进行生成」。

做法：**先建节点，再审节点上真实绑定的边**。数据层的 refs 是"应该连什么"，只有读回节点
才能知道"实际连了什么"——这两者不一致正是《裁员裁到大动脉》EP02 出问题的形态。

每组审七项：
  1 角色参考＝该状态的资产合图（不是 p3a 面部/三视图、不是 p2 画报）。
    非人类状态（犬形/兽形/宠物）没有两段式，合图＝该状态单张非人类资产图原样落在
    `04_精修/<sid>_资产合图.png`（`stitch_assets.py --from-single`），门禁照常认合图，不开豁免。
  2 场景参考＝Seedream 5.5 终稿且 visual_verdict=pass：后续状态/补视角是 p3b/p2b 的 2K 终稿，
    首状态是 p2 Image 稿经 p3g 清理后的终稿（清理稿还必须源节点仍是当前那张）
  3 道具参考＝该状态的上传/生成节点
  4 声音（real）：每个开口角色都有音色样本，且样本音频挂在节点 audioList 上。
    群体角色免音色（角色名含「众」「群」，v3 ③c-1 口径），不算缺件，表里写「·群体免音色」。
  5 节点实际图片边 == 作业 refs == 数据层应有 refs（三方一致，多一张少一张都算错）
  6 节点提示词 == 作业提示词（建完节点后被谁改过会在这里红）
  7 参考图张数不超模型上限

审完写三样东西：
  _jobs/ep<xx>_gate.md    人可读的核对表（逐组逐项）
  _jobs/ep<xx>_gate.json  放行凭据：每组一个指纹，覆盖 refs 节点 id、音频节点 id、提示词、资产节点名
  （无 --pass 时只打印与写 md，不写 json）

`run_videos.py --go` 每次提交前重算指纹并与凭据比对，不符就拒绝那一组。没有跳过开关。

2026-12-02 加固（宙斯 EP01 分组判错场次、门禁全绿的教训）：
  - `--pre` 逐镜独立判场次（台词位置／主体状态号／只在一场出现的主体／scenes.json），
    不用 groups.json 自己的 beat；装造按逐镜场次核；「主体提到却没挂参考」是硬问题。
  - `--pre` 全过（无硬问题、告警都有逐镜证据说明）才写 _jobs/ep<xx>_preflight.json。
  - `--pass` 必须有这份预检凭据，且分组/总表/导演稿/scenes.json/告警说明自预检后未改。
    `run_videos.py` 提交前再查一遍。
  - 告警放行写 _jobs/ep<xx>_preflight_ack.json，每条要列镜号＋逐字可查的镜头原文＋理由，见 check_acks。

用法：
  python -I video_gate.py --project "$P" --ep 2            # 只审，出表
  python -I video_gate.py --project "$P" --ep 2 --pass     # 全过才写放行凭据
  python -I video_gate.py --project "$P" --ep all --pass
  python -I video_gate.py --project "$P" --ep 2 --only G01,G02 --pass   # 只审这几组（测试用）
退出码：0 全过；1 有 FAIL（不写凭据）；2 输入缺失
"""
import argparse
import glob
import hashlib
import io
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_video_nodes import (parse_director, asset_nodes, seg_refs, read_node,  # noqa: E402
                              ep_list, IMAGE_MAX_REFS, blocking_nodes)
from state_reuse import resolve_node  # noqa: E402
import voices as VO  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

GATE_SCHEMA = "manju-video-gate/v1"


def jl(p, default=None):
    try:
        return json.load(io.open(p, encoding="utf-8"))
    except Exception:
        return default


def jobs_index(P):
    """扫 _jobs/*.json，建 node_id → 作业记录，用于反查一个节点是哪一步产出的。"""
    idx = {}
    for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
        d = jl(f)
        if not isinstance(d, dict):
            continue
        for j in (d.get("jobs") or []):
            if isinstance(j, dict) and j.get("node_id"):
                idx.setdefault(j["node_id"], dict(j, _file=os.path.basename(f)))
    return idx


def canvas_names(P):
    """一次拿画布上全部节点的 id→显示名，避免逐节点读名字（8 组 × 6 个节点太慢）。读不到返回 {}。"""
    try:
        r = subprocess.run(["libtv", "project"], cwd=P, capture_output=True, text=True, encoding="utf-8")
        d = json.loads(r.stdout)
        return {n.get("id"): (n.get("name") or "") for n in (d.get("nodes") or []) if n.get("id")}
    except Exception:
        return {}


def _name_index(assets):
    """角色名/别名 → cid。用来把分镜正文里提到的人名对回资产编号。"""
    idx = {}
    for a in assets:
        if a.get("type") != "char":
            continue
        cid = a.get("id") or (a.get("states") or [{}])[0].get("sid", "").split("-")[0]
        for nm in [a.get("name")] + list(a.get("aliases") or []):
            if nm and len(str(nm)) >= 2:
                idx.setdefault(str(nm), cid)
    return idx


def _subject_names(prompt):
    """从一组提示词的「主体：」行抽人名，返回去重后的名字列表（保序）。"""
    out = []
    for ln in (prompt or "").split("\n"):
        s = ln.strip()
        if not s.startswith("主体："):
            continue
        for nm in re.split(r"[、，,／/]", s[3:]):
            nm = nm.strip()
            if 2 <= len(nm) <= 10 and nm not in out:
                out.append(nm)
    return out


QUOTE_SPAN = re.compile(r"[\"“「『][^\"”」』]*[\"”」』]")


def _unquote(s):
    """去掉引号里的台词：台词里提到的人不算在场（「陈雪说你明天别来了」）。"""
    return QUOTE_SPAN.sub("", s or "")


def is_g_md(md):
    import liyuanxiu as LY
    try:
        return LY.is_liyuanxiu(io.open(md, encoding="utf-8").read())
    except Exception:
        return False


def lyx_shots(P, md):
    """李元袖 G 组稿 → 与 group_storyboard.parse 同形的逐镜列表，no＝全集连续镜号（seq）。
    G 稿没有「主体：」行：subjects 取镜头行（去掉引号内台词）里出现的角色/场景名。→ (shots, doc)"""
    import liyuanxiu as LY
    import group_storyboard as G
    doc = LY.parse(io.open(md, encoding="utf-8").read())
    pool = set()
    try:
        for a in G.index_assets(P):
            if a.get("type") in ("char", "scene"):
                for nm in G.names(a):
                    nm = re.sub(r"[（(].*", "", str(nm or "")).strip()
                    if len(nm) >= 2:
                        pool.add(nm)
    except Exception:
        pass
    pool = sorted(pool, key=len, reverse=True)
    shots = []
    for g in doc["groups"]:
        for sh in g["shots"]:
            bare = _unquote(sh["text"])
            shots.append({"no": sh["seq"], "dur": sh["sec"],
                          "scene": f"{g['beat']} {g['scene']}".strip(), "beat": g["beat"] or None,
                          "subjects": [nm for nm in pool if nm in bare], "speakers": [],
                          "text": sh["text"], "pic": bare, "g": g["g"]})
    return shots, doc


def who_speaks(P, prompt, style, ros):
    """开口角色 cid：G 稿逐镜头行认（台词原文归属 > 括号名 > 前文最后的名字），其余路线读声音层。"""
    if VO.is_g_prompt(prompt):
        return VO.g_speakers(P, prompt, ros)
    layer, before = VO.sound_text(prompt, style)
    return VO.speakers(layer, ros, before)


def split_crowd(ros, cids):
    """把开口角色拆成（要音色的个体, 群体）。

    v3 ③c-1（28_角色音色.md）：角色名本身是群体的不做音色样本，齐声台词只靠提示词。
    所以比丘众/舍卫城·众人这类角色开口时，门禁不能判「没有音色样本」——那是口径写错，
    不是缺件。判定统一走 voices.is_crowd_name，不在这里另写一套「众」字正则。
    """
    name_of = {c["cid"]: c["name"] for c in ros}
    keep, crowd = [], []
    for cid in cids:
        (crowd if VO.is_crowd_name(name_of.get(cid, "")) else keep).append(cid)
    return keep, crowd


def p4s_status(P, ep):
    """站位图作业 → {编号: (state, visual_verdict, node_id)}，只看本集。"""
    d = jl(os.path.join(P, "_jobs", "p4s.json"), {}) or {}
    out = {}
    for j in d.get("jobs") or []:
        if isinstance(j, dict) and j.get("kind") == "p4s" and j.get("ep") in (None, ep) and j.get("code"):
            out[j["code"]] = (j.get("state") or "", j.get("visual_verdict") or "", j.get("node_id") or "")
    return out


def shot_evidence(P, ep, md):
    """逐镜独立判场次 → ({镜号: (beat, 依据)}, shots)。

    **不读 groups.json 的 beat**：分组算错场次时，拿分组的场次去核装造等于自己证明自己
    （宙斯 EP01：镜028–069 空战被分进 1-1 神殿，预检照样全绿）。这里只认单镜自己的硬证据：
      人工 scenes.json 的 cuts > 台词原文在剧本里的位置 > 主体写的状态号 > 只在本集一个场次出场的主体。
    没有硬证据的镜不判（计入「未核」），不继承、不猜。"""
    import group_storyboard as G
    shots = lyx_shots(P, md)[0] if is_g_md(md) else G.parse(md)
    if not os.path.isfile(os.path.join(P, "00_剧本.txt")):
        return None, shots          # 没剧本就核不了：调用方报硬问题，不当作「没证据」放过
    human = {}
    # parse() 已把「## 1-1」段头的场次填进 beat；先清掉，否则第一个 cut 之前的镜头
    # 会把段头场次冒充成「人工指定」，还盖过台词证据
    for sh in shots:
        sh["beat"], sh["scene"] = None, None
    if G.apply_scene_file(P, ep, shots):
        human = {sh["no"]: sh["beat"] for sh in shots if sh.get("beat")}
    kinds = {}
    ev, _ = G.dialogue_beats(P, ep, shots, {}, kinds)
    # 画面行里的道具：本集只有一个场次挂了它的状态（雷霆权杖只在 1-2），也算这一镜的证据。
    # 宙斯 EP01 镜034「闪电里显出宙斯，权杖往下一顿」：宙斯多场都在，只有权杖能定场。
    ep_beats = {b["beat"] for b in G._beats_of(G._ep_lines(P, ep))}
    # 2026-12-03：道具名同时是场景里的普通景物词时，这个词证明不了场次。
    # 《五百世》EP04 的「石头」既是 4-1 的道具（P013-1 孩童捡的碎石），又是 4-2 河边的岸石
    # （S010-1 状态标签「白日·河岸石头」）；4-2 那几个镜写「母狗趴在石头上」被误判成 4-1，
    # 四组报「分组场次错」。景物词当证据会造出假证据，宁可少一条证据，不判错场次。
    scene_words = "".join(
        str(x or "") for a in G.index_assets(P) if a.get("type") == "scene"
        for x in [a.get("name")] + [st.get("label") for st in a.get("states") or []])
    prop_beat = {}
    for a in G.index_assets(P):
        if a.get("type") not in ("prop", "other"):
            continue
        bs = {b for st in a["states"] for b in (st.get("beats") or [])} & ep_beats
        if len(bs) == 1:
            for nm in G.names(a):
                if nm and len(nm) >= 2 and nm not in scene_words:
                    prop_beat[nm] = next(iter(bs))
    out = {}
    for sh in shots:
        n = sh["no"]
        if n in human:
            out[n] = (human[n], "scenes.json 人工指定")
        elif n in ev:
            out[n] = (ev[n], {"主体": "主体只在该场次出场"}.get(kinds.get(n), "台词/状态号在剧本里的位置"))
        else:
            pic = sh.get("pic") or ""
            hit = {bt for nm, bt in prop_beat.items() if nm in pic}
            if not hit:
                # 「权杖」这种简称：道具名去掉修饰前缀后 ≥2 字的尾巴
                hit = {bt for nm, bt in prop_beat.items() if len(nm) >= 3 and nm[-2:] in pic}
            if len(hit) == 1:
                out[n] = (hit.pop(), "画面道具只在该场次出现")
    return out, shots


PREFLIGHT_SCHEMA = "manju-video-preflight/v1"


def _sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else ""


def preflight_inputs(P, ep):
    """预检凭据覆盖的输入：任何一个改了，预检就得重跑。"""
    return {"groups": _sha(os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")),
            "assets": _sha(os.path.join(P, "01_总表", "assets.json")),
            "md": _sha(os.path.join(P, "06_分镜", f"EP{ep:02d}.md")),
            "scenes": _sha(os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.scenes.json")),
            "ack": _sha(ack_path(P, ep))}


def ack_path(P, ep):
    return os.path.join(P, "_jobs", f"ep{ep:02d}_preflight_ack.json")


def warn_key(g, w):
    """一条告警的稳定键：组号 + 告警原文。告警措辞变了，旧的放行说明自动作废。"""
    return f"{g}｜{w}"


def check_acks(P, ep, rows, shots):
    """告警放行说明：每条告警都要逐镜给证据，不收「误报」两个字。

    _jobs/ep<xx>_preflight_ack.json：
      {"acks": {"<组号>｜<告警原文>": {"shots": [28, 29], "evidence": ["镜头原文里的一句", ...],
                                       "why": "为什么这条告警不影响出片"}}}
    校验：shots 必须都在这一组里；evidence 每一句必须逐字出现在所列镜头的正文里，
    且每个所列镜头至少被一句证据覆盖；why 不少于 10 个字。不满足的说明不算数，告警仍挡 --pass。
    2026-12-02：测试会话把「正文提到哈迪斯却没挂」判成误报（理由是镜号在组外，其实就在组内），
    没有核对就放行。这里要求证据逐字可查，判断错了一眼看得出来。"""
    d = jl(ack_path(P, ep), {}) or {}
    acks = d.get("acks") or {}
    by = {sh["no"]: sh for sh in shots}
    for r in rows:
        a, b = [int(x) for x in r["shots"].split("—")]
        r["acked"], r["unacked"] = [], []
        for w in r["warns"]:
            k = warn_key(r["g"], w)
            x = acks.get(k)
            bad = None
            if not isinstance(x, dict):
                bad = "没有放行说明"
            else:
                ss = [int(s) for s in (x.get("shots") or []) if str(s).isdigit()]
                evs = [str(e).strip() for e in (x.get("evidence") or []) if str(e).strip()]
                why = str(x.get("why") or "").strip()
                if not ss:
                    bad = "说明里没列镜号"
                elif any(not (a <= s <= b) or s not in by for s in ss):
                    bad = f"说明列的镜号 {ss} 不全在本组 {a:03d}—{b:03d} 里"
                elif not evs:
                    bad = "说明里没有镜头原文证据"
                elif any(len(re.sub(r"[\W_]", "", e)) < 5 for e in evs):
                    bad = "原文证据每句至少 5 个字，不能拿单字或标点凑"
                else:
                    miss = [e for e in evs if not any(e in by[s]["text"] for s in ss)]
                    uncovered = [s for s in ss if not any(e in by[s]["text"] for e in evs)]
                    if miss:
                        bad = f"证据「{miss[0][:20]}」在所列镜头原文里找不到"
                    elif uncovered:
                        bad = f"镜{uncovered[0]:03d} 没有对应的原文证据"
                    elif len(why) < 10:
                        bad = "why 少于 10 个字"
            if bad:
                r["unacked"].append(f"{w}（{bad}）")
            else:
                r["acked"].append(w)


def preflight_ep(P, ep, only=None):
    """建节点之前的只读预检：不读画布，只用数据层列出「这一组将来会连什么」。

    用错角色资产最常见的形态是「状态不属于这场戏」（把 23-2 的夜行常服挂到 2-1 的白天戏），
    这条只有 assets.json 里的 beats 能查出来，画布上看不见，所以必须放在建之前。
    2026-12-02 起：
      - 场次不再用 groups.json 的 beat，逐镜按 shot_evidence 独立判，挂的装造/场景必须覆盖每镜的场次；
      - 「主体提到某角色却没挂它的参考」从告警升为硬问题（逐镜查，不是整组查）。
    挂了却正文没提的仍是告警，放行要按 check_acks 逐镜给证据。
    """
    gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
    if not (os.path.isfile(gj) and os.path.isfile(md)):
        return None, f"缺输入：{md} 或 {gj}"

    assets = (jl(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []
    cfg = jl(os.path.join(P, "_config.json"), {}) or {}
    style = str(cfg.get("style") or "").strip()
    groups = (jl(gj, {}) or {}).get("groups") or []
    blocks = {b["g"]: b for b in parse_director(md, ep, gj)}
    states = {s["sid"]: (a, s) for a in assets for s in (a.get("states") or []) if s.get("sid")}
    named = _name_index(assets)
    vd = VO.load_voices(P)
    ev, shots = shot_evidence(P, ep, md)
    no_script = ev is None
    ev = ev or {}
    by_no = {sh["no"]: sh for sh in shots}
    is_g = is_g_md(md)
    g_doc = {g["g"]: g for g in (lyx_shots(P, md)[1]["groups"] if is_g else [])}
    p4s = p4s_status(P, ep) if is_g else {}
    ros_all = VO.chars(P)

    rows = []
    for gp in groups:
        g = gp.get("g")
        if only and str(g).upper() not in only:
            continue
        b = blocks.get(g) or {}
        beat = str(gp.get("beat") or "").strip()
        prompt = b.get("prompt") or ""
        items, fails, warns = [], [], []
        lo, hi = int(gp["shots"][0]), int(gp["shots"][1])
        g_shots = [by_no[n] for n in range(lo, hi + 1) if n in by_no]
        g_ev = {n: ev[n] for n in range(lo, hi + 1) if n in ev}

        # ⓪ 逐镜场次 vs 分组场次：分组错了这里直接红，不拿分组自己的 beat 证明自己
        if no_script:
            fails.append("项目里没有 00_剧本.txt，无法逐镜核场次")
        off = [(n, bt, why) for n, (bt, why) in sorted(g_ev.items()) if bt != beat]
        if off:
            det = "；".join(f"镜{n:03d}→{bt}（{why}）" for n, bt, why in off[:6])
            fails.append(f"本组标的场次是 {beat or '?'}，但 {len(off)} 镜的独立证据指向别的场次：{det}"
                         f"——先修分组（group_storyboard.py），不要只改 refs")
        shot_beats = {bt for bt, _ in g_ev.values()} or ({beat} if beat else set())

        for sid in (gp.get("refs") or []):
            kind = sid[0]
            hit = states.get(sid)
            if not hit:
                fails.append(f"{sid} 不在资产总表里（状态号写错或该状态已删）")
                items.append((sid, "—", "—", "—", "✗ 无此状态", ""))
                continue
            a, s = hit
            role = a.get("name") or a.get("id") or ""
            wear = s.get("label") or ""
            who = f"{role}·{wear}" if wear else role
            beats = [str(x) for x in (s.get("beats") or [])]
            # 按逐镜证据的场次核，不按分组的 beat：分组判错时两者不一致，这里才拦得住
            need = sorted(shot_beats | ({beat} if beat else set()))
            lack = [x for x in need if x not in beats]
            if kind in ("C", "S") and beats and lack:
                # 这场戏用不上这个状态：最典型的「用错角色资产」
                fails.append(f"{sid} 的装造属于 {'、'.join(beats[:6])}，不含本组场次 {'、'.join(lack)}"
                             + ("（按逐镜证据）" if any(x != beat for x in lack) else ""))
                beat_cell = "✗ 不含 " + "、".join(lack)
            else:
                beat_cell = ("✓ " + "、".join(need)) if need else "—"
            src = s.get("out") or ""
            if kind == "C":
                fp = os.path.join(P, "04_精修", f"{sid}_资产合图.png")
                src = f"04_精修/{sid}_资产合图.png" + ("" if os.path.isfile(fp) else "（文件未生成）")
                if not os.path.isfile(fp):
                    warns.append(f"{sid} 的合图文件还没拼出来：先跑 stitch_assets.py --sid {sid}")
            elif kind == "S":
                src = "p3g/p3b/p2b Seedream 终稿（需 pass）"
            items.append((sid, who, beat_cell, src, "预检", ""))

        # 交叉核对：正文提到的人 vs 挂了的角色。逐镜查，报出是哪几镜
        refs_c = {sid for sid in (gp.get("refs") or []) if sid.startswith("C")}
        refs_cid = {states[sid][0].get("id") or sid.split("-")[0] for sid in refs_c if sid in states}
        mentioned, where = {}, {}
        for sh in g_shots:
            for nm in sh["subjects"]:
                nm = re.sub(r"[（(].*", "", nm).strip()
                cid = named.get(nm)
                if cid:
                    mentioned.setdefault(cid, nm)
                    where.setdefault(cid, []).append(sh["no"])
        for nm in _subject_names(prompt):
            cid = named.get(nm)
            if cid:
                mentioned.setdefault(cid, nm)
        # 李元袖 G 稿没有「主体：」行。硬证据＝开口的人＋【人物表演】【场景与站位】里写到的人；
        # 只在镜头描写里顺带提到（「看向王总办公室」）的降为告警，按 check_acks 逐镜说明放行。
        firm = None
        if is_g:
            gd = g_doc.get(g) or {}
            fx = "\n".join((gd.get("fields") or {}).get(k, "") for k in ("人物表演", "场景与站位"))
            fx = _unquote(fx)
            firm = {cid for nm, cid in named.items() if nm in fx}
            firm |= set(VO.g_speakers(P, prompt, ros_all))
            for cid in firm:
                if cid not in mentioned:
                    mentioned[cid] = next((c["name"] for c in ros_all if c["cid"] == cid), cid)
        for cid, nm in mentioned.items():
            if cid not in refs_cid:
                # 2026-12-02 升为硬问题：宙斯 EP01 G02 正文写着哈迪斯、亡灵军团，一张参考都没挂，
                # 原来只是告警，被当误报放过
                ns = where.get(cid) or []
                at = ("镜" + "、".join(f"{n:03d}" for n in ns[:8])) if ns else "正文"
                if firm is not None and cid not in firm:
                    warns.append(f"{at} 的镜头描写提到「{nm}」({cid})，这一组没挂它的参考")
                else:
                    fails.append(f"{at} 的主体有「{nm}」({cid})，这一组没挂它的参考")
        for cid in refs_cid:
            if cid not in mentioned:
                nm = next((a.get("name") for a in assets if (a.get("id") or "") == cid), cid)
                warns.append(f"挂了 {cid} {nm} 的参考，但正文{'' if is_g else '「主体：」'}没提到它")

        # 站位图：只挂像素审查 pass 的；没 pass 的只登记，不挡本组（用户定：fail 只登记、不自动重出）
        for code in (gp.get("blocking") or []):
            st, vv, nid = p4s.get(code, ("", "", ""))
            ok = st == "done" and vv == "pass" and nid
            why = "p4s·pass" if ok else ("未出图" if not st else f"p4s·{st}·{vv or '未审'}，不挂")
            items.append((f"站位图{code}", "站位图", "—", why, "预检" if ok else "不挂", ""))

        # 声音（群体角色免音色：v3 ③c-1，见 split_crowd）
        voices = []
        if style != "3d":
            ros = ros_all
            name_of = {c["cid"]: c["name"] for c in ros}
            need, crowd = split_crowd(ros, who_speaks(P, prompt, style, ros))
            for cid in need:
                v = (vd.get("voices") or {}).get(cid) or {}
                nm = name_of.get(cid, cid)
                if v.get("audio_node"):
                    voices.append(f"{nm}✓")
                else:
                    voices.append(f"{nm}✗")
                    fails.append(f"开口角色 {nm}({cid}) 没有音色样本")
            for cid in crowd:
                voices.append(f"{name_of.get(cid, cid)}·群体免音色")

        rows.append({"g": g, "dur": b.get("dur"), "shots": f"{gp['shots'][0]:03d}—{gp['shots'][1]:03d}",
                     "scene": gp.get("scene") or "", "beat": beat,
                     "items": items, "fails": fails, "warns": warns,
                     "voices": voices,
                     "n_ev": len(g_ev), "n_shots": len(g_shots),
                     "n_asset": len(gp.get("refs") or []),
                     "n_ok": sum(1 for it in items if it[4] == "预检" and not it[0].startswith("站位图"))})
    check_acks(P, ep, rows, shots)
    return rows, None


def write_preflight_cert(P, ep, rows):
    """全组无硬问题、告警全部有合格说明，才写预检凭据 _jobs/ep<xx>_preflight.json。
    --pass 要求这份凭据存在且输入哈希对得上。→ (ok, msg)"""
    bad = [r["g"] for r in rows if r["fails"]]   # 缺音色也算：--pass 本来就不放行缺音色，这里不开口子
    open_w = [r["g"] for r in rows if r.get("unacked")]
    if bad or open_w:
        # 这次没过的组，不许靠上一次的凭据继续放行（音色等不在输入哈希里的东西可能变了）
        pj = os.path.join(P, "_jobs", f"ep{ep:02d}_preflight.json")
        prev = jl(pj)
        if isinstance(prev, dict):
            prev["groups"] = sorted(set(prev.get("groups") or []) - {r["g"] for r in rows})
            prev["passed"] = bool(prev["groups"])
            io.open(pj, "w", encoding="utf-8").write(json.dumps(prev, ensure_ascii=False, indent=1))
        return False, (f"硬问题 {len(bad)} 组（{','.join(bad[:8])}）；未说明的告警 {len(open_w)} 组"
                       f"（{','.join(open_w[:8])}）")
    p = os.path.join(P, "_jobs", f"ep{ep:02d}_preflight.json")
    inputs = preflight_inputs(P, ep)
    gs = {r["g"] for r in rows}
    old = jl(p)
    # --only 分批预检：输入没变就累加组；输入变了旧的作废，只留这次的
    if isinstance(old, dict) and old.get("schema") == PREFLIGHT_SCHEMA and old.get("inputs") == inputs:
        gs |= set(old.get("groups") or [])
    io.open(p, "w", encoding="utf-8").write(json.dumps({
        "schema": PREFLIGHT_SCHEMA, "ep": ep, "passed": True,
        "groups": sorted(gs), "inputs": inputs}, ensure_ascii=False, indent=1))
    return True, p


def preflight_cert_ok(P, ep, only=None):
    """--pass 前置：预检凭据存在、覆盖本次要放行的组、输入没改过。→ (ok, why)"""
    p = os.path.join(P, "_jobs", f"ep{ep:02d}_preflight.json")
    d = jl(p)
    if not isinstance(d, dict) or d.get("schema") != PREFLIGHT_SCHEMA or not d.get("passed"):
        return False, f"没有预检凭据：先跑 video_gate.py --ep {ep} --pre，全过才会写 {os.path.basename(p)}"
    cur = preflight_inputs(P, ep)
    changed = [k for k, v in cur.items() if (d.get("inputs") or {}).get(k) != v]
    if changed:
        return False, f"预检之后 {'、'.join(changed)} 改过，凭据作废：重跑 --pre"
    have = {str(x).upper() for x in (d.get("groups") or [])}
    gj = jl(os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json"), {}) or {}
    want = {str(x.get("g")).upper() for x in gj.get("groups") or []}
    if only:
        want = {g for g in want if g in only} or set(only)
    miss = sorted(want - have)
    if miss:
        return False, f"预检凭据没覆盖 {','.join(miss)}：对这些组重跑 --pre"
    return True, ""


def render_pre(P, ep, rows):
    n_bad = sum(1 for r in rows if r["fails"])
    L = [f"# EP{ep:02d} 建节点前预检表", "",
         f"组数 {len(rows)}；可建 {len(rows) - n_bad}；有硬问题 {n_bad}", "",
         "> 这张表在建节点**之前**生成，不读画布。它查的是「该用谁」：状态属不属于这场戏、",
         "> 正文提到的人有没有挂、开口角色有没有声音。建完之后还要过 `video_gate --pass` 核实绑。",
         "> 场次按**逐镜独立证据**判（台词在剧本里的位置／主体状态号／只在一场出现的主体／scenes.json），",
         "> 不用 groups.json 自己的 beat。「逐镜核」列是有独立证据的镜数/组内镜数。", "",
         "## 总览", "",
         "| 组 | 时长 | 原镜 | 场次 | 逐镜核 | 资产 | 声音 | 结论 |",
         "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["fails"]:
            head = r["fails"][0]
            for kw, short in (("独立证据指向别的场次", "分组场次错"), ("没挂它的参考", "主体提到未挂"),
                              ("音色样本", "缺音色"), ("不含本组场次", "装造不属于本场次"),
                              ("不在资产总表", "状态号不存在")):
                if kw in head:
                    head = short
                    break
            concl = "✗ " + head[:14]
        elif r.get("unacked"):
            head = r["unacked"][0]
            for kw, short in (("合图文件还没拼", "合图未拼"), ("没挂它的参考", "正文提到未挂"),
                              ("但正文「主体：」没提到", "多挂了参考")):
                if kw in head:
                    head = short
                    break
            concl = "⚠ " + head[:14]
        elif r["warns"]:
            concl = "✓ 可建（告警已说明）"
        else:
            concl = "✓ 可建"
        v = "、".join(r["voices"]) or "—"
        L.append(f"| **{r['g']}** | {r.get('dur')}s | {r.get('shots')} | {r.get('scene')} | "
                 f"{r.get('n_ev', 0)}/{r.get('n_shots', 0)} | {r['n_ok']}/{r['n_asset']} | {v} | {concl} |")
    L.append("")
    L.append("## 逐组")
    L.append("")
    for r in rows:
        L.append(f"### {r['g']}｜{r.get('dur')}s｜原镜 {r.get('shots')}｜场次 {r.get('beat')}｜{r.get('scene')}")
        L.append("")
        L.append("| 状态 | 角色·装造 | 装造所属场次 | 将来连的图 | |")
        L.append("|---|---|---|---|---|")
        for sid, who, beat_cell, src, mark, _ in r["items"]:
            L.append(f"| {sid} | {who} | {beat_cell} | {src} | {mark} |")
        L.append("")
        L.append("**声音**：" + ("、".join(r["voices"]) if r["voices"] else "无开口角色 / 3d 走文本声线"))
        if r["fails"]:
            L.append("")
            L.append("**硬问题（建了也会被门禁拦住，先修）**")
            for f in r["fails"]:
                L.append(f"- {f}")
        if r.get("unacked"):
            L.append("")
            L.append("**告警（挡 --pass；要放行就在 ep%02d_preflight_ack.json 逐镜给原文证据，不收「误报」两字）**" % ep)
            for w in r["unacked"]:
                L.append(f"- {w}")
        if r.get("acked"):
            L.append("")
            L.append("**告警（已按逐镜证据说明放行）**")
            for w in r["acked"]:
                L.append(f"- {w}")
        L.append("")
    p = os.path.join(P, "_jobs", f"ep{ep:02d}_preflight.md")
    io.open(p, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return p


def node_images(data):
    return [x.get("nodeId") for x in ((data.get("params") or {}).get("imageList") or []) if x.get("nodeId")]


def node_audios(data):
    out = []
    for x in ((data.get("params") or {}).get("audioList") or []):
        if x.get("nodeId"):
            out.append(x["nodeId"])
    return out


TAIL_PH = re.compile(r"\{\{\s*(?:Mixed\s*\d+|G\d{2}|Node\s+[^}]+?)\s*\}\}")


def group_fp(g, prompt, image_ids, audio_ids):
    """放行指纹：同一组只要参考边、音色边、提示词有一处变动，指纹就变。

    只吃节点 id，不吃名字——合图被换成另一张（id 变了）会被发现；节点改名不影响指纹。
    2026-12-03：上一幕尾段的占位符按同一个记号归一。放行时算的是导演稿里的 `{{Mixed 1}}`，
    跑片时 run_videos 会把它换成 `{{Node <尾段id>}}` 并写回节点；两种写法说的是同一件事，
    不归一会让「接了尾段的组」在下一轮被判成提示词被改过。
    """
    h = hashlib.sha256()
    h.update(g.encode("utf-8"))
    h.update(b"\x00")
    h.update(TAIL_PH.sub("{{TAIL}}", prompt or "").encode("utf-8"))
    for k in sorted(image_ids or []):
        h.update(b"\x01" + k.encode("utf-8"))
    for k in sorted(audio_ids or []):
        h.update(b"\x02" + k.encode("utf-8"))
    return h.hexdigest()


def audit_ep(P, ep, only=None):
    gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
    vj = os.path.join(P, "_jobs", f"ep{ep:02d}_video.json")
    if not (os.path.isfile(gj) and os.path.isfile(md)):
        return None, f"缺输入：{md} 或 {gj}"
    if not os.path.isfile(vj):
        return None, f"缺 {vj}：节点还没建，先跑 build_video_nodes.py --ep {ep}"

    assets = (jl(os.path.join(P, "01_总表", "assets.json"), {}) or {}).get("assets") or []
    cfg = jl(os.path.join(P, "_config.json"), {}) or {}
    style = str(cfg.get("style") or "").strip()
    blocks = parse_director(md, ep, gj)
    amap, _ = asset_nodes(P)
    srefs = seg_refs(P, ep)
    jobs = {j.get("g"): j for j in (jl(vj, {}) or {}).get("jobs") or [] if isinstance(j, dict)}
    idx = jobs_index(P)
    canvas = canvas_names(P)
    sid_info = {s["sid"]: (a.get("name") or a.get("id") or "", s.get("label") or "")
                for a in assets for s in (a.get("states") or []) if s.get("sid")}
    bnodes = blocking_nodes(P, ep)

    vd = VO.load_voices(P)

    rows = []
    for b in blocks:
        g = b["g"]
        if only and g.upper() not in only:
            continue
        items, fails = [], []
        o = jobs.get(g) or {}
        node = o.get("node")
        want_sids = list(srefs.get(g) or [])
        want_nodes = {}
        for sid in want_sids:
            k = resolve_node(sid, assets, amap)
            want_nodes[sid] = k or ""
        want_ids = [k for k in want_nodes.values() if k]
        # 站位图：只有 p4s 像素审查 pass 的才该连；没 pass 的不该出现在节点上
        for code in (b.get("blocking") or []):
            k = bnodes.get(code)
            if k:
                want_ids.append(k)
                rec = idx.get(k) or {}
                ok = rec.get("kind") == "p4s" and rec.get("visual_verdict") == "pass"
                items.append((f"站位图{code}", "站位图", canvas.get(k) or rec.get("name") or k,
                              "p4s·pass" if ok else f"p4s·{rec.get('visual_verdict') or '未审'}", "✓" if ok else "✗"))
                if not ok:
                    fails.append(f"站位图{code} 不是审过 pass 的 p4s 图")
            else:
                items.append((f"站位图{code}", "站位图", "—", "没有 pass 的 p4s 图，不挂", "—"))

        # 1/2/3 资产：逐状态反查来源
        n_asset_ok = 0
        for sid in want_sids:
            k = want_nodes.get(sid)
            kind = sid[0]
            role, wear = sid_info.get(sid, ("", ""))
            who = f"{role}·{wear}" if wear else (role or "—")
            if not k:
                fails.append(f"{sid} 没有可用资产节点（{kind} 类）")
                items.append((sid, who, "缺", "—", "✗"))
                continue
            rec = idx.get(k) or {}
            nm = canvas.get(k) or rec.get("name") or k
            if kind == "C":
                out = str(rec.get("out") or "")
                ok = "资产合图" in out or "资产合图" in str(canvas.get(k) or rec.get("name") or "")
                eff = "资产合图" if ok else (out or "非合图")
                if not ok:
                    fails.append(f"{sid} 参考的是 {nm}（{eff}），不是资产合图")
            elif kind == "S":
                jid = str(rec.get("job_id") or "")
                phase = jid.split(":", 1)[0]
                verdict = rec.get("visual_verdict")
                # 2026-12-03：后续状态/补视角由 Seedream 5.5 以首状态为参考直接出 2K 终稿（p3b/p2b）；
                # 首状态仍是 Image 文生图，必须过 p3g 清理。两类都要求像素审查 pass。
                is_clean = (rec.get("kind") == "p3g" or phase == "p3g")
                is_sd_final = phase in ("p3b", "p2b") and rec.get("model") == "doubao-seedream-5-5"
                ok = (is_clean or is_sd_final) and verdict == "pass"
                if is_clean:
                    eff = f"p3g 清理终稿·{verdict or '未判定'}"
                elif is_sd_final:
                    eff = f"Seedream 终稿·{verdict or '未判定'}"
                else:
                    eff = rec.get("out") or "非 Seedream 终稿"
                if not ok:
                    fails.append(f"{sid} 场景参考不是 Seedream 终稿或未过 pass（{nm}，{eff}）")
            else:
                ok = bool(rec)
                eff = rec.get("out") or "道具节点"
                if not ok:
                    fails.append(f"{sid} 道具节点查不到来源记录（{nm}）")
            n_asset_ok += 1 if ok else 0
            items.append((sid, who, nm, eff, "✓" if ok else "✗"))

        # 4 声音：不走 voice_refs（它只认 voices.json 的 need 清单，没有清单时会认不出开口角色而静默放行）
        #    群体角色免音色（v3 ③c-1）：比丘众/舍卫城·众人这类只靠提示词，不算缺件
        got, miss, crowd = [], [], []
        ros_all = VO.chars(P)
        name_of = {c["cid"]: c["name"] for c in ros_all}
        if style != "3d":
            need, crowd = split_crowd(ros_all, who_speaks(P, b["prompt"], style, ros_all))
            for cid in need:
                aud = ((vd.get("voices") or {}).get(cid) or {}).get("audio_node")
                if aud:
                    got.append((cid, name_of.get(cid, cid), aud))
                else:
                    miss.append((cid, name_of.get(cid, cid), None))
            for cid, name2, _ in miss:
                fails.append(f"开口角色 {name2}({cid}) 没有音色样本")

        # 5/6/7 节点实际绑定
        data = read_node(P, node) if node else None
        # 指纹算的是**节点上真实那份提示词**，不是导演稿原文（2026-12-03）。
        # 李元袖 G 稿建节点时会把【参考】行换成「参考图1是…」的连边顺序表，节点提示词
        # 与导演稿本来就不逐字相同；拿导演稿算指纹会和 run_videos 永远对不上。
        # 放行之后谁改了节点提示词，算出来的指纹照样变——该拦的没少。
        node_prompt = ((data or {}).get("params") or {}).get("prompt") or ""
        if not node:
            fails.append("节点还没建")
        elif data is None:
            fails.append(f"读不到节点 {node}")
        else:
            act_img = node_images(data)
            act_aud = node_audios(data)
            if set(act_img) != set(want_ids):
                more = [x for x in act_img if x not in want_ids]
                less = [x for x in want_ids if x not in act_img]
                msg = f"节点图片边与应连不一致（多 {len(more)}、少 {len(less)}）"
                if more:
                    msg += "；多出来的：" + "、".join((idx.get(x, {}).get("name") or x)[:24] for x in more[:6])
                if less:
                    msg += "；缺的：" + "、".join((idx.get(x, {}).get("name") or x)[:24] for x in less[:6])
                fails.append(msg + "；跑 build_video_nodes.py --fix-refs")
            want_aud = [x["audio"] for x in (o.get("voices") or []) if x.get("audio")]
            if set(act_aud) != set(want_aud):
                fails.append(f"节点音频边与作业记录不一致（节点 {len(act_aud)} 条 / 作业 {len(want_aud)} 条）")
            for cid, name2, aud in got:
                if aud and aud not in act_aud:
                    fails.append(f"{name2}({cid}) 的音色样本没挂在节点上")
            if o.get("prompt") and data.get("params", {}).get("prompt") != o["prompt"]:
                fails.append("节点提示词与作业记录不一致（建节点后被改过）")
            if len(act_img) > IMAGE_MAX_REFS:
                fails.append(f"参考图 {len(act_img)} 张，超过模型上限 {IMAGE_MAX_REFS}")

        rows.append({"g": g, "node": node or "", "items": items, "fails": fails,
                     "voices": ([f"{n}({c})" for c, n, _ in got] + [f"{n}({c}) 缺" for c, n, _ in miss]
                                + [f"{name_of.get(c, c)}({c})·群体免音色" for c in crowd]),
                     "voice_detail": [(c, n, True) for c, n, _ in got] + [(c, n, False) for c, n, _ in miss],
                     "n_img": len(want_ids), "dur": b.get("dur"),
                     "shots": f"{b.get('a', 0):03d}—{b.get('b', 0):03d}",
                     "scene": b.get("scene", ""),
                     "n_asset": len(want_sids), "n_asset_ok": n_asset_ok,
                     "n_voice": len(got) + len(miss), "n_voice_ok": len(got),
                     "fp": group_fp(g, node_prompt or (o.get("prompt") or b.get("prompt")), want_ids,
                                    [x["audio"] for x in (o.get("voices") or []) if x.get("audio")])})
    return rows, None


def render(P, ep, rows):
    n_bad = sum(1 for r in rows if r["fails"])
    L = [f"# EP{ep:02d} 视频节点放行核对表", "",
         f"组数 {len(rows)}；通过 {len(rows) - n_bad}；不通过 {n_bad}", "",
         "## 总览", "",
         "| 组 | 时长 | 原镜 | 场景 | 资产 | 声音 | 结论 |",
         "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["fails"]:
            head = r["fails"][0]
            for kw, short in (("音色样本", "缺音色"), ("图片边", "参考边不对"),
                              ("不是资产合图", "参考不是合图"), ("Seedream 终稿", "场景终稿不合格"),
                              ("提示词", "提示词被改"), ("还没建", "未建节点")):
                if kw in head:
                    head = short
                    break
            concl = "✗ " + head[:16]
        else:
            concl = "✓ 放行"
        L.append(f"| **{r['g']}** | {r.get('dur')}s | {r.get('shots', '')} | {r.get('scene', '')} | "
                 f"{r['n_asset_ok']}/{r['n_asset']} | {r['n_voice_ok']}/{r['n_voice']} | {concl} |")
    L.append("")
    # 按角色汇总：修音色时按这张表一条一条补，不用在八组里来回找
    book = {}
    for r in rows:
        for cid, nm, ok in r.get("voice_detail") or []:
            e = book.setdefault(cid, {"name": nm, "ok": ok, "gs": []})
            e["ok"] = e["ok"] and ok
            e["gs"].append(r["g"])
    if book:
        L.append("## 按角色汇总（补音色看这里）")
        L.append("")
        L.append("| 角色 | 音色样本 | 开口组 | 组数 |")
        L.append("|---|---|---|---|")
        for cid in sorted(book, key=lambda c: (book[c]["ok"], c)):
            e = book[cid]
            L.append(f"| {e['name']}({cid}) | {'✓ 已绑定' if e['ok'] else '✗ 缺'} | "
                     f"{'、'.join(e['gs'])} | {len(e['gs'])} |")
        L.append("")
    L.append("## 逐组明细")
    L.append("")
    for r in rows:
        flag = "✗ 不通过" if r["fails"] else "✓ 通过"
        L.append(f"### {r['g']}｜{r.get('dur')}s｜原镜 {r.get('shots', '')}｜{r.get('scene')}　{flag}")
        L.append("")
        L.append("| 资产状态 | 角色·装造 | 节点 | 来源 | 判定 |")
        L.append("|---|---|---|---|---|")
        for sid, who, nm, eff, mark in r["items"]:
            L.append(f"| {sid} | {who} | {nm} | {eff} | {mark} |")
        L.append("")
        L.append("**声音**：" + ("、".join(r["voices"]) if r["voices"] else "无开口角色 / 3d 走文本声线"))
        if r["fails"]:
            L.append("")
            L.append("**不通过原因**")
            for f in r["fails"]:
                L.append(f"- {f}")
        L.append("")
    p = os.path.join(P, "_jobs", f"ep{ep:02d}_gate.md")
    io.open(p, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", required=True, help="1 / 1-3 / 1,3,5 / all")
    ap.add_argument("--only", default="", help="只审这些组号（G01,G02），给测试与小范围放行用")
    ap.add_argument("--pre", action="store_true",
                    help="建节点之前的只读预检：只查数据层，不读画布，出 _jobs/ep<xx>_preflight.md")
    ap.add_argument("--pass", dest="do_pass", action="store_true",
                    help="全过才写放行凭据 _jobs/ep<xx>_gate.json；有 FAIL 一律拒写")
    a = ap.parse_args()

    P = os.path.abspath(a.project)
    only = {x.strip().upper() for x in a.only.replace(",", " ").split() if x.strip()}
    eps = ep_list(a.ep, P)
    if not eps:
        sys.exit(f"--ep {a.ep} 没对上任何一集（找 06_分镜/EP<数字>.md）")

    total_bad = 0
    if a.pre:
        for ep in eps:
            rows, err = preflight_ep(P, ep, only)
            if err:
                print(f"✗ EP{ep:02d}：{err}")
                total_bad += 1
                continue
            print(f"\n===== EP{ep:02d} 建前预检（不读画布）=====")
            for r in rows:
                mark = "✗" if r["fails"] else ("⚠" if r.get("unacked") else "✓")
                print(f"  {mark} {r['g']}  {r.get('dur')}s  逐镜核 {r.get('n_ev', 0)}/{r.get('n_shots', 0)}  "
                      f"{r['n_ok']}/{r['n_asset']} 资产  " + ("、".join(r["voices"]) or "无开口"))
                for f in r["fails"]:
                    print(f"      ✗ {f}")
                for w in r.get("unacked") or []:
                    print(f"      ⚠ {w}")
                for w in r.get("acked") or []:
                    print(f"      · 已说明：{w}")
            md = render_pre(P, ep, rows)
            bad = sum(1 for r in rows if r["fails"] or r.get("unacked"))
            total_bad += bad
            ok, msg = write_preflight_cert(P, ep, rows)
            if ok:
                print(f"\n✓ 预检全过，写预检凭据 {msg}（--pass 要求它在、且输入没改过）")
            else:
                print(f"\n⛔ 预检未过，不写预检凭据：{msg}")
            print(f"表：{md}（预检只查「该用谁」；建完还要 video_gate --pass 核实绑）")
        return 1 if total_bad else 0

    for ep in eps:
        rows, err = audit_ep(P, ep, only)
        if err:
            print(f"✗ EP{ep:02d}：{err}")
            total_bad += 1
            continue
        print(f"\n===== EP{ep:02d} =====")
        for r in rows:
            mark = "✗" if r["fails"] else "✓"
            print(f"  {mark} {r['g']}  {r.get('dur')}s  {r['n_img']} 张图  "
                  + ("、".join(v for v in r["voices"]) or "无开口"))
            for f in r["fails"]:
                print(f"      · {f}")
        md = render(P, ep, rows)
        bad = sum(1 for r in rows if r["fails"])
        total_bad += bad
        if a.do_pass:
            pre_ok, pre_why = preflight_cert_ok(P, ep, only)
            if not pre_ok:
                # 2026-12-02：--pass 以前不看预检，测试会话预检报警没处理就放行了
                print(f"\n⛔ EP{ep:02d} {pre_why}；拒绝写放行凭据")
                total_bad += max(1, bad)
            elif bad:
                print(f"\n⛔ EP{ep:02d} 有 {bad} 组不通过，拒绝写放行凭据（表见 {md}）")
            else:
                gp = os.path.join(P, "_jobs", f"ep{ep:02d}_gate.json")
                io.open(gp, "w", encoding="utf-8").write(json.dumps({
                    "schema": GATE_SCHEMA, "ep": ep, "passed": True,
                    "groups": {r["g"]: {"fp": r["fp"], "node": r["node"]} for r in rows},
                }, ensure_ascii=False, indent=1))
                print(f"\n✓ EP{ep:02d} 全部通过，写放行凭据 {gp}")
        else:
            print(f"\n表：{md}（只审不写凭据；确认无误再加 --pass）")

    if total_bad:
        print(f"\n合计不通过 {total_bad} 组。修完重跑本脚本，全过再 --pass。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
