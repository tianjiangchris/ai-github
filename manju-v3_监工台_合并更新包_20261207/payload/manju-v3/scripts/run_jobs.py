#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按作业文件批量提交 / 收图（本机 CLI，不经过对话搬运提示词）。

用法：
  python run_jobs.py --project <剧目录> --jobs _jobs/p2.json [--n 50] [--create-only]
                     [--poll 180] [--skip-done] [--parallel 4]
流程：pending → 导出提示词 → libtv node create -r → 读节点取 taskId →
      submitted → 轮询 taskInfo → 有 url 即 done 并下载 → 汇总打印。

并发（2026-12-01 用户令）：--parallel N（默认 1=旧串行行为）。
libtv 单条命令内部无并发，真并发靠调用方并行拉起；这里用线程池同时跑 N 条
「create→poll→download」，作业文件写入统一加锁，避免并发写坏 JSON。
"""
import argparse, io, json, os, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.stdout.reconfigure(encoding="utf-8")
PROJ_ARG = None
LIBTV = "libtv"

CWD = None
_FILE_LOCK = threading.Lock()


def sh(args, timeout=180):
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       timeout=timeout, cwd=CWD)
    return p.returncode, p.stdout, p.stderr


def node_json(proj, name):
    rc, out, err = sh([LIBTV, "node", name, "-p", proj])
    if rc != 0:
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def save_jobs(jf, d):
    with _FILE_LOCK:
        tmp = jf + ".tmp"
        json.dump(d, io.open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        os.replace(tmp, jf)


def create_node(proj, job):
    tmpdir = os.path.join(os.path.dirname(os.path.abspath(job["_jobs_path"])), "tmp")
    os.makedirs(tmpdir, exist_ok=True)
    pf = os.path.join(tmpdir, job["name"] + ".txt")
    io.open(pf, "w", encoding="utf-8", newline="\n").write(job["prompt"])
    prompt = io.open(pf, encoding="utf-8").read()

    params = job.get("params") or {}
    model = job.get("model_name") or {
        "lib-image-2.5-s": "Lib Image 2.5 Pro",
        "lib-image-2.6-s": "Lib Image 2.6 Pro",
        "doubao-seedream-5-5": "Seedream 5.5",
        "doubao-seedream-5-0-pro": "Seedream 5.0 Pro",
    }.get(job.get("model"), job.get("model"))

    args = [LIBTV, "node", "create", job["name"], "-p", proj, "-t", "image",
            "--prompt", prompt, "-s", "model=" + str(model)]
    for k in ("quality", "resolution", "ratio", "count"):
        if k in params:
            args += ["-s", f"{k}={params[k]}"]
    if "x" in job:
        args += ["--x", str(int(job["x"]))]
    if "y" in job:
        args += ["--y", str(int(job["y"]))]
    if job.get("refs"):
        args += ["-s", "modeType=image2image"]
        for r in job["refs"][:int(job.get("max_refs") or 4)]:   # p4s 站位图写 max_refs=10（Seedream 5.5 上限）
            if isinstance(r, dict):
                r = r.get("node_id") or r.get("name")
            if r:
                args += ["--left", str(r)]
    args.append("-r")
    rc, out, err = sh(args, timeout=300)
    if rc != 0:
        return None, (err or out)[-500:]
    return node_json(proj, job["name"]), ""


def submit_one(canvas, j):
    """单条提交：返回 (name, node_id, task_id, err)。"""
    try:
        node, err = create_node(canvas, j)
    except Exception as e:  # 线程里不能把异常丢出去
        return j["name"], None, None, "创建异常：" + str(e)[:300]
    if not node:
        return j["name"], None, None, "创建失败：" + err
    ti = (node.get("data") or {}).get("taskInfo") or {}
    return j["name"], node.get("nodeKey"), ti.get("taskId"), ""


def poll_one(canvas, j, proj):
    """单条轮询：返回 (name, state, url, err, out)。state: done/failed/wait"""
    try:
        node = node_json(canvas, j["name"])
    except Exception as e:
        return j["name"], "wait", None, str(e)[:200], None
    if not node:
        return j["name"], "wait", None, "", None
    data = node.get("data") or {}
    url = data.get("url") or []
    if isinstance(url, str):
        url = [url]
    if url:
        return j["name"], "done", url, "", j.get("out") or ("03_设定图/%s.png" % j["name"])
    ti = data.get("taskInfo") or {}
    if ti.get("status") == 3 or ti.get("errorMsg"):
        return j["name"], "failed", None, str(ti.get("errorMsg"))[:200], None
    return j["name"], "wait", None, "", None


def fetch_all(proj, out, urls):
    """count>1（画报一次两张）时全部取回：第一张落 out，其余落 <out>_2.png、_3.png…；返回实际路径列表。"""
    stem, ext = os.path.splitext(out)
    paths = []
    for i, u in enumerate(urls):
        o = out if i == 0 else f"{stem}_{i + 1}{ext}"
        dst = os.path.join(proj, o.replace("\\", "/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        sh([sys.executable, "-I", "-X", "utf8",
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_jobs.py"),
            "fetch", "--project", proj, "--out", o, "--url", u], timeout=300)
        paths.append(o)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--poll", type=int, default=240)
    ap.add_argument("--only", default="", help="逗号分隔的 sid，只跑这些")
    ap.add_argument("--create-only", action="store_true")
    ap.add_argument("--parallel", type=int, default=1,
                    help="并发数（默认 1=串行；建议 3–6，libtv 单命令内部无并发）")
    a = ap.parse_args()

    global CWD
    proj = a.project
    CWD = proj
    cfg = json.load(io.open(os.path.join(proj, "_config.json"), encoding="utf-8"))
    canvas = cfg.get("libtv_project") or a.project
    jf = a.jobs if os.path.isabs(a.jobs) else os.path.join(proj, a.jobs)
    d = json.load(io.open(jf, encoding="utf-8"))
    want = set(x.strip() for x in a.only.split(",") if x.strip())

    workers = max(1, int(a.parallel))
    by_name = {}
    for j in d["jobs"]:
        j["_jobs_path"] = jf
        by_name[j["name"]] = j

    pend = [j for j in d["jobs"] if j.get("state") == "pending" and (not want or j["sid"] in want)]
    pend = pend[: a.n]
    if not pend:
        print("没有待提交作业，改为轮询在途")

    done, failed = [], []

    # ---- 提交（并发 create） ----
    if workers > 1 and len(pend) > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(submit_one, canvas, j) for j in pend]
            for fut in as_completed(futs):
                name, node_id, task_id, err = fut.result()
                j = by_name[name]
                if not node_id:
                    j["state"] = "failed"
                    failed.append((name, err))
                    print(f"  ✗ 创建失败 {name}: {err[:160]}")
                else:
                    j["node_id"] = node_id
                    j["task_id"] = task_id
                    j["state"] = "submitted"
                    print(f"  提交 {name} node={node_id} task={task_id}")
                save_jobs(jf, d)
    else:
        for j in pend:
            node, err = create_node(canvas, j)
            if not node:
                failed.append((j["name"], "创建失败：" + err))
                continue
            ti = (node.get("data") or {}).get("taskInfo") or {}
            j["node_id"] = node.get("nodeKey")
            j["task_id"] = ti.get("taskId")
            j["state"] = "submitted"
            save_jobs(jf, d)
            print(f"  提交 {j['name']} node={j['node_id']} task={j['task_id']}")

    if a.create_only:
        print(f"只建节点：{len(pend)} 条")
        return 0

    # ---- 轮询（并发 poll） ----
    deadline = time.time() + a.poll
    while time.time() < deadline:
        submitted = [j for j in d["jobs"] if j.get("state") == "submitted"]
        if not submitted:
            break
        if workers > 1 and len(submitted) > 1:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(poll_one, canvas, j, proj) for j in submitted]
                for fut in as_completed(futs):
                    name, state, url, err, out = fut.result()
                    j = by_name[name]
                    if state == "done":
                        out = out or ("03_设定图/%s.png" % name)
                        paths = fetch_all(proj, out, url)
                        j["state"] = "done"
                        j["url"] = url[0]
                        if len(url) > 1:
                            j["urls"], j["outs"] = url, paths
                        save_jobs(jf, d)
                        done.append(name)
                        print(f"  ✓ {name} → {'、'.join(paths)}")
                    elif state == "failed":
                        j["state"] = "failed"
                        save_jobs(jf, d)
                        failed.append((name, err))
        else:
            for j in submitted:
                name, state, url, err, out = poll_one(canvas, j, proj)
                if state == "done":
                    out = out or ("03_设定图/%s.png" % name)
                    paths = fetch_all(proj, out, url)
                    j["state"] = "done"
                    j["url"] = url[0]
                    if len(url) > 1:
                        j["urls"], j["outs"] = url, paths
                    save_jobs(jf, d)
                    done.append(name)
                    print(f"  ✓ {name} → {'、'.join(paths)}")
                elif state == "failed":
                    j["state"] = "failed"
                    save_jobs(jf, d)
                    failed.append((name, err))
        if not [j for j in d["jobs"] if j.get("state") == "submitted"]:
            break
        time.sleep(10)

    print(f"完成 {len(done)}，失败 {len(failed)}（并发 {workers}）")
    for n, e in failed:
        print("  ✗", n, e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
