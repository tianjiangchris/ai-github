#!/usr/bin/env python3
"""集与集之间的接缝核对（v2.5，按链并行的兜底）。

为什么要有：79 集是并发写的，每集派工单都是「上一集分镜：无」，
skill 只能按剧本自锁入点（H07），看不到上一集实际怎么收的尾。
单集门禁全过，接缝处仍可能错：

  J1 状态跳变：上一集末尾林枫还是 C001-4 黑袍，下一集开头变成 C001-1，
     而总表没把 C001-1 排在下一集开头的场次（也不是闪回）。→ 换装/伤势/道具状态凭空跳。
  J2 场景断：剧本是同一地点接着演（「（接51-1）」或场次地点相同），
     两集首尾却挂了不同的场景资产。→ 一刀切出来换了房间。
  J3 台词越界：下一集开头又说了一遍上一集的台词（回放），
     或上一集结尾提前说了下一集的台词（偷用）。→ 剪起来重复或跳词。
  J4 在场人物（只提示）：同一地点接戏时，上一集末态在场的主要角色，
     下一集起始状态里一个字都没提。→ 人凭空消失；也可能是合理离场，交人看。

只读，不改任何文件。闪回场次（【闪回45-1】）里的状态视为排定。

用法：
  python -I seam_check.py --project "$P" --ep all        # 全剧 78 条接缝
  python -I seam_check.py --project "$P" --ep 50-52      # 只看 50→51、51→52
时机：全部分镜写完、`storyboard.py seal --ep all` 之前跑 J1/J3（只要导演稿）；
     分组（groups.json）出来后、⑤ 之前再跑一次，J2/J4 才有数据。
修法：J1/J3 ✗ 只重派**后一集**，派工单「上一集分镜」填前一集的 md 路径，其余集不动；
     J2 ✗ 是总表问题（同一地点拆成两个资产/状态挂错资产），改总表后 --rebind，分镜不动。
退出码：0 无 ✗；1 有 ✗；2 文件缺失
"""
import argparse, io, json, os, re, sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import group_storyboard as G  # noqa: E402

HEAD_K = 8          # 下一集开头看几镜
TAIL_K = 6          # 上一集结尾看几镜（台词越界用）
SUBJ = re.compile(r"^(.+?)[（(]([CPO]\d{3}[A-Z]?-\d+)[）)]$")
FLASH = re.compile(r"【闪回[（(]?(?:接)?(\d+-\d+)")
JOIN = re.compile(r"（接(\d+-\d+)）")
QUOTE = re.compile(r"[「“]([^」”]{4,})[」”]")


def norm(s):
    return re.sub(r"[\s，。！？、；：,.!?;:…—\-“”「」‘’'\"（）()]", "", s or "")


def ep_spec(spec, P):
    have = sorted(int(m.group(1)) for f in os.listdir(os.path.join(P, "06_分镜"))
                  for m in [re.match(r"^EP(\d+)\.md$", f)] if m)
    if spec == "all":
        return have
    out = set()
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out.update(range(int(a), int(b or a) + 1))
    return [e for e in have if e in out]


def script_info(P, ep):
    lines = G._ep_lines(P, ep)
    beats = G._beats_of(lines)
    text = "\n".join(lines)
    return {"beats": beats, "text": text, "norm": norm(text),
            "flash": set(FLASH.findall(text)), "join": set(JOIN.findall(text))}


def sids(shots, typ="CP"):
    """按镜头顺序 → [(镜号, 主编号, 状态号, 名字)]，只取主体行里写了状态号的。"""
    out = []
    for s in shots:
        for n in s["subjects"]:
            m = SUBJ.match(n)
            if m and m.group(2)[0] in typ:
                out.append((s["no"], m.group(2).rsplit("-", 1)[0], m.group(2), m.group(1)))
    return out


def quotes(shots):
    return [(s["no"], q) for s in shots for q in QUOTE.findall(
        "\n".join(l for l in s["text"].split("\n") if l.startswith(("声音", "台词"))))]


def groups(P, ep):
    f = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    return json.load(io.open(f, encoding="utf-8"))["groups"] if os.path.isfile(f) else None


def lyx_shots(P, ep, md, sid_of):
    """李元袖 G 组稿 → 与 G.parse 同形的逐镜列表。
    稿里没有「主体：名（状态号）」：状态号取 groups.json 本组 refs 里的角色/道具，且只算名字在这一镜
    （去掉引号里的台词后）出现过的；台词按「台词：「…」」一行一句放进 text，供 J3 用。
    没有 groups.json 时 subjects 为空（J1 无数据，J3 照查）。"""
    import liyuanxiu as LY
    doc = LY.parse(io.open(md, encoding="utf-8").read())
    refs = {g["g"]: list(g.get("refs") or []) for g in (groups(P, ep) or [])}
    out = []
    for g in doc["groups"]:
        for sh in g["shots"]:
            bare = re.sub(r"[\"“「『][^\"”」』]*[\"”」』]", "", sh["text"])
            subj = []
            for sid in refs.get(g["g"], []):
                if sid[0] not in "CPO" or sid not in sid_of:
                    continue
                a = sid_of[sid][0]
                if any(len(nm) >= 2 and nm in bare for nm in G.names(a)):
                    subj.append(f"{a['name']}（{sid}）")
            out.append({"no": sh["seq"], "subjects": subj,
                        "text": "\n".join(f"台词：「{d['text']}」" for d in sh["dialogue"])})
    return out


def shots_of(P, ep, md, sid_of):
    import liyuanxiu as LY
    if LY.is_liyuanxiu(io.open(md, encoding="utf-8").read()):
        return lyx_shots(P, ep, md, sid_of)
    return G.parse(md)


def check_pair(P, n, A, sid_of, chars, cache):
    errs, warns, info = [], [], []
    a_md = os.path.join(P, "06_分镜", f"EP{n:02d}.md")
    b_md = os.path.join(P, "06_分镜", f"EP{n + 1:02d}.md")
    sa, sb = shots_of(P, n, a_md, sid_of), shots_of(P, n + 1, b_md, sid_of)
    if not sa or not sb:
        return [f"EP{n:02d} 或 EP{n + 1:02d} 认不出镜头"], [], []
    ia = cache.setdefault(n, script_info(P, n))
    ib = cache.setdefault(n + 1, script_info(P, n + 1))
    a_last_beat = ia["beats"][-1] if ia["beats"] else None
    b_first_beat = ib["beats"][0] if ib["beats"] else None
    # 下一集开头这几镜可能涉及的场次：第一场、该段剧本里点名的闪回场次
    head_end = ib["beats"][1]["i"] if len(ib["beats"]) > 1 else None
    head_text = "\n".join(G._ep_lines(P, n + 1)[:head_end]) if head_end else ib["text"]
    ok_beats = ({b_first_beat["beat"]} if b_first_beat else set()) | set(FLASH.findall(head_text))

    # J1 状态跳变
    last = {}
    for no, main, sid, name in sids(sa):
        last[main] = (sid, no, name)
    seen = set()
    for no, main, sid, name in sids(sb[:HEAD_K]):
        if main in seen or main not in last:
            continue
        seen.add(main)
        old = last[main][0]
        if sid == old:
            continue
        st = sid_of.get(sid)
        beats = set((st[1].get("beats") or [])) if st else set()
        lab = lambda x: sid_of[x][1].get("label", "") if x in sid_of else "?"
        msg = (f"J1 {name} 上集镜{last[main][1]:03d} 是 {old}（{lab(old)}），本集镜{no:03d} 变成 {sid}（{lab(sid)}）")
        if beats & ok_beats:
            info.append(msg + f"：总表排在 {sorted(beats & ok_beats)}，正常换装/换状态")
        else:
            (warns if st and st[0].get("grade") == "C" else errs).append(
                msg + f"：总表没把 {sid} 排在本集开头场次 {sorted(ok_beats)}，也不是闪回")

    # J3 台词越界
    for no, q in quotes(sb[:HEAD_K]):
        k = norm(q)
        if len(k) >= 4 and k in ia["norm"] and k not in ib["norm"]:
            errs.append(f"J3 本集镜{no:03d}「{q}」是上一集剧本的台词，本集剧本里没有（回放）")
    for no, q in quotes(sa[-TAIL_K:]):
        k = norm(q)
        if len(k) >= 4 and k in ib["norm"] and k not in ia["norm"]:
            errs.append(f"J3 上集镜{no:03d}「{q}」是下一集剧本的台词（偷用下集）")

    # J2 / J4 同一地点接戏
    cont = False
    if a_last_beat and b_first_beat:
        cont = (a_last_beat["beat"] in ib["join"]
                or G._canon_place(a_last_beat["place"]) == G._canon_place(b_first_beat["place"]))
    ga, gb = groups(P, n), groups(P, n + 1)
    if cont and ga and gb:
        scn = lambda g: {sid_of[r][0]["name"] for r in g.get("refs") or [] if r.startswith("S") and r in sid_of}
        x, y = scn(ga[-1]), scn(gb[0])
        if x and y and not (x & y):
            # pinned=True：这里只是查「这两个场次有没有共用场地」，不是分组门禁；
            # 该集若已按镜声明 rooms，别让 beat_rooms 的冲突退出打断整轮接缝体检
            ra = {r["name"] for r in G.beat_rooms(A, a_last_beat["beat"], pinned=True)}
            rb = {r["name"] for r in G.beat_rooms(A, b_first_beat["beat"], pinned=True)}
            msg = (f"J2 剧本是同一地点接着演（{a_last_beat['beat']}→{b_first_beat['beat']}），"
                   f"上集末组挂「{'、'.join(sorted(x))}」，本集首组挂「{'、'.join(sorted(y))}」")
            if (y & ra) or (x & rb):
                # 同一处多房间场地，接缝处换了房间（38-2 客房 → 39-1 淋浴间）：可能是剧本本来就换了
                warns.append(msg + "；两间都属于这个场地，核对剧本是不是在这里换房间")
            else:
                errs.append(msg + "；两个场景资产互不相干——总表把同一地点拆成了两个资产，"
                            "或把场次状态挂错了资产（改总表，不改分镜）")
    if cont and ga and gb:
        # J4 人物在场：用 groups.json 的组参考（角色状态号），不再依赖已删除的纯净稿末态行
        def cast(g):
            return {sid_of[r][0]["name"] for r in g.get("refs") or [] if r.startswith("C") and r in sid_of}
        gone = cast(ga[-1]) - cast(gb[0])
        if gone:
            warns.append(f"J4 同一地点接戏，上集末组在场「{'、'.join(sorted(gone))}」，本集首组没挂（离场了还是漏了）")
    if not cont and a_last_beat and b_first_beat:
        info.append(f"换场 {a_last_beat['beat']} {a_last_beat['place']} → {b_first_beat['beat']} {b_first_beat['place']}")
    return errs, warns, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", default="all", help="all / 50-52 / 3,4,5（核对 N→N+1，N+1 也要在范围里）")
    ap.add_argument("-v", "--verbose", action="store_true", help="连正常换装、换场也列出来")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    eps = ep_spec(a.ep, P)
    if len(eps) < 2:
        print("至少要两集相邻的导演稿"); return 2
    A = G.index_assets(P)
    sid_of = {st["sid"]: (x, st) for x in A for st in x["states"]}
    chars = {n: x["name"] for x in A if x["type"] == "char" and x.get("grade") != "C"
             for n in G.names(x) if len(n) >= 2}
    cache, ne, nw, pairs, kinds = {}, 0, 0, 0, set()
    for n in eps:
        if n + 1 not in eps:
            continue
        pairs += 1
        errs, warns, info = check_pair(P, n, A, sid_of, chars, cache)
        if errs or warns or a.verbose:
            print(f"EP{n:02d}→EP{n + 1:02d}")
            for e in errs:
                print("  ✗ " + e)
            for w in warns:
                print("  ⚠ " + w)
            if a.verbose:
                for i in info:
                    print("  · " + i)
        ne += len(errs)
        nw += len(warns)
        kinds.update(e[:2] for e in errs)
    print(f"\n接缝 {pairs} 条；✗ {ne}；⚠ {nw}")
    if kinds & {"J1", "J3"}:
        print("J1/J3 修法：只重派 ✗ 所在接缝的后一集，派工单「上一集分镜」填前一集 md；其余集不动")
    if "J2" in kinds:
        print("J2 修法：改总表（合并同地点的两个场景资产，或把场次状态挂到对的资产上），"
              "再 group_storyboard.py --rebind 重挂这两集；分镜不动")
    return 1 if ne else 0


if __name__ == "__main__":
    sys.exit(main())
