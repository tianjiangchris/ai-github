#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对账：画布上已有同名节点但作业仍是 pending/submitted 的，认领它（不重提、不扣费），有图就下载。"""
import io, json, os, subprocess, sys

sys.stdout.reconfigure(encoding="utf-8")


def sh(a, cwd=None):
    p = subprocess.run(a, capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def main():
    P = sys.argv[1]
    jf = sys.argv[2] if os.path.isabs(sys.argv[2]) else os.path.join(P, sys.argv[2])
    cfg = json.load(io.open(os.path.join(P, "_config.json"), encoding="utf-8"))
    canvas = cfg["libtv_project"]
    d = json.load(io.open(jf, encoding="utf-8"))
    rc, out, err = sh(["libtv", "node", "list", "-p", canvas], cwd=P)
    nodes = json.loads(out)
    by_name = {n.get("name"): n for n in (nodes.get("nodes") or nodes.get("items") or [])}

    adopted, got = 0, 0
    for j in d["jobs"]:
        if j.get("state") not in ("pending", "submitted"):
            continue
        n = by_name.get(j["name"])
        if not n:
            continue
        rc, out2, err2 = sh(["libtv", "node", j["name"], "-p", canvas], cwd=P)
        if rc != 0:
            continue
        nd = json.loads(out2)["data"]
        ti = nd.get("taskInfo") or {}
        url = nd.get("url") or []
        if isinstance(url, str):
            url = [url]
        j["node_id"] = n.get("id")
        j["task_id"] = ti.get("taskId")
        if url:
            outpath = j.get("out") or ("03_设定图/%s.png" % j["name"])
            dst = os.path.join(P, outpath.replace("\\", "/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            sh([sys.executable, "-I", "-X", "utf8",
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_jobs.py"),
                "fetch", "--project", P, "--out", outpath, "--url", url[0]], cwd=P)
            j["state"] = "done"
            j["url"] = url[0]
            got += 1
            print(f"  ✓ {j['name']} → {outpath}")
        else:
            j["state"] = "submitted"
            adopted += 1
    json.dump(d, io.open(jf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    stat = {}
    for j in d["jobs"]:
        stat[j["state"]] = stat.get(j["state"], 0) + 1
    print(f"认领 {adopted}，收图 {got}；当前 {stat}")


if __name__ == "__main__":
    main()
