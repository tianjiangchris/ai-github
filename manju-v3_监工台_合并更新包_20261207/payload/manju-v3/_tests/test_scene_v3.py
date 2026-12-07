# -*- coding: utf-8 -*-
"""场景资产 v3 回归测试：拼版/轴测的几何事实、提示词编译、门禁用例。

用法：python -X utf8 _tests/test_scene_v3.py
改过 space.py / 07 的槽位以后跑一次，三段都该通过。
"""
import os
import re
import sys
import io

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import build_jobs as B          # noqa: E402
import space                    # noqa: E402

D = {
 "schema": "manju-space/v2", "id": "S002", "name": "迟府大殿",
 "beats": ["1-2"], "size": {"w": 18, "d": 26}, "tier": "frequent",
 "sources": ["剧本原句"],
 "fixed": [
  {"id": "door_s", "name": "正门（双扇，南）", "kind": "door", "wall": "S", "at": 9, "width": 4},
  {"id": "dais", "name": "主位高台", "kind": "platform", "rect": [4, 20.5, 10, 4.5]},
  {"id": "screen", "name": "屏风", "kind": "screen", "line": [[5.5, 24.3], [12.5, 24.3]]},
  {"id": "main_table", "name": "主案", "kind": "table", "rect": [7, 22, 4, 1]},
  {"id": "col_w1", "name": "朱漆立柱", "kind": "column", "at": [2.4, 18.2]},
  {"id": "lamp_w1", "name": "高脚烛台", "kind": "light", "at": [3.15, 18.2]},
  {"id": "drape_w", "name": "赤色帷幔", "kind": "drape", "line": [[1.7, 4], [1.7, 18.2]]}
 ],
 "states": {"S002-1": {"note": "宴饮鼎盛",
   "light": {"line": "暖金烛光，主光来自两侧烛台，无日光，烟气微浮",
    "sources": [{"role": "key", "temp": "warm", "hard": False, "from": "lamp_*"},
                {"role": "rim", "temp": "cold", "hard": False, "from": "door_s"}]}}},
 "views": {
  "front": {"at": [9, 1.2], "look": [9, 22]},
  "back": {"at": [9, 19.6], "look": [9, 0]},
  "left": {"at": [0.8, 13], "look": [17.2, 13]},
  "right": {"at": [17.2, 13], "look": [0.8, 13]},
  "detail": {"focus": ["main_table", "screen"]},
  "sheet": {"cells": ["front", "left", "right"], "anchor": ["screen", "main_table"]},
  "axon": {"from": "front", "elev": 45, "scale_ref": "人形剪影"}
 }
}

print("=" * 8, "1. 几何事实")
for v in ("sheet", "axon"):
    f = space.view_facts(D, "S002-1", v)
    warn = f.get("_warn")
    print(f"  {v}: {'⚠ ' + warn if warn else '无告警'}")
    if v == "sheet":
        print("    cells 行数 =", len(f["cells"].splitlines()))
        print("    anchor_all =", f["anchor_all"])

print("=" * 8, "1b. 排布与画布比例随成片画幅")
for asp in ("9:16", "16:9"):
    f = space.view_facts(D, "S002-1", "sheet", vertical=(asp == "16:9"))
    print(f"  成片 {asp} → 画布 {B.sheet_canvas_ratio(asp)}｜{f['layout']}")

print("=" * 8, "2. 提示词编译（槽位无残留）")
ok = True
for view, sec, vert in (("sheet", "拼版", False), ("sheet", "拼版（16:9 成片）", True), ("axon", "轴测", False)):
    slots = {"style": B.scene_tpl("画风（real）"), "palette": "朱红、暗金、墨青"}
    slots.update(space.view_facts(D, "S002-1", view, vertical=vert))
    out = B.fill(B.scene_tpl("拼版" if view == "sheet" else "轴测"), slots)
    left = sorted(set(re.findall(r"\{(\w+)\}", out)))
    print(f"  {sec}: {'残留 ' + str(left) if left else '无残留'}（{len(out)} 字）")
    ok = ok and not left

print("=" * 8, "2b. 首状态防脏段与 Seedream 直出（2026-12-03）")
FRONT = B.scene_tpl("正面")
CLEAN_WORDS = ["画面洁净", "噪点", "色块", "斑驳", "色阶"]
hit_clean = [w for w in CLEAN_WORDS if w in FRONT]
print(f"  正面防脏词：{'、'.join(hit_clean)}（{len(hit_clean)}/{len(CLEAN_WORDS)}）")
ok &= len(hit_clean) == len(CLEAN_WORDS)
for sec in ("后续状态", "单机位补视角", "斜俯"):
    txt = B.scene_tpl(sec)
    good = "干净成图" in txt
    ok &= good
    print(f"  {'✓' if good else '✗ 不符预期'} {sec}模板带洁净约束")
slots = {"style": B.scene_tpl("画风（3d）"), "legend": "主案", "cam": "南端中轴，视线朝北",
         "light_line": "暖金烛光", "light": "主光在画左"}
front_out = B.fill(FRONT, slots) + "\n\n" + "关键视觉特征：墙面为朱红漆。"
left_over = sorted(set(re.findall(r"\{(\w+)\}", front_out)))
print(f"  正面填充：{'残留 ' + str(left_over) if left_over else '无残留'}；防脏段仍在={'画面洁净' in front_out}")
ok &= not left_over and "画面洁净" in front_out
# 口径锚点：后续状态与补充视角必须编译成 Seedream 直出（防止改回 Lib Image + p3g 两道）
_src = io.open(os.path.join(os.path.dirname(HERE), "scripts", "build_jobs.py"), encoding="utf-8").read()
for frag, label in (('add("p3b", s, x, SD_SCENE', "p3b 后续状态"),
                    ('add("p2b", s, x, SD_SCENE', "p2b 补充机位"),
                    ('split(":", 1)[0] == "p2"', "p3g 收首状态"),
                    ('j.get("model") != "doubao-seedream-5-5"', "p3g 不收 Seedream 直出稿")):
    good = frag in _src
    ok &= good
    print(f"  {'✓' if good else '✗ 不符预期'} {label}编译口径")

print("=" * 8, "3. 门禁用例")
A = {"id": "S002", "name": "迟府大殿", "type": "scene",
     "states": [{"sid": "S002-1", "beats": ["1-2"]}]}
BASE = {k: v for k, v in D["views"].items() if k not in ("sheet", "axon")}   # 用例里再逐个加
CASES = {
    "缺 sheet 和 axon": {},
    "sheet 用了 back": {"sheet": {"cells": ["front", "back", "left"], "anchor": "screen"}},
    "第一格不是 front": {"sheet": {"cells": ["left", "front", "right"], "anchor": "screen"},
                        "axon": {"from": "front", "elev": 45}},
    "锚物相邻格不闭合": {"sheet": {"cells": ["front", "left", "right"], "anchor": "door_s"},
                        "axon": {"from": "front", "elev": 45}},
    "全部合格": {"sheet": {"cells": ["front", "left", "right"], "anchor": ["screen", "main_table"]},
                 "axon": {"from": "front", "elev": 45}},
    "轴测俯角越界": {"sheet": {"cells": ["front", "left", "right"], "anchor": ["screen", "main_table"]},
                     "axon": {"from": "front", "elev": 80}},
    "走廊声明跳过拼版": {"sheet": {"skip": "走廊只有 4.2 米宽，左右机位看不到内容"},
                        "axon": {"from": "front", "elev": 45}},
}
for name, extra in CASES.items():
    d = dict(D, views=dict(BASE, **extra))
    e, w = space.check_one(os.path.dirname(HERE), A, d, "", {"S002-1"})
    hit = [x for x in e if "sheet" in x or "axon" in x]
    hw = [x for x in w if "拼版跳过" in x]
    print(f"  {name}: {'；'.join(hit) if hit else '通过'}" + (f"  ⚠{'；'.join(hw)}" if hw else ""))

# ---------- 4. 机位门禁（2026-11-25）：套房卧室反打看不到浴缸，要在出图前拦下 ----------
print("=" * 8, "4. 机位门禁（套房：卧室 / 卫生间隔墙）")
SUITE = {
 "size": {"w": 10, "d": 8},
 "fixed": [
  {"id": "part_bath_n", "name": "卫生间北墙（西段）", "kind": "screen", "line": [[5.4, 2.2], [7.0, 2.2]]},
  {"id": "part_bath_n2", "name": "卫生间北墙（东段）", "kind": "screen", "line": [[7.9, 2.2], [10.0, 2.2]]},
  {"id": "bath_door", "name": "卫生间门（关着）", "kind": "block", "rect": [7.0, 2.16, 0.9, 0.08], "occludes": True},
  {"id": "bathtub", "name": "浴缸", "kind": "pool", "rect": [6.2, 0.0, 2.2, 0.75]},
  {"id": "bed", "name": "大床", "kind": "table", "rect": [6.0, 5.8, 1.8, 2.0]},
  {"id": "wardrobe", "name": "嵌入式衣柜", "kind": "block", "rect": [8.6, 7.0, 1.3, 0.85]},
 ],
}
cam_back = {"at": [6.9, 5.4], "look": [6.9, 2.0], "why": "EP01-G03 裴鹤年回头看浴室门"}
cam_front = {"at": [7.0, 2.8], "look": [7.0, 8.0], "why": "EP01-G01 床与衣柜"}
CAM_CASES = [
    ("卧室反打点名浴缸（被隔墙和关着的门挡）", cam_back, ["bathtub"], True),
    ("卧室正打点名床和衣柜", cam_front, ["bed", "wardrobe"], False),
    ("机位站到房间外", {"at": [7.0, -0.5], "look": [7.0, 8.0], "why": "x"}, [], True),
    ("缺 why", {"at": [7.0, 2.8], "look": [7.0, 8.0]}, [], True),
    ("机位贴着床（2.5 米内被挡）", {"at": [6.9, 5.0], "look": [6.9, 8.0], "why": "x"}, [], True),
]
for name, cam, need, expect_err in CAM_CASES:
    e = space._cam_errs(SUITE, SUITE["fixed"], cam, need, "T")
    good = bool(e) == expect_err
    ok &= good
    print(f"  {'✓' if good else '✗ 不符预期'} {name}: {'；'.join(e) if e else '通过'}")

# ---------- 5. scene_coverage.json 门禁：与分境段头【参考】对账 ----------
print("=" * 8, "5. coverage 对账")
import json, shutil, tempfile   # noqa: E402
T = tempfile.mkdtemp(prefix="cov_")
try:
    os.makedirs(os.path.join(T, "01_总表", "空间档案"))
    os.makedirs(os.path.join(T, "06_分镜"))
    json.dump({"assets": [{"id": "S001", "name": "酒店房间", "type": "scene",
                           "states": [{"sid": "S001-1", "beats": ["1-1"]}, {"sid": "S001-2", "beats": ["8-2"]}]},
                          {"id": "S001B", "name": "酒店套房浴室", "type": "scene",
                           "states": [{"sid": "S001B-1", "beats": ["1-1"]}]}]},
              open(os.path.join(T, "01_总表", "assets.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(dict(SUITE, id="S001"), open(space.arch_path(T, "S001"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"id": "S001B", "size": {"w": 4.6, "d": 2.2},
               "fixed": [{"id": "door_n", "name": "浴室门", "kind": "door", "wall": "N", "at": 2.05, "width": 0.9},
                         {"id": "bathtub", "name": "浴缸", "kind": "pool", "rect": [0.8, 0.0, 2.2, 0.75]}]},
              open(space.arch_path(T, "S001B"), "w", encoding="utf-8"), ensure_ascii=False)
    io_sb = ("## 段01｜1-1·卧室｜24s｜镜001–004\n【参考】C001-1、S001-1\n\n"
             "## 段02｜1-1·浴室｜22s｜镜005–008\n【参考】C002-1、S001B-1\n")
    open(os.path.join(T, "06_分镜", "EP01.md"), "w", encoding="utf-8").write(io_sb)
    open(os.path.join(T, "06_分镜", "EP01_纯净.md"), "w", encoding="utf-8").write("不该被读到 S001-2")
    good_cov = {"schema": space.COV_SCHEMA, "scenes": [
        {"sid": "S001", "states": [{"state": "S001-1", "used_by": ["EP01-G01"],
                                    "primary_view": dict(cam_front, view="front", must_see=["bed"]),
                                    "supplemental_views": [], "axon_diagnostic": False}]},
        {"sid": "S001B", "states": [{"state": "S001B-1", "used_by": ["EP01-G02"],
                                     "primary_view": {"view": "front", "at": [2.05, 2.0], "look": [1.9, 0.3],
                                                      "why": "EP01-G02 门口看浴缸跪位", "must_see": ["bathtub"]}}]}]}
    extra_g = json.loads(json.dumps(good_cov))
    extra_g["scenes"][0]["states"][0]["used_by"].append("EP01-G05")
    back_bad = json.loads(json.dumps(good_cov))
    back_bad["scenes"][0]["states"][0]["primary_view"] = dict(cam_back, view="back", must_see=["bathtub"])
    sup_bad = json.loads(json.dumps(good_cov))
    sup_bad["scenes"][0]["states"][0]["supplemental_views"] = [dict(cam_back, view="back")]
    COV_CASES = [
        ("合格", good_cov, False),
        ("漏了 S001B（段头引用了）", dict(good_cov, scenes=good_cov["scenes"][:1]), True),
        ("used_by 写了段头没引用的组", extra_g, True),
        ("基准机位改成卧室反打看浴缸", back_bad, True),
        ("补充视角没写 used_by", sup_bad, True),
    ]
    f = os.path.join(T, space.COV_FILE)
    for name, cov, expect_err in COV_CASES:
        json.dump(cov, open(f, "w", encoding="utf-8"), ensure_ascii=False)
        e, w, n = space.check_coverage(T)
        good = bool(e) == expect_err
        ok &= good
        print(f"  {'✓' if good else '✗ 不符预期'} {name}: {'；'.join(e) if e else '通过'}")
    # 分境还没出就汇总 coverage：必须拦，不能因为没东西对账就放行
    os.remove(os.path.join(T, "06_分镜", "EP01.md"))
    json.dump(good_cov, open(f, "w", encoding="utf-8"), ensure_ascii=False)
    e, w, n = space.check_coverage(T)
    good = any("06_分镜" in x for x in e)
    ok &= good
    print(f"  {'✓' if good else '✗ 不符预期'} 没有原版分镜: {'；'.join(e) if e else '通过'}")
finally:
    shutil.rmtree(T, ignore_errors=True)

# ---------- 6. 补充视角提示词里的几何事实 ----------
print("=" * 8, "6. 画框事实")
bath = dict(SUITE, fixed=SUITE["fixed"] + [
    {"id": "lamp_c", "name": "吸顶灯", "kind": "light", "at": [7.0, 4.0]},
    {"id": "lamp_f", "name": "落地灯", "kind": "light", "at": [7.0, 4.0]}])
txt = space.walls_text(SUITE, SUITE["fixed"], cam_back)
FACT_CASES = [
    ("卧室反打：浴缸整件被隔墙挡住，不写进画框", "浴缸" not in txt),
    ("床头抵墙的床归地面，不写「贴墙立着」",
     "大床贴墙" not in space.walls_text(SUITE, SUITE["fixed"], cam_front)),
    ("吸顶灯不挡镜头", "吸顶灯" not in space.blocked(bath, bath["fixed"], cam_front)),
    ("落地灯挡镜头", "落地灯" in space.blocked(bath, bath["fixed"], cam_front)),
]
for name, good in FACT_CASES:
    ok &= good
    print(f"  {'✓' if good else '✗ 不符预期'} {name}")

# ---------- 7. p3g 单源编译、识别与验收后视频接入 ----------
print("=" * 8, "7. p3g / Seedream 终稿与视频接入")
import build_video_nodes as BV  # noqa: E402

# 构建一个仅含已完成场景源作业的临时项目；追加轴测、列表 JSON 与旧 source node 用于排除测试。
T2 = tempfile.mkdtemp(prefix="p3g_")
try:
    os.makedirs(os.path.join(T2, "_jobs"))
    os.makedirs(os.path.join(T2, "01_总表"))
    os.makedirs(os.path.join(T2, "02_提示词"))
    cfg = {"title": "临时场景", "style": "3d", "models": {
        "t2i": {"model": "lib-image-2.5-s", "params": {"quality": "medium", "resolution": "2K", "ratio": "16:9", "count": 1}},
        "refine": {"model": "doubao-seedream-5-0-pro", "params": {"quality": "2K", "ratio": "16:9", "count": 1}}},
        "trial": {"sids": ["S001-1"]}}
    json.dump(cfg, open(os.path.join(T2, "_config.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"assets": [{"id": "S001", "name": "室内", "type": "scene", "states": [{"sid": "S001-1"}]}]},
              open(os.path.join(T2, "01_总表", "assets.json"), "w", encoding="utf-8"), ensure_ascii=False)
    src = {"schema": "manju-mcp-jobs/v1", "kind": "trial_p2", "jobs": [
        {"job_id": "p2:S001-1", "sid": "S001-1", "asset": "室内", "type": "scene", "state": "done",
         "node_id": "img-source", "out": "03_设定图/S001-1_基准.png"},
        {"job_id": "p2b:S001-1:right", "sid": "S001-1", "asset": "室内", "type": "scene", "state": "done",
         "model": "lib-image-2.5-s", "node_id": "img-right", "view": "right", "out": "03_设定图/S001-1_右侧.png"},
        {"job_id": "p2f:S001-1", "sid": "S001-1", "asset": "诊断图", "type": "scene", "state": "done",
         "node_id": "axon-source", "view": "axon"}]}
    for _j in src["jobs"]:      # 场景记录必须带 build_jobs 的戳，否则视频端不认（2026-11-27 加的门禁）
        _j["compiled_by"] = "build_jobs"
    json.dump(src, open(os.path.join(T2, "_jobs", "trial_p2.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump([{"jobs": "not an object"}], open(os.path.join(T2, "_jobs", "bad.json"), "w", encoding="utf-8"))
    old_argv = sys.argv
    sys.argv = ["build_jobs.py", "--project", T2, "--phase", "p3g", "--scope", "trial"]
    try:
        B.main()
    finally:
        sys.argv = old_argv
    p3g_path = os.path.join(T2, "_jobs", "trial_p3g.json")
    p3g = json.load(open(p3g_path, encoding="utf-8"))
    made = p3g["jobs"]
    p3g_tests = [
        ("p3g 收首状态 p2 与旧项目 Image 补视角（不进新链路）",
         len(made) == 2 and {j["source_node_id"] for j in made} == {"img-source", "img-right"}),
        ("基准图 name、单一源引用、主图 rid", made[0].get("name") and
         made[0]["rid"] == "S001-1@primary" and [r["node_id"] for r in made[0]["refs"]] == ["img-source"]),
        ("旧 Image 补视角仍可清（过渡兜底）",
         any(j["rid"] == "S001-1@right" and j["source_view"] == "right" for j in made)),
        ("幂等 key 绑定实际源节点", made[0]["source_node_id"] == "img-source" and
         made[0]["idempotency_key"] == B.key("临时场景", made[0]["job_id"], made[0]["model"], made[0]["prompt"], "img-source")),
        ("单源模板来自 references/07", made[0]["prompt"] == B.fill(B.scene_tpl("清噪点色块"), {"scene_kind": "3D 漫剧场景图"})),
        ("p3g 输出 21:9", made[0]["params"].get("ratio") == "21:9"),
    ]
    # ready 的 p3g 未登记验收时不可被视频资产映射采用；轴测和源图也不进入。
    data = {"schema": "manju-mcp-jobs/v1", "kind": "trial_p3g", "jobs": [
        dict(made[0], state="done", node_id="clean-unreviewed", url="https://fixture", visual_verdict="fail")],
        "bad": []}
    json.dump(data, open(p3g_path, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(src, open(os.path.join(T2, "_jobs", "p2.json"), "w", encoding="utf-8"), ensure_ascii=False)
    os.makedirs(os.path.join(T2, "01_总表", "空间档案"), exist_ok=True)
    json.dump({"scenes": [{"sid": "S001", "states": [{"state": "S001-1", "used_by": ["EP01-G01"],
        "primary_view": {"view": "front"}, "supplemental_views": [], "provisional": False}]}]},
        open(os.path.join(T2, "01_总表", "空间档案", "scene_coverage.json"), "w", encoding="utf-8"))
    amap, vmap = BV.asset_nodes(T2)
    p3g_tests += [
        ("未通过视觉验收的清理图不入视频映射", "S001-1" not in amap
         and not B.done_nodes(T2, "p3g", "trial", visual_pass=True).get("S001-1")),
        ("p2 源图与轴测不入视频映射", "S001-1" not in amap and not vmap),
        ("轴测诊断节点不入清理作业", all(j["source_node_id"] != "axon-source" for j in made)),
    ]
    data["jobs"][0]["visual_verdict"] = "pass"
    json.dump(data, open(p3g_path, "w", encoding="utf-8"), ensure_ascii=False)
    amap, vmap = BV.asset_nodes(T2)
    p3g_tests.append(("仅验收通过且源节点仍匹配的 p3g 接入", amap.get("S001-1") == "clean-unreviewed"))
    p3g_tests.append(("清理母版只认已 pass 的 p3g",
                      B.done_nodes(T2, "p3g", "trial", visual_pass=True).get("S001-1") == "clean-unreviewed"))

    # 2026-12-03：后续状态/补视角由 Seedream 5.5 以首状态为参考直接出 2K 终稿，
    # 登记 pass 即可进视频映射；Image 出的同名单条不再需要 p3g。
    sd_p2b = os.path.join(T2, "_jobs", "trial_p2b.json")
    sd_job = {"job_id": "p2b:S001-1:back", "sid": "S001-1", "asset": "室内", "type": "scene",
              "model": "doubao-seedream-5-5", "state": "done", "node_id": "sd-back",
              "view": "back", "out": "03_设定图/S001-1_背面.png",
              "refs": [{"name": "基准:S001-1", "node_id": "img-source"},
                       {"name": "平面图:S001-1", "node_id": "plan-s001"}],
              "visual_verdict": "fail", "compiled_by": "build_jobs"}
    json.dump({"schema": "manju-mcp-jobs/v1", "kind": "trial_p2b", "jobs": [dict(sd_job)]},
              open(sd_p2b, "w", encoding="utf-8"), ensure_ascii=False)
    _, v_fail = BV.asset_nodes(T2)
    p3g_tests.append(("Seedream 补视角未过像素审查不入视频", (v_fail.get("S001-1") or {}).get("back") != "sd-back"))
    json.dump({"schema": "manju-mcp-jobs/v1", "kind": "trial_p2b", "jobs": [dict(sd_job, visual_verdict="pass")]},
              open(sd_p2b, "w", encoding="utf-8"), ensure_ascii=False)
    _, v_pass = BV.asset_nodes(T2)
    p3g_tests.append(("Seedream 补视角 pass 即接视频（不再过 p3g）",
                      (v_pass.get("S001-1") or {}).get("back") == "sd-back"))
    # Image 出的补视角（旧项目形态）在清理开启时不收，必须 p3g 清过
    json.dump({"schema": "manju-mcp-jobs/v1", "kind": "trial_p2b", "jobs": [
        dict(sd_job, model="lib-image-2.5-s", node_id="img-back-old", visual_verdict="pass")]},
        open(sd_p2b, "w", encoding="utf-8"), ensure_ascii=False)
    _, v_img = BV.asset_nodes(T2)
    p3g_tests.append(("Image 出的补视角未清理不入视频", (v_img.get("S001-1") or {}).get("back") != "img-back-old"))
    # 参考的首状态 Image 稿已重出（node 变了），旧直出终稿按过期处理
    json.dump({"schema": "manju-mcp-jobs/v1", "kind": "trial_p2b", "jobs": [
        dict(sd_job, node_id="sd-stale", visual_verdict="pass",
             refs=[{"name": "基准:S001-1", "node_id": "img-source-old"},
                   {"name": "平面图:S001-1", "node_id": "plan-s001"}])]},
        open(sd_p2b, "w", encoding="utf-8"), ensure_ascii=False)
    _, v_stale = BV.asset_nodes(T2)
    p3g_tests.append(("基准重出后旧直出终稿过期", (v_stale.get("S001-1") or {}).get("back") != "sd-stale"))
    os.remove(sd_p2b)
    # coverage 仍 provisional 时也不允许场景图用于视频。
    covfile = os.path.join(T2, "01_总表", "空间档案", "scene_coverage.json")
    covdata = json.load(open(covfile, encoding="utf-8"))
    covdata["scenes"][0]["states"][0]["provisional"] = True
    json.dump(covdata, open(covfile, "w", encoding="utf-8"))
    p3g_tests.append(("provisional coverage 拒绝视频场景引用", not BV.scene_coverage_eligible(BV.cov_state(BV.load_coverage(T2), "S001-1"))))
    p3g_tests.append(("正式 coverage 状态可用", BV.scene_coverage_eligible({"used_by": ["EP01-G01"]})))
    # 2026-12-06：清理开关移除。旧项目残留 scene_cleanup=false 也不生效，
    # p3g 清理稿照收，p2 Image 源图永不进视频。
    cfg_off = json.load(open(os.path.join(T2, "_config.json"), encoding="utf-8"))
    cfg_off["scene_cleanup"] = False
    cfg_off.pop("allow_uncleaned_scene", None)
    json.dump(cfg_off, open(os.path.join(T2, "_config.json"), "w", encoding="utf-8"), ensure_ascii=False)
    covdata["scenes"][0]["states"][0]["provisional"] = False
    json.dump(covdata, open(covfile, "w", encoding="utf-8"))
    amap_off, vmap_off = BV.asset_nodes(T2)
    p3g_tests += [
        ("残留 scene_cleanup=false 不影响清理稿入视频", amap_off.get("S001-1") == "clean-unreviewed"),
        ("p2 Image 源图永不入视频",
         amap_off.get("S001-1") != "img-source"
         and (vmap_off.get("S001-1") or {}).get("right") != "img-right"),
        ("编译端不再读 scene_cleanup 开关",
         "scene_cleanup" not in io.open(os.path.join(HERE, "..", "scripts", "build_jobs.py"),
                                        encoding="utf-8").read()),
    ]
    for name, passed in p3g_tests:
        ok &= passed
        print(f"  {'✓' if passed else '✗ 不符预期'} {name}")
finally:
    shutil.rmtree(T2, ignore_errors=True)

print("=" * 8, "结果:", "通过" if ok else "有问题")
if not ok:
    raise SystemExit(1)
