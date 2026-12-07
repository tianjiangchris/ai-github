#!/usr/bin/env python3
"""流程⑤b 跑视频：场次首组并发，场次内各组接上一组尾段串行（v2.1，2026-11-12 用户定）。

前提：build_video_nodes.py 已把全剧节点建好（提示词＝媒介句＋组号行＋导演稿原文）。

排程：
  - 作业里 head=True 的组（稿里没写上一幕行）不等任何组，第一波一起提交；
  - after=G0x 的组等同集 G0x 出片后才跑。跑之前：
      1) 下载 G0x 成片到 $P/08_成片/EP<两位>/；
      2) ffmpeg 截最后 --tail 秒（缺省 3 秒）到 $P/08_成片/_尾段/；
      3) libtv upload 到画布分组「上一幕尾段」，拿到小视频节点 key；
      4) 先 --left-add 连边，再把 prompt 里的 {{Mixed N}}/{{G0x}} 占位符换成 {{Node <尾段key>}}
         （只换占位符本身，其他字一个不动；顺序不能反，{{Node}} 必须先有边）；
      5) libtv node <key> --run。
  - 同时在跑的组数不超过 --max（缺省 0 = 不限：账号是无限并发档，2026-11-27 用户定）。
  - 一组没出片不再直接判失败（2026-11-26）：
      * --run 只等 180 秒把提交发出去，之后自己轮询节点 --wait-min（缺省 25 分钟）；
      * 到点还在生成 → 作业保持 pending（run=true），依赖组记 blocked，不重发；
      * 下一轮 --go 先读节点认领：有片就是有片，然后自动放行 blocked 的下游组；
      * 额度（resource）是硬失败，不重试，记进最终问题清单。
      * 审核（policy）不重试（2026-12-03 用户令）：删节点按 SKILL「审核拦截改写」重建（build_video_nodes --only Gxx，
        参考重新注册）后再跑；重建后仍拒才改稿（06_分镜/_审核改写/EPxx-Gxx.md）。本脚本只标 run_failed +
        error_kind=policy，不自行改词、不自动重提。
    这一整套是幂等的：反复跑 --go 直到报告里没有 pending / blocked，不需要手改作业文件。

停点：缺省只打印计划，不花积分。用户点头后加 --go 才真跑。
已出片的组（run=True）一律不动；要重做由用户点名，用 --redo EP01-G03（会连带它后面同场次的组）。

用法：
  python -I run_videos.py --project "$P"                      # 全剧计划（不跑）
  python -I run_videos.py --project "$P" --heads-only         # 只看第一波
  python -I run_videos.py --project "$P" --go                 # 全剧跑
  python -I run_videos.py --project "$P" --ep 1-3 --go --max 6
  python -I run_videos.py --project "$P" --only EP01-G01,EP02-G01 --go
退出码：0 全部完成；1 有组失败或挂起；2 配置缺失
"""
import argparse, glob, io, json, os, re, shutil, subprocess, sys, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_video_nodes import PREV, ep_list, read_node, node_video   # noqa: E402
import layout as LAY  # noqa: E402

TAIL_GROUP = "上一幕尾段"
FF_DIRS = [r"C:\ffmpeg7.1.1\bin"]
LOCK = threading.Lock()


def log(msg):
    with LOCK:
        print(time.strftime("%H:%M:%S ") + msg, flush=True)


def tool(name):
    p = shutil.which(name)
    if p:
        return p
    for d in FF_DIRS:
        f = os.path.join(d, name + ".exe")
        if os.path.isfile(f):
            return f
    sys.exit(f"找不到 {name}：截尾段要用 ffmpeg/ffprobe")


def run(c, P, timeout=None):
    """timeout：只用于「触发」类调用，超时不等于任务失败（提交可能已经发出）。"""
    try:
        r = subprocess.run(c, cwd=P, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        return r.returncode == 0, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired as e:
        return False, (e.stdout or "") if isinstance(e.stdout, str) else "", \
            f"TRIGGER_TIMEOUT {timeout}s（提交可能已发出，转自轮询）"


POLICY_KEYS = ("审核", "违规", "敏感", "安全策略", "moderation", "nsfw", "safety", "policy",
               "content_filter", "content filter")
RESOURCE_KEYS = ("1200000136", "算力", "权益", "额度", "余额", "积分", "quota", "insufficient", "credit")


def classify(msg):
    """timeout 是可以后续自动认领的软失败；policy 交给主会话按「审核拦截改写」删节点重建（2026-12-03 用户令，不重试）；resource 是硬失败。"""
    low = (msg or "").lower()
    if any(k.lower() in low for k in POLICY_KEYS):
        return "policy"
    if any(k in (msg or "") for k in RESOURCE_KEYS):
        return "resource"
    if "trigger_timeout" in low or "轮询超时" in (msg or "") or "未出终态" in (msg or ""):
        return "timeout"
    return "other"


def find_key(o):
    if isinstance(o, dict):
        for k in ("newNodeKey", "nodeKey", "key", "id"):
            if isinstance(o.get(k), str) and len(o[k]) >= 8:
                return o[k]
        for v in o.values():
            k = find_key(v)
            if k:
                return k
    if isinstance(o, list):
        for v in o:
            k = find_key(v)
            if k:
                return k
    return ""


class Board:
    """全剧作业：(ep, g) → job；按集写回 _jobs/ep<两位>_video.json。"""

    def __init__(self, P, eps):
        self.P, self.files, self.jobs = P, {}, {}
        for ep in eps:
            f = os.path.join(P, "_jobs", f"ep{ep:02d}_video.json")
            if not os.path.isfile(f):
                continue
            d = json.load(io.open(f, encoding="utf-8"))
            self.files[ep] = (f, d)
            for j in d.get("jobs", []):
                if "head" not in j:
                    sys.exit(f"{f} 是旧版作业（没有 head/after）：先跑一遍 "
                             f"build_video_nodes.py --ep {ep}，把排程信息补上")
                self.jobs[(ep, j["g"])] = j

    def save(self, ep):
        with LOCK:
            f, d = self.files[ep]
            tmp = f + ".tmp"
            json.dump(d, io.open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            os.replace(tmp, f)

    def tag(self, k):
        return f"EP{k[0]:02d}-{k[1]}"


def dependency_skips(jobs, failed):
    """返回因 failed 前置组而不能运行的同集传递下游。"""
    skipped = set()
    changed = True
    while changed:
        changed = False
        for k, job in jobs.items():
            aft = job.get("after")
            if aft and (k[0], aft) in failed | skipped and k not in failed and k not in skipped:
                skipped.add(k)
                changed = True
    return skipped


def fetch(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=900) as r, open(dest + ".part", "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(dest + ".part", dest)


def ensure_group(P, proj):
    ok, out, err = run(["libtv", "group", "list"] + proj, P)
    try:
        names = {g.get("name") for g in json.loads(out).get("groups", [])}
    except Exception:
        sys.exit("libtv group list 读不出来：" + (err or out)[:300])
    if TAIL_GROUP not in names:
        ok, out, err = run(["libtv", "group", "create", TAIL_GROUP] + proj, P)
        if not ok:
            sys.exit(f"建分组「{TAIL_GROUP}」失败：" + (err or out)[:300])


class Runner:
    def __init__(self, P, board, a, proj):
        self.P, self.B, self.a, self.proj = P, board, a, proj
        self.ffmpeg, self.ffprobe = tool("ffmpeg"), tool("ffprobe")
        self.slot = len(glob.glob(os.path.join(P, "08_成片", "_尾段", "*.mp4")))

    def video_file(self, k):
        return os.path.join(self.P, "08_成片", f"EP{k[0]:02d}", f"EP{k[0]:02d}_{k[1]}.mp4")

    def tail(self, pk):
        """上一组成片 → 尾段小视频节点 key。已截过且源片没变就复用。"""
        pj = self.B.jobs[pk]
        if pj.get("tail_node") and pj.get("tail_src") == pj.get("url"):
            return pj["tail_node"]
        src = self.video_file(pk)
        if not os.path.isfile(src):
            fetch(pj["url"], src)
        r = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "csv=p=0", src], capture_output=True, text=True)
        dur = float((r.stdout or "0").strip() or 0)
        sec = min(self.a.tail, dur) if dur > 0 else self.a.tail
        dst = os.path.join(self.P, "08_成片", "_尾段", f"EP{pk[0]:02d}_{pk[1]}_尾{sec:g}s.mp4")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        # 重编码而不是 -c copy：copy 只能从关键帧切，开头可能多出一截或花屏
        r = subprocess.run([self.ffmpeg, "-y", "-v", "error", "-sseof", f"-{sec}", "-i", src,
                            "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-movflags", "+faststart", dst], capture_output=True, text=True)
        if r.returncode != 0 or not os.path.isfile(dst):
            raise RuntimeError("ffmpeg 截尾失败：" + (r.stderr or "")[-300:])
        name = f"{self.B.tag(pk)} 尾{sec:g}s"
        with LOCK:
            x, ty = LAY.final_slot(self.P, f"{self.B.tag(pk)} 尾{sec:g}s")   # 成片区，固定占位
            self.slot += 1
        if pj.get("tail_node"):
            name += f"·{time.strftime('%H%M%S')}"     # 画布不许重名
        ok, out, err = run(["libtv", "upload", name, "-f", dst, "-t", "video", "-g", TAIL_GROUP,
                            "--x", str(x), "--y", str(ty)] + self.proj, self.P)
        key = ""
        try:
            key = find_key(json.loads(out))
        except Exception:
            pass
        if not ok or not key:
            raise RuntimeError("上传尾段失败：" + (err or out)[:300])
        pj.update({"tail_node": key, "tail_src": pj.get("url"), "tail_file": os.path.relpath(dst, self.P)})
        self.B.save(pk[0])
        return key

    def link_prev(self, k):
        """接上一幕：先连尾段边，再换占位符。"""
        j = self.B.jobs[k]
        pk = (k[0], j["after"])
        tk = self.tail(pk)
        data = read_node(self.P, j["node"]) or {}
        prompt = (data.get("params") or {}).get("prompt") or ""
        old = j.get("prev") if j.get("prev") != tk else None
        # 顺序：连新边 → 写提示词（只换占位符/旧尾段引用本身）→ 拆旧边
        ok, out, err = run(["libtv", "node", j["node"], "--left-add", tk], self.P)
        if not ok:
            raise RuntimeError("连尾段边失败：" + (err or out)[:300])
        new = prompt
        if old and "{{Node %s}}" % old in new:
            new = new.replace("{{Node %s}}" % old, "{{Node %s}}" % tk)
        if PREV.search(new):
            new = PREV.sub("{{Node %s}}" % tk, new)
            if "{{Node %s}}" % tk not in new:
                raise RuntimeError("提示词里有上一幕占位符却换不掉："
                                   f"先 build_video_nodes.py --ep {k[0]} 覆盖一遍，再 --verify")
        if new != prompt:
            ok, out, err = run(["libtv", "node", j["node"], "--prompt", new], self.P)
            if not ok:
                raise RuntimeError("写回提示词失败：" + (err or out)[:300])
        else:
            log("  · 提示词里没有上一幕占位符（导演稿直通），只连尾段边")
        if old:
            run(["libtv", "node", j["node"], "--left-rm", old], self.P)
        j["prev"] = tk
        self.B.save(k[0])
        log(f"  ↳ {self.B.tag(k)} 接上 {self.B.tag(pk)} 尾段 {tk}")

    def poll(self, key, before, deadline):
        """自己轮询节点，不依赖 CLI 的 20 分钟上限。

        返回 (url, reason)：ok=出片；running=到点还在生成；ended=没任务也没成片。
        """
        while True:
            url, loading = node_video(read_node(self.P, key))
            if url and url != before:
                return url, "ok"
            if not loading:
                return "", "ended"
            if time.time() > deadline:
                return "", "running"
            time.sleep(20)

    def go(self, k):
        j = self.B.jobs[k]
        if j.get("after"):
            self.link_prev(k)
        j.update({"state": "running", "run": True, "started": time.strftime("%Y-%m-%d %H:%M:%S")})
        j.pop("error", None)
        j.pop("error_kind", None)
        self.B.save(k[0])
        t0 = time.time()
        before = node_video(read_node(self.P, j["node"]))[0]   # 重做时节点上还挂着旧片
        # 触发：CLI 的 --run 会自己阻塞轮询到 20 分钟；这里只等它把提交发出去
        ok, out, err = run(["libtv", "node", j["node"], "--run"], self.P,
                           timeout=self.a.trigger_timeout)
        msg = (err or out).strip()
        url, reason = self.poll(j["node"], before, time.time() + self.a.wait_min * 60)
        if not url:
            if reason == "running":
                # 平台还在生成：不判失败、不重发。下一轮 --go 自动认领
                j.update({"state": "pending", "run": True, "error_kind": "timeout",
                          "error": f"平台还在生成（已等 {self.a.wait_min} 分钟），下一轮自动认领，不重复提交",
                          "minutes": round((time.time() - t0) / 60, 1)})
                log(f"  … {self.B.tag(k)} 还没出终态，挂起等自动认领（不重发）")
                self.B.save(k[0])
                return False
            kind = classify(msg)
            j["wait_n"] = j.get("wait_n", 0) + 1
            if kind in ("policy", "resource") or j["wait_n"] >= 2:
                j.update({"state": "run_failed", "error_kind": kind,
                          "error": (msg or "平台没有返回成片")[-300:],
                          "minutes": round((time.time() - t0) / 60, 1)})
                log(f"  ✗ {self.B.tag(k)} {kind}：{msg[-160:]}")
                if kind == "policy":
                    log("    ↳ 审核不通过：不重试。删节点重建（build_video_nodes --only …，参考重新注册）后再跑；见 references/11_审核拦截改写.md")
            else:
                j.update({"state": "pending", "run": True, "error_kind": kind,
                          "error": (msg or "平台没有返回成片")[-300:],
                          "minutes": round((time.time() - t0) / 60, 1)})
                log(f"  … {self.B.tag(k)} 本轮没结果（{kind}），下一轮再查，不重发")
            self.B.save(k[0])
            return False
        j.update({"url": url, "state": "generated", "minutes": round((time.time() - t0) / 60, 1)})
        j.pop("error", None)
        j.pop("error_kind", None)
        j.pop("wait_n", None)
        self.B.save(k[0])
        if url and self.a.download:
            try:
                fetch(url, self.video_file(k))
            except Exception as e:
                log(f"  ⚠ {self.B.tag(k)} 下载成片失败（不影响后续）：{e}")
        return bool(url)


def gate_check(P, ep, g, node, prompt):
    """放行门禁单组校验：→ (ok, why)。

    凭据由 video_gate.py --pass 写；指纹覆盖参考图节点 id、音色音频节点 id 与提示词。
    这四项里任何一项在放行之后被改过，凭据立即失效——不重审就起不了片。
    """
    from video_gate import group_fp
    gp = os.path.join(P, "_jobs", f"ep{ep:02d}_gate.json")
    gd = {}
    if os.path.isfile(gp):
        try:
            gd = json.load(io.open(gp, encoding="utf-8"))
        except Exception:
            gd = {}
    rec = (gd.get("groups") or {}).get(g)
    if not rec:
        return False, f"没有放行凭据（先跑 video_gate.py --ep {ep} --pass）"
    # 2026-12-02：放行凭据之外，预检凭据也得还有效（分组/总表/导演稿/告警说明改过就作废）
    from video_gate import preflight_cert_ok
    pre_ok, pre_why = preflight_cert_ok(P, ep, {str(g).upper()})
    if not pre_ok:
        return False, pre_why
    if not node:
        return False, "还没有节点"
    data = read_node(P, node)
    if data is None:
        return False, "读不到节点，无法核验绑定"
    # 2026-12-03：作业记录里没有 prompt 时（build_video_nodes 从来不写这个字段），
    # 以前这里拿空串去算指纹，和 video_gate 用导演稿原文算出来的指纹永远对不上——
    # 五百世 EP04 24 组因此全被判「放行后提示词被改过」。改用节点上真实的那份提示词：
    # 它被谁改过，算出来的指纹仍然会对不上，门禁该拦的照样拦。
    if not prompt:
        prompt = (data.get("params") or {}).get("prompt") or ""
    ids = [x.get("nodeId") for x in ((data.get("params") or {}).get("imageList") or []) if x.get("nodeId")]
    auds = [x.get("nodeId") for x in ((data.get("params") or {}).get("audioList") or []) if x.get("nodeId")]
    if group_fp(g, prompt or "", ids, auds) != rec.get("fp"):
        return False, "放行后节点上的参考/音色/提示词被改过，凭据失效（重跑 video_gate.py --pass）"
    return True, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--ep", default="all", help="1 / 1-3 / 1,3,5 / all（按 _jobs/ep*_video.json）")
    ap.add_argument("--only", default="", help="EP01-G01,EP02-G03 只跑这些（它们的前置组必须已出片或也在单子里）")
    ap.add_argument("--heads-only", action="store_true", help="只跑第一波（场次首组）")
    ap.add_argument("--redo", default="", help="用户点名重做：EP01-G03，连带它后面同场次的组")
    ap.add_argument("--max", type=int, default=0, help="同时在跑的组数上限；0 = 不限（缺省）")
    ap.add_argument("--tail", type=float, default=3.0, help="上一幕尾段秒数")
    ap.add_argument("--retry", type=int, default=0, choices=[0, 1, 2], help="保留参数：超时不再判失败，硬失败（审核/额度）一律不重试")
    ap.add_argument("--wait-min", type=int, default=25, help="触发后自己轮询节点的分钟数，到点没终态就挂起等下一轮认领（不重发）")
    ap.add_argument("--trigger-timeout", type=int, default=180, help="只等 --run 把提交发出去的秒数；超时不判失败")
    ap.add_argument("--no-download", dest="download", action="store_false", help="出片后不下载到 08_成片")
    ap.add_argument("--go", action="store_true", help="真跑（花积分）。不加只打印计划")
    a = ap.parse_args()

    P = os.path.abspath(a.project)
    eps = ep_list(a.ep, P)
    B = Board(P, eps)
    if not B.jobs:
        sys.exit("没有视频作业：先跑 build_video_nodes.py 建节点")

    # 用户点名重做：本组 + 同场次后续组恢复成未跑
    redo = set()
    for t in [x.strip().upper() for x in a.redo.replace("，", ",").split(",") if x.strip()]:
        m = re.match(r"EP(\d+)-(G\d+)$", t)
        if not m or (int(m.group(1)), m.group(2)) not in B.jobs:
            sys.exit(f"--redo {t} 对不上作业（写成 EP01-G03）")
        k = (int(m.group(1)), m.group(2))
        chain = [k]
        while True:
            nxt = [x for x, j in B.jobs.items() if x[0] == chain[-1][0] and j.get("after") == chain[-1][1]]
            if not nxt:
                break
            chain.append(nxt[0])
        print("重做（用户点名）：" + " → ".join(B.tag(x) for x in chain))
        redo.update(chain)
        if a.go:
            for x in chain:
                B.jobs[x].update({"run": False, "state": "node_ready", "url": ""})
                B.save(x[0])

    # 认领：跑到一半被打断、平台迟到出片、上一轮判了超时——读节点，有片就是有片，不重发不花积分
    for k, j in B.jobs.items():
        if k in redo or not j.get("node") or j.get("url"):
            continue
        url, loading = node_video(read_node(P, j["node"]))
        if url:
            j.update({"run": True, "state": "generated", "url": url, "adopted": True})
            j.pop("error", None)
            j.pop("error_kind", None)
            j.pop("blocked_by", None)
            j.pop("wait_n", None)
            if a.go:
                B.save(k[0])
            print(f"  ·  {B.tag(k)} 节点上已有成片，认领（不重跑）")
        elif loading and j.get("state") in ("run_failed", "pending", "blocked", "run_skipped"):
            j.update({"state": "pending", "run": True, "error_kind": "timeout"})
            if a.go:
                B.save(k[0])
            print(f"  ·  {B.tag(k)} 平台上还在生成，转 pending 等认领")

    # 软失败（超时/其他）与"依赖跳过"都是可恢复的：前置组一出片就自动放行
    hard = {k for k, j in B.jobs.items()
            if j.get("state") == "build_skipped"
            or (j.get("state") == "run_failed" and j.get("error_kind") in ("policy", "resource"))}
    for k, j in B.jobs.items():
        if j.get("state") in ("blocked", "run_skipped") and not j.get("url"):
            aft = j.get("after")
            if not aft or (k[0], aft) not in hard:
                j.update({"state": "node_ready", "run": False})
                j.pop("blocked_by", None)
                j.pop("error", None)
                if a.go:
                    B.save(k[0])

    done = {k for k, j in B.jobs.items() if j.get("run") and j.get("url") and k not in redo}
    pending = [k for k, j in B.jobs.items()
               if (not j.get("run") or k in redo) and j.get("state") not in ("run_failed", "build_skipped")
               and k not in hard]
    want = {x.strip().upper() for x in a.only.replace("，", ",").split(",") if x.strip()}
    if want:
        pending = [k for k in pending if B.tag(k).upper() in want]
    if a.heads_only:
        pending = [k for k in pending if B.jobs[k]["head"]]
    pending.sort()

    blocked = []
    for k in pending:
        aft = B.jobs[k].get("after")
        if aft and (k[0], aft) not in done and (k[0], aft) not in pending:
            blocked.append(k)
    plan = [k for k in pending if k not in blocked]
    # 前置组被挡住的，后面也挡
    changed = True
    while changed:
        changed = False
        for k in list(plan):
            aft = B.jobs[k].get("after")
            if aft and (k[0], aft) in blocked:
                plan.remove(k)
                blocked.append(k)
                changed = True

    # 放行门禁（2026-12-01 用户令：最严格、无法绕行）。--only / --heads-only / --max / --redo
    # 走的是同一道门：没有 _jobs/ep<xx>_gate.json、或放行后节点上任何一条参考/音色边被改过，本轮不提交。
    # 故意不提供跳过开关——要跑就先让 video_gate.py 全过再 --pass。
    gate_bad, keep = [], []
    for k in plan:
        j = B.jobs[k]
        ok, why = gate_check(P, k[0], k[1], j.get("node") or "", j.get("prompt") or "")
        if ok:
            keep.append(k)
        else:
            gate_bad.append((k, why))
    if gate_bad:
        print(f"\n⛔ 放行门禁拦下 {len(gate_bad)} 组，本轮不提交：")
        for k, why in gate_bad:
            print(f"  ✗ {B.tag(k)}：{why}")
        if a.go:
            for k, why in gate_bad:
                B.jobs[k].update({"run": False, "state": "blocked", "blocked_by": "gate", "error": why})
                B.save(k[0])
    plan = keep

    wave1 = [k for k in plan if not B.jobs[k].get("after") or (k[0], B.jobs[k]["after"]) in done]
    secs = sum(B.jobs[k]["dur"] for k in plan)
    cap = a.max if a.max > 0 else max(1, len(plan))
    print(f"计划：{len(plan)} 组，合计 {secs} 秒成片；第一波并发 {len(wave1)} 组（同时最多 "
          + (f"{a.max} 个" if a.max > 0 else "不限") + "）")
    print("  第一波：" + ("、".join(B.tag(k) for k in wave1) or "无"))
    for k in plan:
        if k not in wave1:
            print(f"  {B.tag(k)}  等 {B.tag((k[0], B.jobs[k]['after']))} 出片 → 截尾 {a.tail:g}s → 接上 → 跑")
    for k in blocked:
        pk = (k[0], B.jobs[k]["after"])
        why = "审核拦截/隔离" if pk in hard else "还没出片"
        print(f"  挂起 {B.tag(k)}：前置组 {B.tag(pk)} {why}，本轮不跑（出片后下一轮自动接上）")
        if a.go:
            B.jobs[k].update({"run": False, "state": "blocked", "blocked_by": B.tag(pk)})
            B.save(k[0])
    if not a.go:
        print("\n只是计划，没有花积分。确认后加 --go 真跑")
        return 0
    if not plan:
        return 1 if blocked else 0

    cf = os.path.join(P, "_config.json")
    pid = (json.load(io.open(cf, encoding="utf-8")).get("libtv_project") if os.path.isfile(cf) else None) or ""
    proj = ["-p", pid] if pid else []
    if any(B.jobs[k].get("after") for k in plan):
        ensure_group(P, proj)
    R = Runner(P, B, a, proj)

    left, failed, skipped_runtime, unavailable, running = list(plan), [], [], set(), {}
    pending_wait = []
    with ThreadPoolExecutor(max_workers=cap) as ex:
        while left or running:
            for k in list(left):
                if len(running) >= cap:
                    break
                aft = B.jobs[k].get("after")
                pk = (k[0], aft) if aft else None
                if pk and pk in unavailable:
                    left.remove(k)
                    skipped_runtime.append(k)
                    unavailable.add(k)
                    B.jobs[k].update({"run": False, "state": "blocked", "blocked_by": B.tag(pk),
                                      "error": f"依赖前置组 {B.tag(pk)} 未出片，本轮挂起"})
                    B.save(k[0])
                    log(f"  挂起 {B.tag(k)}：依赖组 {B.tag(pk)} 未出片（下一轮自动接上）")
                    continue
                if pk and not B.jobs[pk].get("url"):
                    continue
                left.remove(k)
                log(f"▶ {B.tag(k)}  {B.jobs[k]['dur']}s" + (f"（接 {B.tag(pk)}）" if pk else "（首组）"))
                running[ex.submit(R.go, k)] = k
            if not running:
                break
            fin, _ = wait(list(running), return_when=FIRST_COMPLETED)
            for f in fin:
                k = running.pop(f)
                try:
                    ok = f.result()
                except Exception as e:
                    ok = False
                    B.jobs[k].update({"state": "run_failed", "error": str(e)[:300]})
                    B.save(k[0])
                    log(f"  ✗ {B.tag(k)}：{e}")
                if ok:
                    log(f"✓ {B.tag(k)} 出片（{B.jobs[k].get('minutes')} 分钟）")
                elif B.jobs[k].get("state") == "pending":
                    pending_wait.append(k)
                    unavailable.add(k)
                else:
                    failed.append(k)
                    unavailable.add(k)
    print(f"\n完成 {len(plan) - len(failed) - len(skipped_runtime) - len(pending_wait)} 组，"
          f"失败 {len(failed)} 组，挂起 {len(skipped_runtime) + len(pending_wait)} 组")
    if failed:
        print("  硬失败（审核/额度/平台明确报错，不自动重试）：" + "、".join(B.tag(k) for k in failed))
    if pending_wait:
        print("  等平台出片（已提交，不重发）：" + "、".join(B.tag(k) for k in pending_wait)
              + "\n  → 过几分钟再跑一次同一条 --go，会自动认领并放行下游；不需要人工改作业文件")
    if skipped_runtime:
        print("  依赖挂起（前置出片后自动接上）：" + "、".join(B.tag(k) for k in skipped_runtime))
    print("硬失败不自动换参考重跑；记录进 08_成片/_核对，等用户点名 --redo")
    return 1 if failed or skipped_runtime or pending_wait or blocked else 0


if __name__ == "__main__":
    sys.exit(main())
