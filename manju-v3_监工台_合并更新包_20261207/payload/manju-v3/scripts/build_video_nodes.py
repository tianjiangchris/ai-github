#!/usr/bin/env python3
"""流程⑤ 视频节点：把一集的导演稿按分组原样建成 LibTV 画布上的 video 节点（只建，不生成）。

铁律：**分镜正文一个字都不改、不增、不删**。一个节点 = 媒介句 + 参考表 + 组号行 + 该组镜号区间的导演稿原文；
组号行取 `groups.json`，正文按镜号原样切；首行由脚本插 `_config.video.style_line`，
第二行由脚本按**实际连边顺序**插机械参考表（2026-12-02 用户定，`--no-refmap` 可退回旧行为）。
参考边仍靠「连边」；参考表只把「参考图N 是谁」写成一行，让模型知道编号与资产/场景的对应，正文不动。

参数一律取自 `_config.json` 的 `video` 段（开工问定的模型、画质与装箱档），
脚本不接受另行指定模型/清晰度——要换就改配置，避免同一集里参数打架。

输入：`$P/06_分镜/EP<两位>.md`（导演稿）＋ `_jobs/storyboard/EP<两位>.groups.json`
  组号行：G10｜18s｜8-2｜原镜 050—053（秒数是折算后时长＝原始镜秒和×0.7）
  一个组 = 一个 video 节点；镜头区间之间不并、不拆、不改序。

上一幕（v2.1，2026-11-12 用户定：全剧先建好、场次首组并发、上一幕只给尾 3 秒）：
  建节点时不接上一幕，也不连上一组整段视频（整段当参考会让生成成本翻倍）。
  上一组出片后由 run_videos.py 截它最后约 3 秒、上传成小视频节点，连边后开跑。
  分镜直接读导演稿、稿里没有「上一幕」行，串联关系按场次结构推导：
  real 同场次的非首组 = 等同集上一组；场次首组 = 第一波并发。
  3d 直通维持全并发（2026-11-28 起的现状，不改成串行）。
  作业里记 scene / head / after，供 run_videos.py 排程。
  资产参考边：从原版分镜 EP<两位>.md 的段头【参考】取状态号（C001-2 等），
  在 _jobs/*.json 里找该状态的 node_id，连 --left。资产编号不靠正文，靠边。
  场景状态号（2026-11-25 修订）：必须在 01_总表/空间档案/scene_coverage.json 里有记录且无
  unresolved，才连该状态的基准图；补充视角只在 supplemental_views[].used_by 点名本组
  （EPxx-Gyy）时才连。没有固定正反两张。平面图、拼版、轴测一律不挂：
  平面图是俯视线稿，mixed2video 读不出空间外观，最坏会把俯视构图带进画面；
  轴测同病且守不住坐标，实测门位、课桌数量都错过。
  斜俯（2026-11-28）算补充视角，按 used_by 挂：它是房间内一台真实高机位拍到的同一间房，
  墙不剖、不穿模，和轴测那种虚拟剖切视图不是一回事。
  空间一致性不靠参考图：段内靠首帧，跨段靠上一组尾三秒。
  参考图总数受 imageMax 限制（Seedance 2.5 为 30），超出时按
  角色/道具 > 场景基准图 > 补充视角 的顺序保留，并打印被截掉的项。

角色音色（流程③c，07_音色/voices.json）：
  导演稿每镜「声音／台词」行里开口的角色按 voices.py 识别；有音色样本的只连音频边。
  3d 仍走 1026 的文本声线卡，不识别、不挂音频边。
  有开口角色没有音色样本时该组及其依赖组标记 build_skipped，其他独立组继续。
  --attach-voices：已建好的节点不重建，只补音频边（--only 可限组）。

流程（实测必要，顺序不能换）：
  1) create：**不带 -g**（-g 会把 --left 的解析范围限死在组内，组外资产节点找不到），
     用绝对坐标落在资产区下方，同时带齐参考边与参数；
  2) --prompt：写提示词（{{Node}} 必须已在第 1 步连好，否则整条写入被拒）；
  3) 全部建完，最后一次 `group <组> --node …` 批量绑定（绑定后坐标自动转组内相对值）。

用法（--ep 支持 1 / 1-3 / 1,3,5 / all，一次建全剧）：
  python -I build_video_nodes.py --project "$P" --ep all --dry
  python -I build_video_nodes.py --project "$P" --ep all
  python -I build_video_nodes.py --project "$P" --ep all --verify
  python -I build_video_nodes.py --project "$P" --ep 1
  python -I build_video_nodes.py --project "$P" --ep 1 --only G01,G02
  python -I build_video_nodes.py --project "$P" --ep 1 --attach-voices --only G10
退出码：0 成功；1 有节点建失败；2 配置或文件缺失
"""
import argparse, glob, io, json, os, re, subprocess, sys, time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from state_reuse import resolve_node, resolve_sid, state_index  # noqa: E402
import blocking as BK  # noqa: E402
import layout as LAY  # noqa: E402

COLS, DX, DY = 8, 720, 640
# 组号行：G10｜18s｜8-2｜原镜 050—053（场号可带中文名，兼容旧写法）
REF = re.compile(r"\{\{Node ([A-Za-z0-9][A-Za-z0-9-]+)\}\}")
PREV = re.compile(r"\{\{(?:Mixed\s*\d+|G\d{2})\}\}")
CHAIN_STYLES = {"real"}    # 场次内接上一组尾段的媒介；3d 直通维持全并发
DUR_MIN, DUR_MAX = 4, 30  # Seedance 2.5 duration 区间（min 4 / max 30 / step 1）
AUDIO_MAX_REFS = 10        # Seedance 2.5 mixed2videoConfig.audioMax
IMAGE_MAX_REFS = 30        # Seedance 2.5 mixed2videoConfig.imageMax


SHOT_RE = re.compile(r"^#{2,4}\s*镜头\s*(\d+)\s*[｜|]")


def _lyx():
    import liyuanxiu as LY   # noqa: E402
    return LY


def is_lyx_text(text):
    return _lyx().is_liyuanxiu(text)


def parse_lyx(path, ep, gj_path):
    """李元袖 G 组稿（仿真人横屏，2026-12-03）：一个「### G…」＝一个节点，提示词＝该组 ```txt 围栏原文。
    秒数＝稿内时间轴半秒向上取整后夹到 4–30；不加组号行、不加媒介句（【参考】行在 do_ep 里原位换表）。"""
    import math
    LY = _lyx()
    d = json.load(io.open(gj_path, encoding="utf-8"))
    groups = d.get("groups") or []
    if not groups:
        raise ValueError(f"{gj_path} 里没有 groups")
    doc = LY.parse(io.open(path, encoding="utf-8").read())
    errs = [m for lv, m in LY.check(doc) if lv == "err"]
    if errs:
        raise ValueError(f"{os.path.basename(path)} G 组稿结构有错：{errs[0]}（共 {len(errs)} 条）")
    by_g = {g["g"]: g for g in doc["groups"]}
    out = []
    for gp in groups:
        g = by_g.get(gp["g"])
        if not g:
            raise ValueError(f"{gp['g']} 在导演稿里找不到")
        raw = float(g["seconds"])
        want = int(math.ceil(round(raw, 3) - 1e-9))
        sec = min(DUR_MAX, max(DUR_MIN, want))
        if sec != want:
            print(f"  ⚠ {gp['g']} 稿内 {raw:g}s 取整 {want}s 不在模型 {DUR_MIN}–{DUR_MAX}s 内，按 {sec}s 提交；回稿子拆组")
        a, b = g["shots"][0]["seq"], g["shots"][-1]["seq"]
        body = g["block"].split("\n")
        while body and not body[-1].strip():
            body.pop()
        out.append({"g": gp["g"], "dur": sec, "scene": gp.get("scene") or "", "a": a, "b": b,
                    "body": body, "prompt": "\n".join(body), "lyx": True,
                    "blocking": list(gp.get("blocking") or []),
                    "default_name": f"EP{ep:02d}-{gp['g']} {gp.get('title') or gp.get('scene') or ''}".strip()})
    extra = [g["g"] for g in doc["groups"] if g["g"] not in {x["g"] for x in groups}]
    if extra:
        raise ValueError(f"groups.json 没覆盖这些组：{extra}。重跑 group_storyboard.py")
    return out


REF_LINE = re.compile(r"^【参考】")
FIELD_LINE = re.compile(r"^【[^】]+】")
SHOT_LINE = re.compile(r"^镜头\s*\d+\s*[（(]")


def swap_ref_line(text, table):
    """把围栏里的【参考】行（连同它的续行）原位换成「【参考】<参考表>」。别的行一个字不动。
    返回 (新文本, 说明)；没有【参考】行时插在【生成需求】之后。"""
    lines = text.split("\n")
    new = "【参考】" + table
    i = next((k for k, ln in enumerate(lines) if REF_LINE.match(ln.strip())), None)
    if i is None:
        j = next((k for k, ln in enumerate(lines) if ln.strip().startswith("【生成需求】")), -1)
        lines.insert(j + 1, new)
        return "\n".join(lines), "稿里没有【参考】行，参考表插在【生成需求】之后"
    k = i + 1
    while k < len(lines) and lines[k].strip() and not FIELD_LINE.match(lines[k].strip()) \
            and not SHOT_LINE.match(lines[k].strip()):
        k += 1
    lines[i:k] = [new]
    return "\n".join(lines), ""


def blocking_nodes(P, ep):
    """站位图（p4s）→ {编号: node_id}。只收 Seedream 5.5 出、像素审查 pass、本集的；fail/未审一律不挂。"""
    f = os.path.join(P, "_jobs", "p4s.json")
    if not os.path.isfile(f):
        return {}
    try:
        d = json.load(io.open(f, encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for j in d.get("jobs") or []:
        if not isinstance(j, dict) or j.get("kind") != "p4s":
            continue
        if j.get("ep") not in (None, ep) or j.get("state") != "done" or not j.get("node_id"):
            continue
        if j.get("visual_verdict") != "pass":
            continue
        out[j["code"]] = j["node_id"]
    return out


def parse_director(path, ep, gj_path):
    """3D 直通（2026-11-28 用户定）：不洗、不编译，按 groups.json 的镜号区间从导演稿原样切块。
    镜头正文一个字不改，组号行直接取 groups.json 的 head。
    李元袖 G 组稿走 parse_lyx。
    写了「### 站位1-1A｜…」的稿（1024，2026-12-03 起）：站位小节不进节点提示词（它写给站位图），
    组所在的站位码记进 blocking，⑤ 按它挂 p4s 图。"""
    if is_lyx_text(io.open(path, encoding="utf-8").read()):
        return parse_lyx(path, ep, gj_path)
    d = json.load(io.open(gj_path, encoding="utf-8"))
    groups = d.get("groups") or []
    if not groups:
        raise ValueError(f"{gj_path} 里没有 groups")
    lines = io.open(path, encoding="utf-8").read().split("\n")
    starts = {}
    for i, ln in enumerate(lines):
        m = SHOT_RE.match(ln.strip())
        if m:
            starts[int(m.group(1))] = i
    if starts:
        first = min(starts.values())
        cut = len(lines)
        for i in range(first + 1, len(lines)):
            if lines[i].startswith("# ") and not lines[i].startswith("# 《"):
                cut = i
                break
        lines = lines[:cut]
    if not starts:
        raise ValueError(f"{path} 里切不出镜头：找不到 `### 镜头NNN｜X秒｜景别`")
    order = sorted(starts)
    out = []
    for gp in groups:
        a, b = gp["shots"][0], gp["shots"][1]
        inside = [n for n in order if a <= n <= b]
        if not inside:
            raise ValueError(f"{gp['g']} 的镜号 {a}—{b} 在导演稿里找不到")
        i0 = starts[inside[0]]
        nxt = [n for n in order if n > inside[-1]]
        i1 = starts[nxt[0]] if nxt else len(lines)
        body = list(lines[i0:i1])
        body = BK.strip(body)
        while body and not body[-1].strip():
            body.pop()
        want = int(round(gp.get("seconds") or 0))
        sec = min(DUR_MAX, max(DUR_MIN, want))
        head = gp.get("head") or f"{gp['g']}｜{sec}s｜{gp.get('beat') or '?'}｜原镜 {a:03d}—{b:03d}"
        if sec != want:
            # 折算后落到模型区间外的组：参数先合法，长度差在报告里写明
            print(f"  ⚠ {gp['g']} 组秒数 {want}s 不在模型 {DUR_MIN}–{DUR_MAX}s 内，按 {sec}s 提交；"
                  "组界不合法/单镜过长，回 ④a 查")
            head = f"{gp['g']}｜{sec}s｜{gp.get('beat') or '?'}｜原镜 {a:03d}—{b:03d}"
        out.append({"g": gp["g"], "dur": sec, "scene": gp.get("scene") or "",
                    "a": a, "b": b, "body": body,
                    "prompt": "\n".join([head] + body),
                    "blocking": list(gp.get("blocking") or []),
                    "default_name": f"EP{ep:02d}-{gp['g']} {gp.get('scene') or ''}".strip()})
    covered = set()
    for gp in groups:
        covered |= set(range(gp["shots"][0], gp["shots"][1] + 1))
    missing = [n for n in order if n not in covered]
    if missing:
        raise ValueError(f"groups.json 没覆盖这些镜：{missing[:10]}（共 {len(missing)} 镜）。"
                         "缺镜会静默不进任何节点，整集拒建；先重跑 group_storyboard.py")
    return out


def ep_list(spec, P):
    """1 / 1-3 / 1,3,5 / all。all 只认 06_分镜/EP<数字>.md 导演稿，旧稿层与审计文件不算。"""
    spec = str(spec).strip().lower()
    if spec == "all":
        out = []
        for f in glob.glob(os.path.join(P, "06_分镜", "EP*.md")):
            m = re.match(r"(?i)EP(\d+)\.md$", os.path.basename(f))
            if m:
                out.append(int(m.group(1)))
        return sorted(set(out))
    out = []
    for part in spec.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            x, y = part.split("-", 1)
            out += list(range(int(x), int(y) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


def read_node(P, key):
    """读画布节点 → data dict；读不到返回 None。"""
    r = subprocess.run(["libtv", "node", key], cwd=P, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout).get("data") or {}
    except Exception:
        return None


def node_video(data):
    """节点已有成片 → (url, 是否还在生成)。"""
    url = ""
    u = (data or {}).get("url")
    if isinstance(u, list) and u:
        url = u[0] or ""
    elif isinstance(u, str):
        url = u
    loading = bool(((data or {}).get("taskInfo") or {}).get("loading"))
    return url, loading


def asset_nodes(P):
    """收普通资产节点与场景图。

    场景（2026-12-06 起）：
      · 首状态 p2 是 Lib Image 文生图，本身不进视频；必须由 p3g 清理并扩到 21:9、登记 pass 才算终稿。
      · p3b 后续状态、p2b 补充机位由 Seedream 5.5 直接出 21:9 终稿，登记 pass 即可用。
      · 旧项目里 Image 出的 p3b/p2b 仍按老路：要 p3g 清过才算终稿。
    两条路都不收平面图、拼版、轴测。"""
    out, views, records, failed_refines = {}, {}, [], set()
    merged = {}
    for f in sorted(glob.glob(os.path.join(P, "_jobs", "*.json"))):
        try:
            with io.open(f, encoding="utf-8") as stream:
                d = json.load(stream)
        except Exception:
            continue
        if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
            continue
        records.extend(dict(j, _jobs_file=os.path.basename(f)) for j in d["jobs"] if isinstance(j, dict))
    source_nodes = {j.get("job_id"): j.get("node_id") for j in records
                    if j.get("job_id") and j.get("state") == "done" and j.get("node_id")
                    and j.get("type") == "scene"
                    and j.get("job_id", "").split(":", 1)[0] in ("p2", "p3b", "p2b")}
    # 首状态清理母版：只有源节点仍是当前那张、Seedream 出、像素审查 pass 的 p3g 才算。
    clean_nodes = {}
    for j in records:
        if (j.get("type") != "scene" or not j.get("sid")
                or not str(j.get("job_id") or "").startswith("p3g:")
                or j.get("state") != "done" or not j.get("node_id")
                or j.get("model") != "doubao-seedream-5-5"
                or j.get("visual_verdict") != "pass"):
            continue
        if not j.get("source_job_id") or source_nodes.get(j["source_job_id"]) != j.get("source_node_id"):
            continue
        clean_nodes[j["sid"]] = j["node_id"]
    for j in records:
        if j.get("sid") and j.get("state") in ("failed", "skipped") and j.get("job_id", "").startswith("p3a:"):
            failed_refines.add(j["sid"])
    for j in records:
        if not (j.get("sid") and j.get("node_id") and j.get("state") == "done"):
            continue
        if j.get("type") == "scene":
            phase = j.get("job_id", "").split(":", 1)[0]
            if phase == "p3g":
                # 首状态 Image 稿的清理终稿：必须 Seedream 出、像素审查 pass、源节点仍是当前那张。
                if j.get("model") != "doubao-seedream-5-5" or j.get("visual_verdict") != "pass":
                    continue
                if not j.get("source_job_id") or source_nodes.get(j["source_job_id"]) != j.get("source_node_id"):
                    continue
                if not any(r.get("node_id") == j.get("source_node_id")
                           for r in (j.get("refs") or []) if isinstance(r, dict)):
                    continue
            elif phase in ("p3b", "p2b") and j.get("model") == "doubao-seedream-5-5":
                # 以首状态为参考直接出的终稿（2026-12-03）：只要 build_jobs 编的、审过 pass
                if j.get("compiled_by") != "build_jobs":
                    print(f"  ✗ {j.get('sid')} 场景终稿不是 build_jobs 编的（{j.get('_jobs_file')}），不当参考图")
                    continue
                if j.get("visual_verdict") != "pass":
                    print(f"  ✗ {j.get('sid')} 场景终稿未过像素审查（{j.get('_jobs_file')}），不当参考图")
                    continue
                # 参考的基准图重出后，这张直出终稿按过期处理（与 p3g 的源节点校验同口径）
                _sid = str(j.get("sid") or "")
                _first = _sid.rsplit("-", 1)[0] + "-1"
                if phase == "p2b" and _sid != _first:
                    _base = source_nodes.get(f"p3b:{_sid}")
                else:
                    # 12-06 起首状态优先以 p3g 清理母版为参考；旧终稿按 p2 源图也算有效
                    _base = clean_nodes.get(_first) or source_nodes.get(f"p2:{_first}")
                _ref_ids = [r.get("node_id") for r in (j.get("refs") or []) if isinstance(r, dict)]
                if _ref_ids and _base and _base not in _ref_ids:
                    _legacy = source_nodes.get(f"p2:{_first}")
                    if not (_legacy and _legacy in _ref_ids):
                        print(f"  ✗ {_sid} 场景终稿的参考基准已重出，旧终稿过期，不当参考图")
                        continue
            elif phase == "p2" or phase in ("p3b", "p2b"):
                # p2 首状态 Image 稿只当 p3g 的源；旧项目 Image 出的 p3b/p2b 也必须先过 p3g 才算终稿
                continue
            else:
                continue
        if j.get("view"):
            views.setdefault(j["sid"], {})[j["view"]] = j["node_id"]
        elif not j.get("headless"):
            # 多状态装造三视图 B 是无头图，只补服装结构，不当视频角色参考（20 号文件第九节）；
            # 该状态的角色参考用它的资产合图节点。
            # 2026-12-01：合图优先，不靠遍历顺序。同 sid 既有普通记录又有合图记录时只认合图；
            # 只剩普通记录（没拼合图）时仍兜底，并在下面单独警告。
            if "资产合图" in str(j.get("out") or "") or "资产合图" in str(j.get("name") or ""):
                merged[j["sid"]] = j["node_id"]
            else:
                out.setdefault(j["sid"], j["node_id"])
    nm = os.path.join(P, "_nodemap.json")
    if os.path.isfile(nm):
        try:
            with io.open(nm, encoding="utf-8") as stream:
                mapping = json.load(stream)
            if isinstance(mapping, dict):
                out.update({sid: node for sid, node in mapping.items() if not str(sid).startswith("S")})
        except Exception:
            pass
    for sid in failed_refines:
        out.pop(sid, None)
    # 2026-12-07 用户令：标了 reuse_of 的状态（不算状态改变、并入基准）在视频里直接取基准的合图，
    # 不允许挂它自己那张重复图。
    try:
        _ap = os.path.join(P, "01_总表", "assets.json")
        if os.path.isfile(_ap):
            reuse = {s["sid"]: s["reuse_of"]
                     for a in json.load(io.open(_ap, encoding="utf-8")).get("assets", [])
                     for s in a.get("states", []) if s.get("reuse_of")}
            for sid, b in reuse.items():
                if b in merged:
                    merged[sid] = merged[b]
                elif b in out:
                    out[sid] = out[b]
                else:
                    merged.pop(sid, None)
                    out.pop(sid, None)
    except Exception:  # noqa: BLE001
        pass
    no_merge = sorted(sid for sid in out if sid.startswith("C") and sid not in merged)
    if no_merge:
        print(f"  ⚠ 这些角色状态没有资产合图，视频只能连分开的面部/三视图：{'、'.join(no_merge[:12])}"
              + ("…" if len(no_merge) > 12 else "") + "（先跑 stitch_assets.py 拼合图，再 --fix-refs）")
    out.update(merged)
    return out, views


def load_coverage(P):
    """scene_coverage.json → {空间号: 记录}。文件缺失返回 {}，解析失败直接退出。"""
    f = os.path.join(P, "01_总表", "空间档案", "scene_coverage.json")
    if not os.path.isfile(f):
        return {}
    try:
        d = json.load(io.open(f, encoding="utf-8"))
    except Exception as e:
        sys.exit(f"⛔ scene_coverage.json 无法解析：{e}")
    return {r["sid"]: r for r in d.get("scenes", []) if r.get("sid")}


def scene_coverage_eligible(st):
    return bool(st) and not st.get("unresolved") and not st.get("provisional")


def cov_state(cov, sid):
    """取某个状态号（S001-2）的 coverage 记录；与 build_jobs.py 同一口径。"""
    rec = cov.get(sid) or cov.get(sid.rsplit("-", 1)[0])
    if not rec:
        return None
    for st in rec.get("states", []):
        if st.get("state") == sid:
            return st
    return rec if rec.get("state") == sid else None


def plan_nodes(P):
    """状态号 → 无字平面图节点 key（space.py upload 写的 _jobs/space_nodes.json）。"""
    f = os.path.join(P, "_jobs", "space_nodes.json")
    if not os.path.isfile(f):
        return {}
    return {k[:-4]: v["node"] for k, v in json.load(io.open(f, encoding="utf-8")).items()
            if k.endswith("_平面图") and v.get("node")}


def seg_refs(P, ep):
    """组号 → [sid…]。
    v2.2（唯一作者）：优先读 _jobs/storyboard/EPxx.groups.json（group_storyboard.py 产出），
    导演稿里不再有段头【参考】；同时核对导演稿仍与封存一致，改过就整集拒建。
    旧项目没有 groups.json 时，退回读原版分镜段头【参考】（段号即组号）。"""
    gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    if os.path.isfile(gj):
        import hashlib
        d = json.load(io.open(gj, encoding="utf-8"))
        md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
        if not os.path.isfile(md) or hashlib.sha256(open(md, "rb").read()).hexdigest() != d.get("source_sha256"):
            raise ValueError(f"EP{ep:02d}.md 与分组时封存的版本不一致：导演稿被改过。"
                             f"用户手工改稿（用户优先）跑 storyboard.py rebaseline --ep {ep} 重封存重分组；"
                             f"否则先 storyboard.py verify 查改稿来源")
        return {g["g"]: list(g.get("refs") or []) for g in d.get("groups", [])}
    f = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
    if not os.path.isfile(f):
        return {}
    out, seg = {}, None
    for ln in io.open(f, encoding="utf-8").read().split("\n"):
        m = re.match(r"^##\s*段(\d+)", ln.strip())
        if m:
            seg = int(m.group(1))
            continue
        if seg and ln.strip().startswith("【参考】"):
            out[f"G{seg:02d}"] = re.findall(r"[CSPO]\d{3}[A-Z]?-\d+", ln)
            seg = None
    return out


def add_voices(P, blocks, style=""):
    """只挂音频参考边，不改提示词文本。返回缺音色的 [(g, 角色名)]；无 voices.json 返回 None。"""
    if not os.path.isfile(os.path.join(P, "07_音色", "voices.json")):
        return None
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import voices as V   # noqa: E402
    d = V.load_voices(P)
    missing = []
    for b in blocks:
        got, miss = V.voice_refs(P, b["prompt"], d, style)
        missing += [(b["g"], n) for _, n, _ in miss]
        got = got[:AUDIO_MAX_REFS]
        b["voices"] = [{"cid": c, "name": n, "audio": a} for c, n, a in got]
        for _, _, a in got:
            if a not in b["refs"]:
                b["refs"].append(a)
    return missing


def dependent_groups(blocks, blocked):
    """将组级阻塞传递到显式依赖它的后续组。"""
    skipped = set(blocked)
    changed = True
    while changed:
        changed = False
        for i, b in enumerate(blocks):
            if b["g"] in skipped or i == 0:
                continue
            if b.get("after") in skipped:
                skipped.add(b["g"])
                changed = True
    return skipped


def load_cfg(P):
    f = os.path.join(P, "_config.json")
    if not os.path.isfile(f):
        sys.exit(f"缺 {f}")
    cfg = json.load(io.open(f, encoding="utf-8"))
    v = cfg.get("video") or {}
    flat = dict(v)
    flat.update(v.get("params") or {})   # 兼容旧写法：模型参数嵌在 params 里
    if not (flat.get("name") or flat.get("model")):
        sys.exit("_config.json 没有 video 段：开工时得先定视频模型与画质，"
                 "或用 init_project.py --video-resolution 补上")
    if not flat.get("resolution"):
        sys.exit("_config.json 的 video.resolution 为空：视频画质必须在开工时就定下来")
    out = {
        "model": flat.get("name") or flat.get("model"),
        "resolution": flat["resolution"],
        "ratio": flat.get("ratio") or cfg.get("aspect") or "16:9",
        "sound": flat.get("enableSound", "on"),
        "count": flat.get("count", 1),
        "modeType": flat.get("modeType", "mixed2video"),
    }
    return cfg, out


def run(c, P):
    r = subprocess.run(c, cwd=P, capture_output=True, text=True, encoding="utf-8")
    return r.returncode == 0, (r.stdout or ""), (r.stderr or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", required=True, help="1 / 1-3 / 1,3,5 / all")
    ap.add_argument("--group", help="分组名，缺省 EP<两位> 分镜视频（只在单集时可用）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--verify", action="store_true",
                    help="只读核验：节点 prompt 与「媒介句＋参考表＋组号行＋导演稿原文」逐字比对，不写任何东西")
    ap.add_argument("--only", default="")
    ap.add_argument("--attach-voices", action="store_true",
                    help="已建节点只补音色参考边，不重建、不改提示词")
    ap.add_argument("--fix-refs", action="store_true",
                    help="只收敛图片参考边：拆掉节点上多余的图（旧版分开连的 p3a面部/三视图等），"
                         "补上本组该连的资产合图/场景终稿；不动提示词、不动已出片、不花积分")
    ap.add_argument("--allow-missing-voice", action="store_true",
                    help="有开口角色没做音色样本时仍然建（该组只靠提示词描述音色）")
    ap.add_argument("--no-refmap", action="store_true",
                    help="不插机械参考表（退回旧行为：参考只连边、提示词不提编号）")
    ap.add_argument("--name", action="append", default=[],
                    help="覆盖节点名，形如 G01=山顶箫声 或 EP02-G01=…，可重复")
    a = ap.parse_args()

    P = os.path.abspath(a.project)
    style = ""
    cf = os.path.join(P, "_config.json")
    if os.path.isfile(cf):
        style = str(json.load(io.open(cf, encoding="utf-8")).get("style") or "").strip()
    eps = ep_list(a.ep, P)
    if not eps:
        sys.exit(f"--ep {a.ep} 没对上任何一集（找 06_分镜/EP<数字>.md 导演稿）")
    if a.group and len(eps) > 1:
        sys.exit("--group 只能配单集用；多集时每集自动分组「EP<两位> 分镜视频」")
    for ep in eps:
        if not os.path.isfile(os.path.join(P, "06_分镜", f"EP{ep:02d}.md")):
            sys.exit(f"缺 EP{ep:02d}.md：先跑完流程④（导演稿封存）")
    cfg, v = load_cfg(P)
    rc, heads, total = 0, 0, 0
    for ep in eps:
        print(f"\n===== EP{ep:02d} =====")
        try:
            r, h, n = do_ep(P, ep, a, v, style)
        except (SystemExit, ValueError, KeyError) as exc:
            print(f"EP{ep:02d} 构建异常，隔离本集并继续其他集：{exc}")
            rc = max(rc, 1)
            continue
        rc = max(rc, r)
        heads += h
        total += n
    if len(eps) > 1 or a.dry:
        print(f"\n合计 {len(eps)} 集 {total} 组；不等上一幕、可第一波并发的 {heads} 组")
    return rc


def mod_override(P, ep, g):
    """内容审核拦截后的改写稿（2026-11-27 用户令）。
    路径：$P/06_分镜/_审核改写/EPxx-Gxx.md。有就用它建/核验节点，导演稿一字不动。"""
    f = os.path.join(P, "06_分镜", "_审核改写", f"EP{ep:02d}-{g}.md")
    if not os.path.isfile(f):
        return None
    return io.open(f, encoding="utf-8").read().strip("\n")


def do_ep(P, ep, a, v, style=""):
    """建一集。返回 (退出码, 首组数, 组数)。"""
    group = a.group or f"EP{ep:02d} 分镜视频"
    gj = os.path.join(P, "_jobs", "storyboard", f"EP{ep:02d}.groups.json")
    if not os.path.isfile(gj):
        raise ValueError(f"缺 {gj}：先跑 ④a group_storyboard.py，组边界和参考绑定由它给")
    md = os.path.join(P, "06_分镜", f"EP{ep:02d}.md")
    blocks = parse_director(md, ep, gj)
    if not blocks:
        sys.exit(f"⛔ {md} 里切不出镜头：找不到 `### 镜头NNN｜X秒｜景别`。"
                 "解析失败：排查读取器；无法恢复则隔离本集，不改导演稿")

    # 审核拦截改写稿优先：该组被平台拦过并且已改出通过版，节点就用改写稿，导演稿不动
    for b in blocks:
        t = mod_override(P, ep, b["g"])
        if t:
            b["prompt"] = t
            b["mod_override"] = True
            print(f"  · {b['g']} 使用审核改写稿（06_分镜/_审核改写/EP{ep:02d}-{b['g']}.md）")

    # 媒介句与参考表统一在块循环之后插入：那时才知道每组实际连边顺序（2026-12-02 起）

    # 结构核对（不查内容）：参考边按组号从 groups.json 取，组划分对不上就整集挂错图，隔离本集
    want = [(g["g"], g["shots"][0], g["shots"][1]) for g in
            json.load(io.open(gj, encoding="utf-8")).get("groups", [])]
    got = [(b["g"], b["a"], b["b"]) for b in blocks]
    if got != want:
        raise ValueError(f"切出的组（{len(got)} 组）与 groups.json（{len(want)} 组）不一致："
                         "参考边会按组号挂错；本集隔离，重跑 group_storyboard.py")
    (amap, vmap), srefs = asset_nodes(P), seg_refs(P, ep)
    with io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8") as stream:
        assets = json.load(stream)["assets"]
        name_map = {}
        by_sid = {}
        for _a in assets:
            _names = [re.split(r"[（(]", _a.get("name") or "")[0]] + list(_a.get("aliases") or [])
            for _st in _a.get("states", []):
                name_map[_st["sid"]] = [x for x in _names if x and len(x) >= 2]
                by_sid[_st["sid"]] = _a
        blocked_refs = set()
    sidx = state_index(assets)
    cov = load_coverage(P)
    lyx = any(b.get("lyx") for b in blocks)
    bnodes = blocking_nodes(P, ep)
    _btxt = io.open(md, encoding="utf-8").read()
    _bl = (_lyx().parse(_btxt).get("blocking") or {}) if lyx else BK.parse(_btxt)["defs"]
    for code in {c for b in blocks for c in b.get("blocking") or []}:
        by_sid[f"站位图{code}"] = {"type": "blocking", "name": (_bl.get(code) or {}).get("name") or code}
    # 已有作业文件里的节点名/节点 key 优先（续跑/补建时不改名，避免画布重名）
    jf = os.path.join(P, "_jobs", f"ep{ep:02d}_video.json")
    old = {}
    if os.path.isfile(jf):
        try:
            for j in json.load(io.open(jf, encoding="utf-8")).get("jobs", []):
                old[j["g"]] = j
        except Exception:
            old = {}

    for i, b in enumerate(blocks):
        refs, miss = [], []
        # 只有分境段头【参考】列出的资产状态会进入 srefs；保留顺序：角色/道具 > 场景基准图 > 补充视角。
        # 补充视角只挂 coverage used_by 点名本组的那几张；轴测诊断图永远不挂。
        tiers = ([], [], [], [])
        tier_sids = ([], [], [], [])   # 与 tiers 逐位对应：(node_key, sid)；参考表按实际连边顺序用
        gid = f"EP{ep:02d}-{b['g']}"
        for sid in srefs.get(b["g"], []):
            tsid = resolve_sid(sid, sidx) or sid   # reuse_of 的状态按被复用的那张图取 coverage 与视角
            if sid[0] == "S":
                st = cov_state(cov, tsid)
                if not st:
                    print(f"  ⚠ {b['g']} 场景 {sid} 缺 scene_coverage 记录，跳过场景参考边")
                    continue
                if not scene_coverage_eligible(st):
                    print(f"  ⚠ {b['g']} 场景 {sid} coverage unresolved 或仍是 provisional，禁止挂场景图")
                    continue
            k = resolve_node(sid, assets, amap)
            if k:
                tiers[1 if sid[0] == "S" else 0].append(k)
                tier_sids[1 if sid[0] == "S" else 0].append((k, sid))
            else:
                miss.append(sid)
            if sid[0] == "S":
                # 补充视角只在 coverage 点名本组（used_by 含 EPxx-Gyy）时挂，
                # 不自动加反面/拼版/轴测，也不借用其他状态的视角图。
                own = vmap.get(tsid) or {}
                for spec in st.get("supplemental_views", []):
                    if not isinstance(spec, dict) or gid not in (spec.get("used_by") or []):
                        continue
                    vk = own.get(spec.get("view"))
                    if vk:
                        tiers[2].append(vk)
                        tier_sids[2].append((vk, f"{sid}:{spec.get('view')}"))
                    else:
                        miss.append(f"{sid}:{spec.get('view')}")
        if miss:
            print(f"  ⚠ {b['g']} 这些状态还没出图、没连参考边：{'、'.join(miss)}")
        # 站位图（p4s）：排在最后，只挂像素审查 pass 的；没 pass 的只提示，本组照建、参考表里不写它
        for code in b.get("blocking") or []:
            k = bnodes.get(code)
            if k:
                tiers[3].append(k)
                tier_sids[3].append((k, f"站位图{code}"))
            else:
                print(f"  ⚠ {b['g']} 站位图 {code} 没有审过 pass 的 p4s 图，不挂（参考表里也不写它）")
        # 实际连边顺序（与 tiers 一致）：角色/道具 → 场景基准图 → 补充视角 → 站位图
        ordered = []
        for t, ts in zip(tiers, tier_sids):
            m = dict(ts)
            for k in t:
                sid = m.get(k)
                if sid and k not in [x[0] for x in ordered]:
                    ordered.append((k, sid))
        keep_pairs = ordered[:IMAGE_MAX_REFS]
        cut = [k for k, _ in ordered[IMAGE_MAX_REFS:]]
        if cut:
            print(f"  ⚠ {b['g']} 参考图超过 {IMAGE_MAX_REFS} 张，截掉 {len(cut)} 张")
        refs = [k for k, _ in keep_pairs]
        # 上一幕：建节点时不接，出片后 run_videos.py 截尾 3 秒再连边。
        # 分镜直接读导演稿、稿里没有「上一幕」行，串联按场次结构推导（real 串、3d 维持全并发）
        new_scene = i == 0 or blocks[i - 1]["scene"] != b["scene"]
        chain = style in CHAIN_STYLES and not new_scene
        b["head"] = not chain
        b["after"] = blocks[i - 1]["g"] if chain else None
        if chain:
            print(f"  ·  {b['g']} 同场次接 {b['after']}：等它出片后截尾段连边")
        b["ref_items"] = keep_pairs
        b["refs"] = list(dict.fromkeys(refs + [r for r in REF.findall(b["prompt"])]))

    # 机械参考表（2026-12-02 用户定）：首行媒介句、第二行参考表，正文一个字不动。
    # 表由实际连边顺序生成，模型才能知道「参考图N 是谁」；--no-refmap 可退回旧行为。
    sl = str(v.get("style_line") or "").strip()
    for blk in blocks:
        table = "" if a.no_refmap else render_ref_table(blk.get("ref_items") or [], by_sid)
        blk["ref_table"] = table
        if blk.get("lyx"):
            # 李元袖：不加媒介句、不加组号行；只把围栏里的【参考】行原位换成现行参考表
            if table:
                blk["prompt"], note = swap_ref_line(blk["prompt"], table)
                if note:
                    print(f"  ⚠ {blk['g']} {note}")
        else:
            pre = [x for x in (sl, table) if x]
            if pre:
                blk["prompt"] = "\n".join(pre) + "\n" + blk["prompt"]
        if not a.no_refmap:
            for lv, msg in check_ref_table(blk["prompt"], blk.get("ref_items") or []):
                print(("  ✗ " if lv == "err" else "  ⚠ ") + f"{blk['g']} " + msg)
                if lv == "err":
                    blocked_refs.add(blk["g"])

    missing = add_voices(P, blocks, style)
    blocked = set(blocked_refs)
    if missing is None:
        print("⚠ 没有 07_音色/voices.json：本集不挂角色音色，按文档照常建节点")
    elif missing:
        if a.allow_missing_voice:
            print("⚠ 开口但没有音色样本（--allow-missing-voice 放行）：" +
                  "、".join(f"{g} {n}" for g, n in missing))
        else:
            print("开口但没有音色样本：" + "、".join(f"{g} {n}" for g, n in missing))
            blocked.update(g for g, _ in missing)
    for i, b in enumerate(blocks):
        missing_assets = [sid for sid in srefs.get(b["g"], []) if not resolve_node(sid, assets, amap)]
        if missing_assets:
            blocked.add(b["g"])
            print(f"  跳过 {b['g']}：必要资产缺失 {'、'.join(missing_assets)}")
    blocked = dependent_groups(blocks, blocked)
    if blocked:
        print("组级隔离：" + "、".join(sorted(blocked)))

    for b in blocks:
        if old.get(b["g"], {}).get("name"):
            b["name"] = old[b["g"]]["name"]
    for pair in a.name:
        k, _, val = pair.partition("=")
        k = k.strip().upper()
        for b in blocks:
            if k in (b["g"].upper(), f"EP{ep:02d}-{b['g']}".upper()):
                b["name"] = f"EP{ep:02d}-{b['g']} {val.strip()}"
    for b in blocks:
        b.setdefault("name", b["default_name"])

    for b in blocks:   # 已有作业补排程信息（旧版作业没有这几项）
        if b["g"] in old:
            old[b["g"]].update({"scene": b["scene"], "head": b["head"], "after": b["after"]})
            old[b["g"]].setdefault("prev", None)

    want = {s.strip().upper() for s in a.only.replace(",", " ").split() if s.strip()}
    todo = [b for b in blocks if not want or b["g"].upper() in want
            or f"EP{ep:02d}-{b['g']}".upper() in want]
    nh = sum(1 for b in blocks if b["head"])

    if a.fix_refs:
        return fix_refs(P, a, blocks, old, jf, v, group, md), nh, len(blocks)

    if a.attach_voices:
        return attach(P, a, todo, old, blocks, jf, v, group, md), nh, len(blocks)

    if a.verify:
        bad, lines = verify_prompts(P, blocks, old)
        for x in lines:
            print(x)
        print(f"不一致组数 {bad}（占位符按 {{{{X}}}} 归一，另核上一幕指向）")
        return (1 if bad else 0), nh, len(blocks)

    for b in todo:
        if b["g"] in blocked:
            previous = old.get(b["g"], {})
            if previous.get("run"):
                continue
            old[b["g"]] = {**previous, "g": b["g"], "name": b["name"],
                           "dur": b["dur"], "scene": b["scene"], "head": b["head"],
                           "after": b["after"], "refs": b["refs"], "run": False,
                           "state": "build_skipped", "error": "缺少必要资产/音色或依赖被隔离"}
    todo = [b for b in todo if b["g"] not in blocked]
    index = {b["g"]: i for i, b in enumerate(blocks)}
    made, failed = [], []
    built = {g: (o.get("node") or "") for g, o in old.items() if o.get("node")}
    for b in todo:
        i = index[b["g"]]
        if b.get("after") and not built.get(b["after"]):
            print(f"  ERR {b['g']} 的上一组 {b['after']} 还没建节点，先建上一组（否则上一幕行会被画布清空）")
            failed.append(b["g"])
            continue
        b["x"], b["y"] = LAY.video_slot(P, ep, i, len(blocks))   # 视频节点区，每集一块，块高按实际组数算
        vs = "、".join(x["name"] for x in b.get("voices") or [])
        o = old.get(b["g"]) or {}
        data = None
        if o.get("node") and not o.get("run") and not a.dry:
            # 节点上已经有成片（比如跑到一半被打断、没写回作业）：认下来，不覆盖、不重跑
            data = read_node(P, o["node"])
            url, loading = node_video(data)
            if url or loading:
                o.update({"run": True, "state": "running" if loading and not url else "generated", "url": url})
                print(f"  ·  {b['g']} 节点上已有{'成片' if url else '生成中的任务'}，记为已跑，不覆盖（要重做请用户点名）")
                continue
        if o.get("node") and not o.get("run"):
            # 已建节点：不新建。只更新参数、补齐参考边、把导演稿原文覆盖进 prompt
            if a.dry:
                print(f"[dry-覆盖] {b['name']}  {o['node']}  {b['dur']}s  refs={len(b['refs'])}  {len(b['prompt'])}字"
                      + (f"  音色:{vs}" if vs else "") + (f"  接 {b['after']} 尾段" if b.get("after") else "  首组")
                      + (f"  表:{b['ref_table'][:40]}…" if b.get("ref_table") else "")
                      + ("  （节点上若连着上一组视频边，会拆掉）" if b.get("after") else ""))
                continue
            key = o["node"]
            c = ["libtv", "node", key,
                 "-s", f"model={v['model']}", "-s", f"ratio={v['ratio']}", "-s", f"resolution={v['resolution']}",
                 "-s", f"duration={b['dur']}", "-s", f"enableSound={v['sound']}",
                 "-s", f"modeType={v['modeType']}", "-s", f"count={v['count']}"]
            for r in b["refs"]:
                c += ["--left-add", r]
            ok, out, err = run(c, P)
            # 提示词里要写成 {{Node <上一组>}}，平台要求该节点已连到本节点；先连边再写 prompt
            if ok and b.get("after"):
                pk = built.get(b["after"]) or (old.get(b["after"]) or {}).get("node")
                if pk:
                    okp, outp, errp = run(["libtv", "node", key, "--left-add", pk], P)
                    if not okp:
                        print(f"  ERR {b['g']} 连上一组 {b['after']} 失败：{(errp or outp).strip()[:120]}")
            ptext = render_prompt(b, built, old)
            if ok and ptext is None:
                print(f"  ERR {b['g']} 上一组 {b['after']} 没有节点，提示词里的上一幕换不了")
                failed.append(b["g"]); continue
            if ok:
                ok, out, err = run(["libtv", "node", key, "--prompt", ptext], P)
            if not ok:
                print(f"  ERR 覆盖 {b['name']}: {(err or out).strip()[:200]}")
                failed.append(b["g"])
                continue
            # 旧版/手工连的上一幕视频边（整段或旧尾段）：提示词已还原成占位符，再拆边，等 run_videos 接尾段
            stale = [x.get("nodeId") for x in ((data or {}).get("params") or {}).get("videoList") or []]
            stale = [x for x in dict.fromkeys(stale + [o.get("prev")]) if x and x not in b["refs"]]
            for sk in stale:
                okr, outr, errr = run(["libtv", "node", key, "--left-rm", sk], P)
                print(f"  {'ok ' if okr else 'ERR'} {b['g']} 拆掉旧上一幕视频边 {sk}"
                      + ("" if okr else "：" + (errr or outr).strip()[:120]))
            o["prev"] = None
            print(f"  ok  覆盖 {b['name']}  {key}（提示词＝媒介句＋组号行＋导演稿原文）")
            built[b["g"]] = key
            made.append((b, key))
            continue
        if o.get("run"):
            print(f"  ·  {b['g']} 已生成过视频，不动（要重做请用户点名）")
            continue
        c = ["libtv", "node", "--x", str(b["x"]), "--y", str(b["y"]), "create", b["name"], "-t", "video",
             "-s", f"model={v['model']}", "-s", f"ratio={v['ratio']}", "-s", f"resolution={v['resolution']}",
             "-s", f"duration={b['dur']}", "-s", f"enableSound={v['sound']}",
             "-s", f"modeType={v['modeType']}", "-s", f"count={v['count']}"]
        for r in b["refs"]:
            c += ["--left", r]
        if a.dry:
            vs = "、".join(x["name"] for x in b.get("voices") or [])
            print(f"[dry] {b['name']}  ({b['x']},{b['y']})  {b['dur']}s  refs={len(b['refs'])}  {len(b['prompt'])}字"
                  + (f"  音色:{vs}" if vs else "") + (f"  接 {b['after']} 尾段" if b.get("after") else "  首组")
                  + (f"  表:{b['ref_table'][:40]}…" if b.get("ref_table") else ""))
            continue
        ok, out, err = run(c, P)
        key = ""
        if ok:
            try:
                key = json.loads(out).get("newNodeKey", "")
            except Exception:
                pass
        if not ok:
            print(f"  ERR create {b['name']}: {(err or out).strip()[:200]}")
            failed.append(b["g"])
            continue
        if b.get("after"):
            pk = built.get(b["after"]) or (old.get(b["after"]) or {}).get("node")
            if pk:
                okp, outp, errp = run(["libtv", "node", b["name"], "--left-add", pk], P)
                if not okp:
                    print(f"  ERR {b['g']} 连上一组 {b['after']} 失败：{(errp or outp).strip()[:120]}")
        ptext = render_prompt(b, built, old)
        if ptext is None:
            print(f"  ERR {b['g']} 上一组 {b['after']} 没有节点，提示词里的上一幕换不了")
            failed.append(b["g"]); continue
        ok2, out2, err2 = run(["libtv", "node", b["name"], "--prompt", ptext], P)
        if not ok2:
            print(f"  ERR prompt {b['name']}: {(err2 or out2).strip()[:200]}")
            failed.append(b["g"])
            continue
        print(f"  ok  {b['name']}  {key}")
        built[b["g"]] = key
        made.append((b, key))

    if a.dry:
        print(f"共 {len(todo)} 组（首组 {nh}）；模型 {v['model']} / {v['resolution']} / {v['ratio']} / 声音 {v['sound']}")
        return 0, nh, len(blocks)
    if made:
        run(["libtv", "group", "create", group], P)   # 不存在时补建，避免整批绑定失败
        cmd = ["libtv", "group", group]
        for b, _ in made:
            cmd += ["--node", b["name"]]
        ok, out, err = run(cmd, P)
        print("  bind ok" if ok else "  bind ERR " + (err or out).strip()[:200])

    for b, key in made:
        old[b["g"]] = {"g": b["g"], "name": b["name"], "node": key, "dur": b["dur"], "refs": b["refs"],
                       "voices": b.get("voices") or [], "scene": b["scene"], "head": b["head"],
                       "after": b["after"],
                       "prev": (built.get(b["after"]) if b.get("after") else None),
                       "state": "node_ready", "run": False}
    write_jobs(jf, old, blocks, v, group, md)
    bad, lines = verify_prompts(P, blocks, old)
    for x in lines[:40]:
        print(x)
    print(f"建完复核：{len(blocks) - bad}/{len(blocks)} 组提示词逐字一致")
    if bad or failed:
        print(f"✗ 本集有 {bad} 组提示词不一致、{len(failed)} 组建失败，整集不算完成")
        return 3, nh, len(blocks)
    return 0, nh, len(blocks)



REF_MENTION = re.compile(r"参考图\s*(\d+)\s*是\s*([^，。；\n]+)")

TYPE_CN = {"char": "角色", "scene": "场景", "prop": "道具", "crowd": "群众", "extra": "群众",
           "other": "群演", "blocking": "站位图"}


def ref_label(sid, by_sid):
    """状态号 → 「角色·王楚」这类短标签；补充视角（sid 带 :view）额外标出。"""
    base = sid.split(":", 1)[0]
    a = by_sid.get(base) or {}
    t = TYPE_CN.get(str(a.get("type")), "资产")
    nm = re.split(r"[（(]", (a.get("name") or "").strip())[0] or base
    tag = f"{t}·{nm}"
    if ":" in sid:
        tag += "·补充视角"
    return tag


def render_ref_table(items, by_sid):
    """按实际连边顺序生成一行参考表：
    「参考图1是C001-1（角色·王楚）；参考图2是S001-1（场景·大地亚龙巢穴）。」
    items: [(node_key, sid)]；空表返回 ""。"""
    if not items:
        return ""
    parts = [f"参考图{i}是{sid}（{ref_label(sid, by_sid)}）" for i, (_k, sid) in enumerate(items, 1)]
    return "；".join(parts) + "。"


def check_ref_table(prompt, items):
    """自检：参考表必须存在，条数与顺序要跟实际连边一致。返回 [(级别, 说明)]。"""
    out = []
    if not items:
        return out
    m = re.search(r"^(?:【参考】)?参考图1是.*$", prompt, re.M)
    if not m:
        return [("err", "缺参考表：本组实际连了 %d 张图" % len(items))]
    got = re.findall(r"参考图(\d+)是([^（(]+)", m.group(0))
    if len(got) != len(items):
        out.append(("err", "参考表 %d 条，实际连 %d 张" % (len(got), len(items))))
    for (n, sid), (_k, want) in zip(got, items):
        if sid.strip() != want:
            out.append(("err", "参考图%s 写的是 %s，实际第 %s 张是 %s" % (n, sid.strip(), n, want)))
            break
    return out


def _name_hit(sid, desc, amap_names):
    """描述里是否点到这个状态所属的资产。先全名，再逐段短名（>=2 字）。"""
    for nm in amap_names.get(sid, []):
        if not nm:
            continue
        if nm in desc:
            return True
        for part in re.split(r"[的与和、]", nm):
            part = part.strip()
            if len(part) >= 2 and part in desc:
                return True
        # 场景/道具的口语指代常用名字尾部（「大厅空景」指「血色旅馆大厅」）
        core = re.split(r"[（(]", nm)[0]
        for cut in (4, 3, 2):
            if len(core) >= cut and core[-cut:] in desc:
                return True
    return False


def check_ref_mentions(prompt, sids, amap_names):
    """提示词里的「参考图N是X」必须与这一组实际连的状态一一对上、顺序一致。
    返回 [(级别, 说明)]，级别 err/warn。"""
    out = []
    ms = REF_MENTION.findall(prompt)
    if not ms:
        if sids:
            # 2026-11-28：导演稿直通、稿里不带参考绑定（参考绑定一律由 ⑤ 按 groups.json 重挂，不从稿里恢复）
            # 拿不到每组参考清单。⑤ 不改导演稿，编号缺失降为提示；
            # 写了编号但对不上才硬拦（见下）。
            out.append(("warn", "提示词没写「参考图N是…」编号，本组连了 %d 个状态（%s）；"
                                "按连边顺序交给模型，不改导演稿" % (len(sids), "、".join(sids))))
        return out
    nums = [int(n) for n, _ in ms]
    ordered = []
    for n, desc in sorted(ms, key=lambda x: int(x[0])):
        hit = [sid for sid in sids if sid not in ordered and _name_hit(sid, desc, amap_names)]
        if not hit:
            out.append(("err", "参考图%s 的描述「%s」对不上任何已连状态 %s" % (n, desc.strip()[:24], "、".join(sids))))
        ordered += hit
    if len(nums) != len(set(nums)):
        out.append(("err", "参考图编号有重复：%s" % nums))
    if max(nums) != len(sids):
        out.append(("err", "编号写到 %d，实际连了 %d 个状态（%s）" % (max(nums), len(sids), "、".join(sids))))
    if ordered and ordered != sids:
        out.append(("err", "参考顺序对不上：文字要求 %s，实际连边 %s" % ("、".join(ordered), "、".join(sids))))
    return out

def render_prompt(b, built, old):
    """把上一幕占位符换成上一组的视频节点 key。换不了返回 None（调用方拒建）。
    不能把 {{Mixed N}} 原样写进画布：平台会按序号把它解析成任意节点（实测指到过音色和图）。"""
    after = b.get("after")
    if not after:
        return b["prompt"]
    pk = built.get(after) or (old.get(after) or {}).get("node")
    if not pk:
        return None
    return PREV.sub("{{Node %s}}" % pk, b["prompt"])


def verify_prompts(P, blocks, old):
    """节点里的 prompt 必须和「媒介句＋参考表＋组号行＋导演稿原文」逐字一致。
    返回 (不一致组数, 明细行)。建完自动跑，不靠人工记得加 --verify。"""
    bad = 0
    lines = []
    for b in blocks:
        o = old.get(b["g"]) or {}
        nid = o.get("node")
        if not nid:
            bad += 1
            lines.append(f"  ·  {b['g']} 没建节点")
            continue
        data = read_node(P, nid)
        if not data:
            bad += 1
            lines.append(f"  ERR 读节点 {b['g']} {nid}")
            continue
        got = (data.get("params") or {}).get("prompt") or ""
        pg = b.get("after")
        pn = ((old.get(pg) or {}).get("node") if pg else None) or (o.get("prev") if pg else None)
        want = PREV.sub("{{Node %s}}" % pn, b["prompt"]) if (pg and pn) else b["prompt"]
        # 上一幕占位符写到画布上会被换成具体节点 key；比对时统一成 {{X}}，
        # 再单独核一遍它指向的是不是上一组
        want_n = re.sub(r"\{\{[^}]+\}\}", "{{X}}", want)
        got_n = re.sub(r"\{\{[^}]+\}\}", "{{X}}", got)
        if got_n == want_n:
            ids = re.findall(r"\{\{Node ([^}]+)\}\}", got)
            prev_g = b.get("after")
            prev_node = (old.get(prev_g) or {}).get("node") if prev_g else None
            if ids and prev_node and prev_node not in ids:
                bad += 1
                lines.append(f"  ✗ {b['g']} 上一幕指向 {ids[0][:8]}…，不是 {prev_g} 的 {prev_node[:8]}…")
            continue
        bad += 1
        lines.append(f"  ✗ {b['g']} 不一致：稿 {len(want)} 字 / 节点 {len(got)} 字")
        for x, y in zip(want.split("\n"), got.split("\n")):
            if re.sub(r"\{\{[^}]+\}\}", "{{X}}", x) != re.sub(r"\{\{[^}]+\}\}", "{{X}}", y):
                lines.append("    稿：" + x[:100])
                lines.append("    点：" + y[:100])
    return bad, lines


def write_jobs(jf, old, blocks, v, group, md):
    jobs = [old[b["g"]] for b in blocks if b["g"] in old]
    json.dump({"schema": "manju-mcp-jobs/v1", "kind": "video", "model": v["model"],
               "resolution": v["resolution"], "ratio": v["ratio"], "sound": v["sound"],
               "group": group, "source": os.path.basename(md), "state": "node_ready", "run": False,
               "jobs": jobs},
              io.open(jf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    skipped = sum(j.get("state") == "build_skipped" for j in jobs)
    print(f"\n写回 {jf}：共 {len(jobs)} 组，其中 {skipped} 组隔离跳过；非跳过时长 {sum(j['dur'] for j in jobs if j.get('state') != 'build_skipped')} 秒")


def fix_refs(P, a, blocks, old, jf, v, group, md):
    """图片参考边收敛：节点上只保留本组该连的图。

    口径（v3，2026-12-01）：角色挂该状态的「资产合图」（大头三视图＋全身三视图合并版），
    场景挂 Seedream 终稿（首状态 p3g 清理稿 / 后续状态与补视角 p3b、p2b 直出稿）。旧版分开连的 p3a 面部 / p3a 三视图、以及任何手工加进来又不在
    groups.json 里的图，全部拆掉；缺的补上。不动提示词、不动已出片、不花积分。
    """
    bad = 0
    for b in blocks:
        o = old.get(b["g"]) or {}
        key = o.get("node")
        if not key:
            print(f"  ·  {b['g']} 还没建节点，跳过")
            continue
        data = read_node(P, key)
        if data is None:
            print(f"  ERR {b['g']} 读不到节点 {key}")
            bad += 1
            continue
        cur = [x.get("nodeId") for x in ((data.get("params") or {}).get("imageList") or [])]
        cur = [k for k in dict.fromkeys(cur) if k]
        want = [k for k in dict.fromkeys(b["refs"]) if k]
        drop = [k for k in cur if k not in want]
        need = [k for k in want if k not in cur]
        if not drop and not need:
            print(f"  ok  {b['g']} 参考边已收敛（{len(cur)} 张）")
            continue
        print(f"  ~  {b['g']} 现 {len(cur)} 张 → 目标 {len(want)} 张；拆 {len(drop)}、补 {len(need)}"
              + ("（dry，不写）" if a.dry else ""))
        if a.dry:
            continue
        # 一次命令给多个边：libtv 的 --left-rm / --left-add 都可重复，逐条调用会互相覆盖
        # （2026-12-01 实测：逐条拆完再逐条补，补的边会被平台丢掉，只剩拆完的状态）。
        if drop:
            c = ["libtv", "node", key]
            for k in drop:
                c += ["--left-rm", k]
            ok, out, err = run(c, P)
            if not ok:
                print(f"  ERR {b['g']} 拆 {len(drop)} 条：{(err or out).strip()[:160]}")
                bad += 1
        if need:
            c = ["libtv", "node", key]
            for k in need:
                c += ["--left", k]   # 2026-12-03：--left-add 对图片入边不建边，改 --left（确保）
            ok, out, err = run(c, P)
            if not ok:
                print(f"  ERR {b['g']} 补 {len(need)} 条：{(err or out).strip()[:160]}")
                bad += 1
        # 读回核对：平台偶尔会吞掉刚写的边，不符就再补一次
        time.sleep(0.6)
        again = read_node(P, key)
        if again is not None:
            now = [x.get("nodeId") for x in ((again.get("params") or {}).get("imageList") or [])]
            now = [k for k in dict.fromkeys(now) if k]
            rest = [k for k in want if k not in now]
            if rest:
                c = ["libtv", "node", key]
                for k in rest:
                    c += ["--left", k]
                run(c, P)
                time.sleep(0.6)
                now = [x.get("nodeId") for x in ((read_node(P, key) or {}).get("params") or {}).get("imageList") or []]
                now = [k for k in dict.fromkeys(now) if k]
                rest = [k for k in want if k not in now]
            if set(now) != set(want):
                more = [k for k in now if k not in want]
                print(f"  ERR {b['g']} 收敛后仍不一致：现 {len(now)} 张，目标 {len(want)} 张"
                      f"（多 {len(more)}、少 {len(rest)}）")
                bad += 1
                continue
            print(f"  ok  {b['g']} 参考边已收敛（{len(now)} 张）")
        o["refs"] = want
        # 参考边改过之后参考表可能过期（编号按连边顺序）。跑一次普通建节点（不带 flag）会重写提示词，不花积分。
        if not a.no_refmap:
            print(f"  ·  {b['g']} 参考边已改：建议再跑一次 build_video_nodes（不带 --fix-refs）重写参考表")
    if not a.dry:
        write_jobs(jf, old, blocks, v, group, md)
    return 1 if bad else 0


def attach(P, a, todo, old, blocks, jf, v, group, md):
    """已建节点补音色：--left 确保音频边（已有边不动）。提示词一个字不动，不 run。"""
    failed = 0
    for b in todo:
        o = old.get(b["g"])
        if not o or not o.get("node"):
            print(f"  ·  {b['g']} 还没建节点，跳过（先正常建）")
            continue
        if o.get("run"):
            print(f"  ·  {b['g']} 已生成过视频，不改（要重做请用户点名）")
            continue
        aud = [x["audio"] for x in b.get("voices") or []]
        if not aud:
            continue
        names = "、".join(x["name"] for x in b["voices"])
        if a.dry:
            print(f"[dry] {o['name']}  +音频 {names}")
            continue
        c = ["libtv", "node", o["node"]]
        for r in aud:
            c += ["--left", r]
        ok, out, err = run(c, P)
        if not ok:
            print(f"  ERR {o['name']}: {(err or out).strip()[:200]}")
            failed += 1
            continue
        o["refs"] = list(dict.fromkeys((o.get("refs") or []) + aud))
        o["voices"] = b["voices"]
        print(f"  ok  {o['name']}  +音色 {names}（提示词未改）")
    if not a.dry:
        write_jobs(jf, old, blocks, v, group, md)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
