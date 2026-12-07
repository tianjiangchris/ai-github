#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙套 / 群演 的轻资产通道（45 号文件 2.3 / 2.4）。

龙套：Lib Image 2.6 标准画质 2K 16:9 画报 → Seedream 5.5 2K 16:9 清理 → 只留清理版
群演：Lib Image 2.6 高画质 2K 21:9 群像 → Seedream 5.5 3K 21:9 清理 → 只留清理版

画报的提示词不抄人物小传，读 `01_总表/轻资产设计.json`：
  龙套一条设计（身份／体型／装造／配色／辨识点／姿态）；
  群演一份名单（统一服＋逐个成员，一人一条，写清年龄、身高、体型、脸型、发型、穿法、动作、朝向）。
没有设计条目的角色不出图——画报的价值就是这一步设计。

三段式：
  --phase poster   编/出原画报
  --phase clean    以原画报为参考出清理版（就是最终资产）
  --purge          清完把原画报节点从画布删掉，画布上只留清理版

用法：
  python -I -X utf8 build_light_jobs.py --project <剧目录> --phase poster [--only C010,C036] [--dry]
  python -I -X utf8 build_light_jobs.py --project <剧目录> --phase clean
  python -I -X utf8 build_light_jobs.py --project <剧目录> --purge
"""
import argparse, io, json, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")
CLEAN = ("去除噪点、无意义色块、鱼鳞感和斑纹。构图、人物、服装、配色、背景与光线一律保持参考图原样，"
         "不新增、不替换、不改色；画面干净，主体整块成形。")
MED3 = ("3D 超写实 CG，次世代 PBR 材质，次表面散射皮肤，成束的发片与发束结构，布料有真实的纤维、厚度与垂坠，"
        "电影级三维渲染，{aesthetic}")
TAIL3 = ("3D 超写实 CG，电影级角色设定，Korean Aesthetic，Unreal Engine 5 render，Octane render，次世代 PBR，"
         "面部结构清晰不简化，画面干净。不出现低模、卡通渲染、赛璐璐平涂、Q 版、手办感、玩具塑料感。")
# 2026-12-07 用户令：画风锚与全剧同一套，不因群演另起画风；人物差异靠名单与负面词解决。
MED3_CROWD = ("3D 超写实 CG 角色设定画报，次世代 PBR 材质，次表面散射皮肤，成束的发片与发束结构，布料有真实的纤维、"
              "厚度与垂坠，电影级三维渲染，韩式审美，横版21:9群像画报（高端时尚杂志式排版的群像设定表），"
              "浅灰白高级底色，柔边侧上方主光，轻微轮廓光，边缘一道细窄的环境补光。")
TAIL3_CROWD = ("3D 超写实 CG，电影级群像，Korean Aesthetic，Unreal Engine 5 render，Octane render，次世代 PBR，"
               "面部结构清晰不简化，画面干净。不出现低模、卡通渲染、赛璐璐平涂、Q 版、手办感、玩具塑料感、"
               "网红脸、男团女团脸、整容模板脸。")
NO_SCENE = ("\n画面里只有人物与浅灰白背景：身份描述里提到的地点、事件、天气、建筑、法阵、漩涡、烟雾、"
            "火焰、废墟一律不进画面，这些只是人物设定，不是场景。")
CROWD_TAIL = ("\n构图要求：不要所有人正脸并排站成一排；前后要有遮挡关系，靠近镜头的人只入画半身；"
              "有人侧身、有人回头、有人低头，朝向不一致。\n"
              "硬性要求：画面里的人数与上文名单完全一致，每人只出现一次；不出现两张相同的脸，"
              "不同款发型不重复，不要双胞胎感，不要所有人同一表情。")


def load(p):
    return json.load(io.open(p, encoding="utf-8"))


def load_design(P):
    fp = os.path.join(P, "01_总表", "轻资产设计.json")
    if not os.path.isfile(fp):
        return {}
    d = load(fp)
    return {k: v for k, v in d.items() if not k.startswith("_")}


def light_list(P, cid, sid=""):
    """龙套画报用的清单：与主角档同一份骨架（③④⑤⑦⑨⑪ + 线/题材/材质插槽）。

    优先读标准单文件 01_总表/设计/<sid>_清单.json（能过 assemble_poster 门禁、有原文卡与来源）；
    没建单文件的才回退到合集。
    """
    if sid:
        fp1 = os.path.join(P, "01_总表", "设计", sid + "_清单.json")
        if os.path.isfile(fp1):
            return load(fp1)
    fp = os.path.join(P, "01_总表", "设计", "轻资产清单.json")
    if not os.path.isfile(fp):
        return None
    return load(fp).get(cid)


def bio_of(script, name):
    """人物小传里的一行，取不到就返回空。"""
    for ln in script.splitlines():
        if ln.strip().startswith(name + "：") or ln.strip().startswith(name + ":"):
            return ln.strip()
    return ""


def _fallback_bio(script, name, st):
    """没有设计条目时的兜底：只取剧本事实句，不拿它当设计用。"""
    bio = bio_of(script, name) or st.get("source") or name
    bio = re.sub(r"^%s[：:]\s*" % re.escape(name), "", bio).strip()
    if bio.startswith("[推断]"):
        bio = bio[len("[推断]"):].split("｜依据")[0].split("|依据")[0].strip()
    return bio.replace("「", "").replace("」", "").rstrip("。 ")


def poster_prompt(asset, script, aesthetic, design=None, P=None, sid=None):
    """龙套 / 群演的画报提示词。

    龙套走设计定稿（装造＋配色＋辨识点＋姿态），不是把人物小传那半句话重画一遍。
    群演走名单制：逐个写清每个人的年龄、身高、体型、脸型、发型、穿法、手上动作、朝向。
    抽象地说「各不相同」模型不执行，只能一个人一个人写。
    """
    name, tier = asset["name"], asset.get("tier")
    st = asset["states"][0]
    d = design or {}

    if tier == "群演":
        members = d.get("members") or []
        if members:
            who = "\n".join("· " + x for x in members)
            head = (f"横版21:9 群像画报。画面里是一组「{name}」，共 {len(members)} 人，"
                    f"是同一类人，不是同一个人的多个分身。\n"
                    f"这群人的身份：{d.get('role') or name}。")
            wear = f"统一服装：{d.get('uniform')}；配色：{d.get('palette')}。"
            body = (head + "\n" + wear + "\n逐人设定（严格按此画，一人一次，不得合并、不得替换）：\n"
                    + who + "\n" + (f"共同点：{d['hook']}。\n" if d.get("hook") else "")
                    + (f"禁止：{d['avoid']}。\n" if d.get("avoid") else "") + CROWD_TAIL +
                    "\n浅灰白高级底色，柔边侧上方主光，轻微轮廓光；不设分格线、不设文字、不设色卡。" + NO_SCENE)
            return MED3_CROWD + "\n\n" + body + "\n" + TAIL3_CROWD
        else:
            body = (f"横版21:9 群像画报，画面里是一组「{name}」。"
                    f"{_fallback_bio(script, name, st)}。" + CROWD_TAIL +
                    "浅灰白高级底色，柔边侧上方主光，轻微轮廓光；不设分格线、不设文字、不设色卡。")
        return MED3.format(aesthetic=aesthetic) + "\n\n" + body + "\n" + TAIL3

    # 2026-12-07 用户令：龙套画报与主角档同一套骨架、同一画风锚、同一固定字段，
    # 只换画质参数。走 assemble_poster.assemble()，不再自写简化提示词。
    lst = light_list(P, asset["id"], sid or "") if P else None
    if lst:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import assemble_poster as AP
        if sid and os.path.isfile(AP.list_path(P, sid)):     # 标准清单：连负面词一起取，和主角档同一条路
            text, neg, errs = AP.poster(P, sid)
            if errs:
                print(f"  ⛔ {sid} 画报门禁不过：" + "；".join(errs))
                return ""
            return text + ("\n禁止：" + "，".join(neg) + "。" if neg else "")
        return AP.assemble(lst)

    if d:
        lines = [f"横版16:9 角色设定画报，主体是「{name}」。",
                 f"身份：{d.get('role')}。",
                 f"体型：{d['build']}。" if d.get("build") else "",
                 f"服装（按此定稿画，不要另做款式）：{d['outfit']}。",
                 f"配色：{d['palette']}。",
                 f"辨识点（必须画出来）：{d['hook']}。",
                 f"姿态：{d['pose']}。"]
        if d.get("avoid"):
            lines.append(f"禁止：{d['avoid']}。")
        # 版式：与主角档 40 号 ② 版式段同一句，一个字不改，只换角色名。
        lines.append("画报排版：左侧约三分之一为大幅半身肖像（正面或微侧，眼神有戏），肖像左上角压角色名"
                     f"「{name}」作大标题，标题之外不加任何文字；右侧三分之二为同一角色正面、侧面、背面三视图全身，"
                     "等距横排、脚底同线、整体放大；三视图是同一个姿态原地转身，侧面为标准 90 度正侧；"
                     "站姿为时装定妆照式，自然有张力；不设细节格、不设底部小图、不设色卡、不设分格线，留白克制；"
                     "浅灰白高级底色，柔边侧上方主光，轻微轮廓光。" + NO_SCENE)
        body = "\n".join(x for x in lines if x)
    else:
        body = (f"横版16:9 角色设定画报，主体是「{name}」。{_fallback_bio(script, name, st)}。" +
                "左侧约三分之一为半身肖像，右侧为同一角色的全身正面站姿（只画一个正面，不画侧面、背面，不并排多视图）；"
                "肖像左上角压角色名作大标题，标题之外不加任何文字；浅灰白高级底色，柔边侧上方主光，轻微轮廓光。")
    return MED3.format(aesthetic=aesthetic) + "\n\n" + body + "\n" + TAIL3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--phase", choices=["poster", "clean"], help="poster=原画报，clean=清理版")
    ap.add_argument("--only", default="")
    ap.add_argument("--dry", action="store_true", help="只打印，不落作业文件")
    ap.add_argument("--redo", action="store_true", help="已有同名作业时重建提示词并重置状态")
    ap.add_argument("--purge", action="store_true", help="清完删原画报节点")
    a = ap.parse_args()
    P = os.path.abspath(a.project)
    cfg = load(os.path.join(P, "_config.json"))
    doc = load(os.path.join(P, "01_总表", "assets.json"))
    script = io.open(os.path.join(P, "00_剧本.txt"), encoding="utf-8").read()
    design = load_design(P)
    look = cfg.get("look") or {}
    aesthetic = look.get("aesthetic") or "韩式审美"
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    targets = [x for x in doc["assets"]
               if x.get("type") == "char" and x.get("tier") in ("龙套", "群演")
               and (not only or any(s["sid"] in only or x["id"] in only for s in x["states"]))]
    jf = os.path.join(P, "_jobs", "light.json")
    if a.purge:
        d = load(jf) if os.path.isfile(jf) else {"jobs": []}
        proj = cfg["libtv_project"]
        import subprocess
        nodes = {n["id"]: n["name"] for n in json.loads(
            subprocess.run(["libtv", "node", "list", "-p", proj], capture_output=True, text=True,
                           encoding="utf-8").stdout)["nodes"]}
        n = 0
        for j in d["jobs"]:
            if j.get("phase") != "poster" or j.get("state") != "done":
                continue
            if j.get("node_id") not in nodes:
                j["state"] = "purged"
                continue
            if any(k.get("phase") == "clean" and k.get("sid") == j["sid"] and k.get("state") == "done"
                   for k in d["jobs"]):
                subprocess.run(["libtv", "node", "delete", j["node_id"], "-p", proj],
                               capture_output=True, text=True, encoding="utf-8")
                j["state"] = "purged"
                j["purged_note"] = "清理版已出，原画报按 45 号只留清理版一张的要求删除"
                n += 1
        json.dump(d, io.open(jf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"删除原画报节点 {n} 个")
        return
    jobs = []
    for x in targets:
        sid = x["states"][0]["sid"]
        crowd = x.get("tier") == "群演"
        if a.phase == "poster":
            d = design.get(x["id"])
            if not d:
                print(f"  ⛔ {x['id']} {x['name']}：01_总表/轻资产设计.json 里没有设计条目，不出图")
                continue
            body = poster_prompt(x, script, aesthetic, d, P, sid)
            jobs.append({
                "job_id": f"light:poster:{sid}", "phase": "poster",
                "name": f"{sid}·群像画报" if crowd else f"{sid}·画报",
                "sid": sid, "asset": x["name"], "type": "char", "model": "lib-image-2.6-s",
                "params": {"quality": "high" if crowd else "medium", "resolution": "2K",
                           "ratio": "21:9" if crowd else "16:9", "count": 1},
                "refs": [], "out": f"04_精修/_原画报_{sid}.png", "state": "pending", "prompt": body})
        else:
            d = load(jf) if os.path.isfile(jf) else {"jobs": []}
            ref = next((j.get("node_id") for j in d.get("jobs", [])
                        if j.get("phase") == "poster" and j.get("sid") == sid and j.get("state") == "done"), None)
            if not ref:
                print(f"  ⚠ {sid} 原画报还没出，跳过")
                continue
            jobs.append({
                "job_id": f"light:clean:{sid}", "phase": "clean",
                "name": f"{sid}·群像资产" if crowd else f"{sid}·画报资产",
                "sid": sid, "asset": x["name"], "type": "char", "model": "doubao-seedream-5-5",
                "params": {"quality": "3K" if crowd else "2K", "ratio": "21:9" if crowd else "16:9", "count": 1},
                "refs": [{"name": f"原画报:{sid}", "node_id": ref}],
                "out": f"04_精修/{sid}_{'群像资产' if crowd else '画报资产'}.png",
                "state": "pending", "prompt": CLEAN})
    if a.dry:
        for j in jobs:
            print(f"\n== {j['job_id']} [{j['model']} {j['params']}] ==\n{j['prompt']}")
        print(f"\n共 {len(jobs)} 条（dry，未落盘）")
        return
    d = load(jf) if os.path.isfile(jf) else {"schema": "manju-light/v1", "jobs": []}
    idx = {j["job_id"]: j for j in d["jobs"]}
    n_new = n_upd = 0
    for j in jobs:
        if j["job_id"] in idx:
            if a.redo:
                idx[j["job_id"]].update({k: j[k] for k in ("prompt", "params", "name", "out", "refs")})
                idx[j["job_id"]]["state"] = "pending"
                idx[j["job_id"]].pop("node_id", None)
                n_upd += 1
            continue
        d["jobs"].append(j)
        n_new += 1
    json.dump(d, io.open(jf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{os.path.relpath(jf, P)}：{a.phase} 新增 {n_new} 条，重置 {n_upd} 条（累计 {len(d['jobs'])}）")


if __name__ == "__main__":
    main()
