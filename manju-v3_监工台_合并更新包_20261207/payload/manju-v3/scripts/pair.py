#!/usr/bin/env python3
"""角色资产配对门禁：脸版本（F）× 装造（B）× 联合图（U）。

规则见 references/20_角色资产_脸与装造配对.md。唯一事实来源是 <项目>/01_总表/配对.json。

用法：
  python -I -X utf8 scripts/pair.py init  --project "$P"          # 从 assets.json 生成骨架（已有不覆盖）
  python -I -X utf8 scripts/pair.py check --project "$P"          # 门禁；exit 1 表示有 ✗
  python -I -X utf8 scripts/pair.py show  --project "$P" [--char C001]   # 打配对表
  python -I -X utf8 scripts/pair.py verify --project "$P" [--all]        # 产物形态：面部/三视图/合图 三件套

配对.json 结构：
{
 "chars": {
  "C001": {
   "faces": [{"id":"F01","label":"银灰短发·素净","trigger":"初始","states":["C001-1","C001-2"]}],
   "bodies":[{"id":"B01","label":"白色风衣","state":"C001-1","file":"04_精修/C001-1_三视图.png","prompt_state":"C001-1"}]
  }
 },
 "states": {
  "C001-1": {"face":"F01","body":"B01","union":null},
  "C001-2": {"face":"F01","body":"B02","union":"05_多状态/C001-2.png"},
  "C001-3": {"face":"F02","body":"B03","union":null,"full_change":true},
  "C001-4": {"face":"F02","body":"B04","union":null}
 }
}

完全换装（2026-12-06 用户令）：
  full_change=true 只给「服装整套换成另一个造型」的状态；湿身、脏、伤、换发型都不算。
  这种状态出新画报（p2x，参考＝首状态大头三视图，只锁脸）→ 新大头三视图（p3x，衣服发型取新画报、
  脸取首状态大头）＋全身三视图（p3x，参考＝新画报）。它必须开一版新的 F，且是该 F 的第一个状态。
  其余状态只用 Seedream 改状态（p3b），参考取「这套装造的基准」：最近一个完全换装状态，没有就是首状态；
  要回到更早的装造时在该行写 "base":"C001-1" 指定。
"""
import argparse
import io
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

# 会改变「脸/头发/头部配饰」的词：命中就必须有新的 F
FACE_TRIGGER = re.compile(
    r"受伤|伤口|血迹|流血|淤青|疤痕|疤|缠绷带|纱布|"
    r"发型|束发|披发|剪短|短发|长发|盘发|扎起|散开|烫|卷发|直发|湿发|半湿|"
    r"眼镜|单边镜|墨镜|单片|面纱|面具|口罩|"
    r"浓妆|病态妆|丧妆|舞台妆|花钿|刺青|纹面|"
    r"变老|变年轻|闪回|少年时期|童年")
# 只算装造与状态、不重出脸的词（写在这里是为了让报告能说明为什么没新增 F）
BODY_ONLY = re.compile(r"换装|新衣|礼服|裙装|外套|披风|浴巾|睡衣|制服|鞋|靴|choker|颈饰|耳饰|腰带|套袖")
# 完全换装的建议词（2026-12-06）：命中只给 init 一个建议，人工按「整套是不是另一个造型」确认。
# 湿身、脏、伤、换发型不算完全换装（用户原话），所以这里不放这些词。
FULL_CHANGE = re.compile(r"换装|换上|换了一身|一身新|新造型|整套|礼服|嫁衣|婚纱|喜服|朝服|官服|龙袍|凤袍|"
                         r"戎装|铠甲|盔甲|校服|制服|宫装|舞衣|夜行衣|囚服|泳装|泳衣|便装|常服|男装|女装")


def char_states(assets_doc):
    """{cid: [sid…]}，按 assets.json 的状态顺序。"""
    out = {}
    for a in assets_doc.get("assets", []):
        if a.get("type") == "char":
            out[a["id"]] = [s["sid"] for s in a.get("states", [])]
    return out


def base_of(pair_doc, order, sid):
    """这套装造的基准状态：行里写了 base 用 base；否则取它之前（含自己）最近的完全换装状态；都没有取首状态。
    order 是该角色的状态顺序列表。首状态与完全换装状态的基准就是它自己。"""
    rows = pair_doc.get("states", {})
    row = rows.get(sid) or {}
    if row.get("base"):
        return row["base"]
    if sid not in order:
        return sid
    i = order.index(sid)
    for s in reversed(order[:i + 1]):
        if (rows.get(s) or {}).get("full_change"):
            return s
    return order[0]


def jload(p):
    return json.load(io.open(p, encoding="utf-8"))


def jsave(p, d):
    tmp = p + ".tmp"
    json.dump(d, io.open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def paths(P):
    return (os.path.join(P, "01_总表", "配对.json"),
            os.path.join(P, "01_总表", "assets.json"))


LIGHT_TIERS = ("龙套", "群演")


def light_ids(assets):
    """45 号轻资产（龙套/群演）：只出清理画报/群像，不进配对表、不验三件套。"""
    return {a.get("id") for a in (assets or [])
            if a.get("type") == "char" and str(a.get("tier") or "").strip() in LIGHT_TIERS}


def init(P):
    pp, ap = paths(P)
    if os.path.isfile(pp):
        print(f"已存在，未覆盖：{pp}")
        return 0
    assets = jload(ap)["assets"]
    light = light_ids(assets)
    out = {"chars": {}, "states": {}}
    skipped = 0
    for a in assets:
        if a["type"] != "char":
            continue
        if a["id"] in light:
            skipped += 1
            continue
        cid = a["id"]
        faces, bodies, rows = [], [], {}
        fid, bid, seq = "F01", 1, 0
        for s in a["states"]:
            sid = s["sid"]
            seq += 1
            if seq == 1:
                faces.append({"id": fid, "label": s.get("label", "初始"), "trigger": "初始", "states": [sid]})
                bodies.append({"id": f"B{bid:02d}", "label": s.get("label", ""), "state": sid,
                               "file": f"04_精修/{sid}_三视图.png", "prompt_state": sid})
                rows[sid] = {"face": fid, "body": f"B{bid:02d}", "union": None}
                continue
            # 后续状态：先按关键词给一个建议，人工再改
            txt = (s.get("change") or "") + (s.get("label") or "")
            full = bool(FULL_CHANGE.search(txt))
            need_face = full or bool(FACE_TRIGGER.search(txt))
            if need_face:
                fid = f"F{len(faces) + 1:02d}"
                faces.append({"id": fid, "label": s.get("label", ""),
                              "trigger": "待确认（命中完全换装词）" if full else "待确认（命中脸变化词）",
                              "states": [sid]})
            else:
                faces[-1]["states"].append(sid)
            bid += 1
            bodies.append({"id": f"B{bid:02d}", "label": s.get("label", ""), "state": sid,
                           "file": f"04_精修/{sid}_三视图.png", "prompt_state": sid})
            rows[sid] = {"face": fid, "body": f"B{bid:02d}", "union": None}
            if full:
                # 建议值：整套换成另一个造型才算；湿身、脏、伤、换发型不算，人工核时改回 false
                rows[sid]["full_change"] = True
        out["chars"][cid] = {"name": a["name"], "faces": faces, "bodies": bodies}
        out["states"].update(rows)
    jsave(pp, out)
    fc = [k for k, v in out["states"].items() if v.get("full_change")]
    print(f"已生成骨架：{pp}\n下一步：按 20 号文件第二节逐条核 faces / bodies，再跑 check")
    if skipped:
        print(f"  跳过 45 号轻资产（龙套/群演）{skipped} 个：这两档只出清理画报/群像，不进配对表")
    if fc:
        print(f"  建议的完全换装状态（出新画报）：{'、'.join(fc)}——逐条确认是不是整套换成另一个造型；"
              "只是湿身、脏、伤、换发型的改回 false（只走 Seedream 改状态）")
    return 0


def check(P):
    pp, ap = paths(P)
    if not os.path.isfile(pp):
        print(f"  ✗ 缺配对表：{pp}（先跑 pair.py init）")
        return 1
    d = jload(pp)
    assets = {a["id"]: a for a in jload(ap)["assets"]}
    light = light_ids(list(assets.values()))
    errs, warns = [], []

    for cid, c in d.get("chars", {}).items():
        if cid in light:      # 45 号轻资产不进配对表；老配对表里残留也不验
            continue
        if cid not in assets:
            errs.append(f"{cid}：assets.json 里没有这个角色")
            continue
        face_ids = [f["id"] for f in c.get("faces", [])]
        body_ids = [b["id"] for b in c.get("bodies", [])]
        if not face_ids:
            errs.append(f"{cid}：没有脸版本")
        if not body_ids:
            errs.append(f"{cid}：没有装造")
        for x in face_ids + body_ids:
            if not re.fullmatch(r"[FB]\d{2}", x):
                errs.append(f"{cid}：版本号必须是 F01 / B01 这种两位数字：{x}")

    used_face, used_body = {}, {}
    for sid, row in d.get("states", {}).items():
        if sid.split("-")[0] in light:   # 45 号轻资产：老配对表残留行不验
            continue
        if row.get("no_costume"):     # 无装造状态（药浴、赤裸）：只出联合图 U，不编装造三视图
            if not row.get("union"):
                errs.append(f"{sid}：no_costume 却没标 union —— 无装造的状态只能出联合图 U")
            if not row.get("face"):
                errs.append(f"{sid}：缺 face")
            continue
        for k in ("face", "body"):
            if not row.get(k):
                errs.append(f"{sid}：缺 {k}")
        union = row.get("union")
        if union and not str(union).strip():
            errs.append(f"{sid}：union 写了空值")

    for cid, c in d.get("chars", {}).items():
        for f in c.get("faces", []):
            for sid in f.get("states", []):
                if sid in used_face:
                    errs.append(f"{sid}：同时挂在 {used_face[sid]} 与 {f['id']} 两个脸版本下")
                used_face[sid] = f["id"]
        for b in c.get("bodies", []):
            sid = b.get("state")
            if not sid:
                errs.append(f"{cid} {b['id']}：没有 state")
                continue
            if sid in used_body and not b.get("reuse_of"):
                errs.append(f"{sid}：同时挂着 {used_body[sid]} 与 {b['id']} 两套装造（复用请写 reuse_of）")
            used_body[sid] = b["id"]
            ps = b.get("prompt_state", sid)
            pf = os.path.join(P, "02_提示词", ps + ".md")
            if not os.path.isfile(pf):
                warns.append(f"{cid} {b['id']}：缺提示词 {ps}.md（装造图要靠它出）")
            else:
                t = io.open(pf, encoding="utf-8").read()
                # 首套装造要扛全部设计要素；后续装造只要求服装段与锁定句（色彩与体型沿用首套）
                has_garment = any(k in t for k in ("服装", "衣着", "裙装", "长裙", "外套", "袍", "制服", "浴巾"))
                need = (["色彩三色"] if b["id"] == "B01" else []) + ["连续性锁定句"]
                miss = [k for k in need if k not in t]
                # 无装造状态（赤身／药浴／魂魄）本来就没有服装，别拿「服装段」去冤枉它
                bare = b.get("no_costume") or (d.get("states", {}).get(sid) or {}).get("no_costume")
                if not has_garment and not bare:
                    miss.append("服装段")
                if miss:
                    warns.append(f"{cid} {b['id']}：提示词缺设计模块要素 {miss}，可能是没走设计模块")

    # 状态行的 face/body 必须存在于本角色清单
    for sid, row in d.get("states", {}).items():
        cid = sid.split("-")[0]
        c = d.get("chars", {}).get(cid)
        if not c:
            errs.append(f"{sid}：配对表里没有所属角色 {cid}")
            continue
        fids = {f["id"] for f in c.get("faces", [])}
        bids = {b["id"] for b in c.get("bodies", [])}
        if row.get("face") and row["face"] not in fids:
            errs.append(f"{sid}：face={row['face']} 不在 {cid} 的脸版本里（{sorted(fids)}）")
        if row.get("body") and not row.get("no_costume") and row["body"] not in bids:
            errs.append(f"{sid}：body={row['body']} 不在 {cid} 的装造里（{sorted(bids)}）")
        # 脸版本的分段必须与状态顺序一致：同一状态的 face 必须出现在该 F 的 states 里
        if row.get("face") and sid not in next((f["states"] for f in c["faces"] if f["id"] == row["face"]), []):
            errs.append(f"{sid}：配对表说用 {row['face']}，但 {row['face']} 的 states 里没有这个状态")

    # 完全换装（2026-12-06 用户令）：出新画报的状态，必须是一版新脸 F 的第一个状态
    order = char_states({"assets": list(assets.values())})
    for sid, row in d.get("states", {}).items():
        cid = sid.split("-")[0]
        seq = order.get(cid, [])
        c = d.get("chars", {}).get(cid) or {}
        if row.get("full_change"):
            if seq and sid == seq[0]:
                errs.append(f"{sid}：首状态本来就出画报，不要标 full_change")
                continue
            if row.get("no_costume"):
                errs.append(f"{sid}：full_change 与 no_costume 冲突——没有衣服谈不上换成另一个造型")
            f = next((f for f in c.get("faces", []) if f["id"] == row.get("face")), None)
            if f and f.get("states") and f["states"][0] != sid:
                errs.append(f"{sid}：完全换装要开一版新的脸 F（新画报→新大头三视图），"
                            f"现在挂在 {f['id']}（首个状态是 {f['states'][0]}）下")
            if row.get("union"):
                warns.append(f"{sid}：完全换装已经有新画报和新大头三视图，一般不需要联合图 U，确认后再留")
            if row.get("base") and row["base"] != sid:
                errs.append(f"{sid}：完全换装状态的基准就是它自己，不要写 base={row['base']}")
            if not os.path.isfile(os.path.join(P, "02_提示词", sid + ".md")):
                warns.append(f"{sid}：完全换装要出新画报，缺 02_提示词/{sid}.md（画报和两段式都靠它）")
        elif row.get("base"):
            b = row["base"]
            brow = d.get("states", {}).get(b) or {}
            if b not in seq:
                errs.append(f"{sid}：base={b} 不是 {cid} 的状态")
            elif sid in seq and seq.index(b) >= seq.index(sid):
                errs.append(f"{sid}：base={b} 必须是更早的状态")
            elif b != seq[0] and not brow.get("full_change"):
                errs.append(f"{sid}：base={b} 既不是首状态也不是完全换装状态，不能当装造基准")
            else:
                # 2026-12-06 22:50 加：手写的 base 若与「自动取前面最近的完全换装」不一致，必须告警。
                # 地府项目的七个状态就是手写 base=C001-1 覆盖了正确默认值（C001-5 黑袍），出成了白大褂。
                auto = base_of({**d, "states": {k: ({kk: vv for kk, vv in v.items() if kk != "base"}
                                                if k == sid else v) for k, v in d.get("states", {}).items()}},
                               seq, sid)
                if auto != b:
                    warns.append(f"{sid}：手写 base={b}，但按顺序推导应是 {auto}（前面最近的完全换装状态）——"
                                 "确认这个状态穿的到底是哪套装造，别把手写的基准当成默认")

    # 触发词：状态文本里提到脸/头发变化，却没有新的 F
    for sid, row in d.get("states", {}).items():
        a = next((x for x in assets.values() for s in x["states"] if s["sid"] == sid), None)
        if not a:
            continue
        st = next(s for s in a["states"] if s["sid"] == sid)
        txt = (st.get("change") or "") + " " + (st.get("label") or "") + " " + (st.get("source") or "")
        hit = {m.group(0) for m in FACE_TRIGGER.finditer(txt)}
        if hit:
            cid = a["id"]
            faces = d["chars"].get(cid, {}).get("faces", [])
            first_trigger = faces[0].get("trigger", "") if faces else ""
            if len(faces) <= 1 and "初始" not in str(first_trigger):
                errs.append(f"{sid}：文本命中脸变化词 {sorted(hit)}，但没有新增脸版本")
            elif len(faces) <= 1:
                warns.append(f"{sid}：文本命中脸变化词 {sorted(hit)}，目前仍用 {faces[0]['id']}；确认这是临时痕迹（进联合图）即可忽略")

    print(f"配对门禁：角色 {len(d.get('chars', {}))}，状态 {len(d.get('states', {}))}，"
          f"✗ {len(errs)} / ⚠ {len(warns)}")
    for e in errs:
        print("  ✗ " + e)
    for w in warns:
        print("  ⚠ " + w)
    return 1 if errs else 0


# ---------------------------------------------------------------- 产物形态（2026-11-30 用户令）
# 多状态产物必须是「面部 / 三视图 / 合图」三件套。05_多状态 里出现单张剧情图（尤其 16:9），
# 就是绕过了两段式——那种图不能当资产参考，钱等于白花。
def img_size(p):
    try:
        from PIL import Image
        with Image.open(p) as im:
            return im.size
    except Exception:  # noqa: BLE001
        pass
    try:
        import struct
        with open(p, "rb") as f:
            head = f.read(26)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", head[16:24])
            return w, h
    except Exception:  # noqa: BLE001
        pass
    return None


def verify(P, all_states=False):
    import glob
    pp, ap = paths(P)
    if not os.path.isfile(pp):
        print(f"  ✗ 缺配对表：{pp}（先跑 pair.py init）")
        return 1
    d = jload(pp)
    assets = jload(ap)["assets"]
    light = light_ids(assets)
    order = {s["sid"]: (a, i) for a in assets for i, s in enumerate(a["states"])}
    errs, warns, ok, skipped = [], [], 0, 0
    for sid, row in d.get("states", {}).items():
        if sid not in order:
            continue
        if sid.split("-")[0] in light:   # 45 号轻资产（龙套/群演）：不出三视图/合图，不验
            skipped += 1
            continue
        cid = sid.split("-")[0]
        c = d.get("chars", {}).get(cid, {})
        # 2026-12-06：面部取「这套装造的基准状态」——首状态或最近一个完全换装状态（它们各自出过大头三视图）。
        # 换发型、受伤这类非完全换装的新 F 只走 Seedream 改状态，没有自己的大头三视图。
        seq = [s["sid"] for s in order[sid][0]["states"]]
        f0 = base_of(d, seq, sid)
        face = os.path.join(P, "04_精修", f0 + "_面部.png")
        body = os.path.join(P, "04_精修", sid + "_三视图.png")
        stitch = os.path.join(P, "04_精修", sid + "_资产合图.png")
        # 2026-12-06：复用状态（reuse_of）不单独出图，按映射解析到实际有图的状态再查三件套。
        rid = sid
        try:
            from state_reuse import resolve_sid
            allst = {s["sid"]: (a, s) for a in assets for s in a["states"]}
            rid = resolve_sid(sid, allst) or sid
        except Exception:  # noqa: BLE001
            pass
        if rid != sid:
            body = os.path.join(P, "04_精修", rid + "_三视图.png")
            stitch = os.path.join(P, "04_精修", rid + "_资产合图.png")
        stu = sorted(glob.glob(os.path.join(P, "05_多状态", sid + "*.png")))
        no_cos = bool(row.get("no_costume"))
        try:
            import importlib, importlib.util
            spec = importlib.util.spec_from_file_location(
                "_bj_pair", os.path.join(os.path.dirname(os.path.abspath(__file__)), "build_jobs.py"))
            _bj = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(_bj)
            if _bj.is_nonhuman(P, sid):
                # 非人类状态（兽形/宠物）不出人物两段式，产物是 03_设定图 里的单张非人类资产图
                sheet = os.path.join(P, "03_设定图", sid + ".png")
                if os.path.isfile(sheet):
                    warns.append(f"{sid} 非人类状态：产物为单张资产图（03_设定图/{sid}.png），不适用三件套")
                else:
                    warns.append(f"{sid} 非人类状态还没有资产图（03_设定图/{sid}.png）")
                skipped += 1
                continue
        except Exception:  # noqa: BLE001
            pass
        if not all_states and not (os.path.isfile(face) or os.path.isfile(body)
                                  or os.path.isfile(stitch) or stu):
            skipped += 1
            continue
        if not os.path.isfile(face) and str((order.get(sid) or ({}, 0))[0].get("grade") or "").upper() == "C":
            # C 级群众包首状态是兽形时没有面部可沿用；三视图本身无头，合图缺脸按提醒处理
            warns.append(f"{sid} 群众包缺面部/合图（包内首状态是兽形，无脸可沿用）")
            ok += 1
            continue
        # 2026-12-07 用户令：变化只在脸/头发上的状态（head_only）不出发无头全身三视图，
        # 只出 21:9 头部三格，合图＝本状态头部三格 + 基准装造三视图。这类状态按两件套验收。
        head_only = bool(row.get("head_only"))
        miss = []
        if not os.path.isfile(face):
            miss.append("面部")
        if not no_cos and not head_only and not os.path.isfile(body):
            miss.append("三视图")
        if not no_cos and not os.path.isfile(stitch):
            miss.append("合图")
        bad_here = []
        if miss:
            want = "头部三格/合图 两件套（head_only）" if head_only else "面部/三视图/合图 三件套"
            bad_here.append(f"{sid} 缺件 {miss}：多状态产物必须是 {want}")
        for p in stu:
            size = img_size(p)
            rel = os.path.relpath(p, P)
            if not row.get("union"):
                r = (f"{size[0]}×{size[1]}" if size else "尺寸读不出")
                bad_here.append(f"{rel}（{r}）配对表没标 union：这是剧情单图，绕过了两段式。"
                                "换装状态只出 04_精修 的三视图＋合图；湿发/伤妆/展翼这类头身同变才在配对表标 union 出 U")
            else:
                size = size or (0, 0)
                if size[1] and abs(size[0] / float(size[1]) - 16 / 9.0) > 0.12:
                    warns.append(f"{rel} 是 {size[0]}×{size[1]}，U 应是 16:9 单人全身；"
                                 "4:3 的无头图属于装造三视图，应落在 04_精修/<sid>_三视图.png")
        errs += bad_here
        ok += 0 if bad_here else 1

    print(f"产物形态（{len(d.get('states', {}))} 个状态，跳过未开工 {skipped}）："
          f"三件套齐 {ok}，✗ {len(errs)} / ⚠ {len(warns)}")
    for e in errs:
        print("  ✗ " + e)
    for w in warns:
        print("  ⚠ " + w)
    return 1 if errs else 0


def show(P, char=None):
    pp, _ = paths(P)
    d = jload(pp)
    for cid, c in d.get("chars", {}).items():
        if char and cid != char:
            continue
        print(f"\n{cid} {c.get('name', '')}")
        print("  脸版本：")
        for f in c.get("faces", []):
            print(f"    {f['id']}  {f.get('label', '')}  [{f.get('trigger', '')}]  {','.join(f.get('states', []))}")
        print("  装造：")
        for b in c.get("bodies", []):
            print(f"    {b['id']}  {b.get('label', '')}  state={b.get('state')}  file={b.get('file') or '未出'}")
        print("  状态配对：")
        seq = [s for s in d.get("states", {}) if s.split("-")[0] == cid]
        try:
            seq = char_states(jload(paths(P)[1])).get(cid) or seq
        except Exception:  # noqa: BLE001
            pass
        for sid, row in d.get("states", {}).items():
            if sid.split("-")[0] == cid:
                u = row.get("union") or "—"
                if sid == seq[0]:
                    route = "首状态：画报＋大头＋全身"
                elif row.get("full_change"):
                    route = "完全换装：新画报＋新大头＋全身"
                else:
                    route = f"Seedream 改状态（基准 {base_of(d, seq, sid)}）"
                print(f"    {sid}  →  {row.get('face')} + {row.get('body')}   联合图 {u}   {route}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "check", "show", "verify"])
    ap.add_argument("--project", required=True)
    ap.add_argument("--char", default="")
    ap.add_argument("--all", dest="all_states", action="store_true",
                    help="verify：连一个文件都没有的状态也验（默认跳过未开工状态）")
    a = ap.parse_args()
    if a.cmd == "init":
        return init(a.project)
    if a.cmd == "check":
        return check(a.project)
    if a.cmd == "verify":
        return verify(a.project, a.all_states)
    return show(a.project, a.char or None)


if __name__ == "__main__":
    sys.exit(main())
