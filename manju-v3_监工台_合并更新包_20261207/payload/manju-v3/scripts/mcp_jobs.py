#!/usr/bin/env python3
"""MCP 作业文件中间层（manju-mcp-jobs/v1）。

LibTV 连接器的凭据由宿主托管，脚本拿不到，所以链路拆成两半：
    build_jobs.py（算）→ _jobs/*.json → 智能体调 MCP（做）→ 本脚本把结果回写同一份 .json

作业状态机（mark 会校验转移，不合法直接拒绝）
    pending → submitting → submitted → done
                  ↓            ↓
                failed  ←──────┘      failed --retry--> pending（每条最多 MAX_ATTEMPTS 次提交；policy 审核拦截不限，2026-12-07 用户令）
    skipped：有意不跑（参考节点缺失等），不能被 mark 回 pending

额度与预算
  · 每次 mark submitting 记一次 attempts，全项目 _jobs/*.json 的 attempts 之和 = 已花张数
  · _config.json 的 budget_images 是上限；next 会按剩余额度截断，用尽返回 3
  · mark failed 时按错误文本自动归类：
      resource 额度/算力/权益 → 返回 3，必须整批停下告诉用户，不重试
      policy   内容审核拦截   → 按 SKILL「审核拦截改写」改提示词（重跑门禁）后重编译；非角色作业最多 5 轮，
                                角色资产（type=char）不按轮次：转子任务后台重试、只改提示词语法、不设上限
      other    其他           → retry 可重试

用法
  status  --jobs F
  next    --jobs F [--n 50] [--max-inflight 50]
  mark    --jobs F --job ID --state submitting|submitted|done|failed|pending [--node-id] [--task-id] [--url] [--error]
  retry   --jobs F                      # 把可重试的 failed 放回 pending
  reclaim --jobs F [--minutes 60]       # 处理卡住的 submitting / submitted（先读节点认领）
  verify-refs --jobs F                  # 提交前查参考节点还在不在；不在的标 skipped，exit 4
  refs / set-ref / fetch                # 同前

退出码：0 正常；1 参数/文件错误；2 无待提交作业；3 停批（在途满 / 预算用尽 / 额度类错误）；4 本批全部缺参考
"""
import argparse
import glob
import io
import json
import os
import subprocess
import sys
import time
import urllib.request
import sys as _s
_s.stdout.reconfigure(encoding="utf-8"); _s.stderr.reconfigure(encoding="utf-8")

SCHEMA = "manju-mcp-jobs/v1"
STATES = ("pending", "submitting", "submitted", "done", "failed", "skipped")
INFLIGHT = ("submitting", "submitted")
MAX_ATTEMPTS = 2   # 技术失败上限；policy（审核拦截）不受限，重出到过审（2026-12-07 用户令）
ALLOWED = {
    "pending": {"submitting", "skipped"},
    "submitting": {"submitted", "failed", "pending"},   # pending：调用确实没发出去
    "submitted": {"done", "failed"},
    "failed": {"pending"},
    "done": set(),
    "skipped": set(),
}
RESOURCE_KEYS = ("1200000136", "算力", "权益", "额度", "余额", "积分", "quota", "Quota", "insufficient", "credit")
POLICY_KEYS = ("审核", "违规", "敏感", "安全策略", "safety", "moderation", "nsfw", "NSFW")


def load(path):
    if not os.path.isfile(path):
        sys.exit(f"作业文件不存在：{path}")
    try:
        with io.open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except Exception as e:
        sys.exit(f"作业文件不是合法 JSON：{path}\n  {e}")
    if not isinstance(d, dict) or not isinstance(d.get("jobs"), list):
        sys.exit(f"作业文件结构不对（缺 jobs 数组，可能被清空或写坏）：{path}\n"
                 f"  顶层键：{list(d)[:6] if isinstance(d, dict) else type(d).__name__}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def project_of(jobs_path):
    return os.path.dirname(os.path.dirname(os.path.abspath(jobs_path)))


def budget(jobs_path):
    """(已花, 上限)。上限为 None 表示未设。"""
    P = project_of(jobs_path)
    used = 0
    for f in glob.glob(os.path.join(P, "_jobs", "*.json")):
        try:
            # spent_before：提示词改过后重编译，旧作业已花的张数继续算进预算
            d = load(f)
            if not isinstance(d, dict):     # next 导出的批次是列表，不是作业文件
                continue
            used += sum(j.get("attempts", 0) + j.get("spent_before", 0) for j in d.get("jobs", []))
        except (ValueError, KeyError, SystemExit):
            continue
    cfg_f = os.path.join(P, "_config.json")
    cap = json.load(io.open(cfg_f, encoding="utf-8")).get("budget_images") if os.path.isfile(cfg_f) else None
    return used, cap


def classify(err):
    if any(k in err for k in RESOURCE_KEYS):
        return "resource"
    if any(k in err for k in POLICY_KEYS):
        return "policy"
    return "other"


def find(data, job_id):
    return next((j for j in data["jobs"] if j.get("job_id") == job_id), None)


def missing_refs(j):
    return [r.get("name") for r in j.get("refs") or [] if not r.get("node_id")]


def unresolved_refs(data):
    out = []
    for j in data["jobs"]:
        if j.get("state") in ("done", "skipped"):
            continue
        for n in missing_refs(j):
            if n and n not in out:
                out.append(n)
    return out


def fetch(url, dest):
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=900) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return os.path.getsize(dest)


def inflight_count(data):
    return sum(1 for j in data["jobs"] if j.get("state") in INFLIGHT)


def cmd_status(a):
    d = load(a.jobs)
    cnt = {}
    for j in d["jobs"]:
        cnt[j.get("state", "pending")] = cnt.get(j.get("state", "pending"), 0) + 1
    used, cap = budget(a.jobs)
    print(f"{os.path.basename(a.jobs)} · {d.get('kind')} · {len(d['jobs'])} 条 · 全项目已花 {used}"
          + (f"/{cap}" if cap else "") + " 张")
    print("  " + " · ".join(f"{k} {v}" for k, v in sorted(cnt.items())))
    for j in d["jobs"]:
        if j.get("state") in ("failed", "skipped"):
            print(f"  [{j['state']}{'·' + j['error_kind'] if j.get('error_kind') else ''}] "
                  f"{j.get('job_id')} · 第{j.get('attempts', 0)}次 · {j.get('error') or ''}")
    return 0


def cmd_next(a):
    d = load(a.jobs)
    todo = [j for j in d["jobs"] if j.get("state") == "pending"]
    if not todo:
        print("没有待提交的作业", file=sys.stderr)
        return 2
    flying = inflight_count(d)
    if flying >= a.max_inflight:
        print(f"在途 {flying} 条已达上限 {a.max_inflight} → 先轮询已提交的", file=sys.stderr)
        return 3
    ready = [j for j in todo if not missing_refs(j)]
    blocked = [j["job_id"] for j in todo if missing_refs(j)]
    if blocked:
        print(f"# ⛔ {len(blocked)} 条缺参考节点，不发：{', '.join(blocked[:6])}（不允许无参考出图）",
              file=sys.stderr)
    if not ready:
        return 4
    room = a.max_inflight - flying
    used, cap = budget(a.jobs)
    if d.get("kind") == "voice":      # 音色样本（07_音色/voice_jobs.json）不占图像预算，也不受其限制
        cap = None
    if cap is not None:
        left = cap - used
        if left <= 0:
            print(f"⛔ 图像预算用尽：已花 {used}/{cap} 张。停批，告诉用户", file=sys.stderr)
            return 3
        room = min(room, left)
    pick = ready[:min(a.n, room)]
    if len(pick) < a.n:
        print(f"# 本次只放 {len(pick)} 条（在途 {flying}/{a.max_inflight}"
              + (f"，预算余 {cap - used}" if cap is not None else "") + "）", file=sys.stderr)
    print(json.dumps(pick, ensure_ascii=False, indent=1))
    return 0


def cmd_mark(a):
    d = load(a.jobs)
    j = find(d, a.job)
    if not j:
        sys.exit(f"找不到作业 {a.job}")
    rc = 0
    if a.state:
        if a.state not in STATES:
            sys.exit(f"未知状态 {a.state}（可选 {'/'.join(STATES)}）")
        cur = j.get("state", "pending")
        if a.state not in ALLOWED[cur]:
            sys.exit(f"⛔ {a.job} 不能从 {cur} 改到 {a.state}"
                     + ("（重试请用 retry 子命令）" if cur == "failed" else ""))
        if cur == "failed" and j.get("attempts", 0) >= MAX_ATTEMPTS \
                and j.get("error_kind") != "policy":
            # 2026-12-07 用户令：审核拦截（policy）重出到过审，不受 MAX_ATTEMPTS 限制；
            # 其它失败仍是 2 次上限（防止坏作业无限重提烧钱）。
            sys.exit(f"⛔ {a.job} 已提交 {j['attempts']} 次，达到上限，不再重试")
        if cur == "submitting" and a.state == "pending":
            j["attempts"] = max(0, j.get("attempts", 0) - 1)
        if a.state == "submitting":
            j["attempts"] = j.get("attempts", 0) + 1
            j["submitted_at"] = time.time()
        j["state"] = a.state
        if a.state == "failed":
            j["error_kind"] = classify(a.error or j.get("error", ""))
            if j["error_kind"] == "resource":
                print(f"⛔ 额度/算力类错误：整批停下，告诉用户。{a.error}", file=sys.stderr)
                rc = 3
            elif j["error_kind"] == "policy":
                print("⚠ 内容审核拦截：不能原样重试，改提示词并重新核对后重编译", file=sys.stderr)
    for k, v in (("node_id", a.node_id), ("task_id", a.task_id), ("url", a.url), ("error", a.error)):
        if v:
            j[k] = v
    save(a.jobs, d)
    print(f"{a.job} → {j['state']}")
    return rc


def cmd_retry(a):
    d = load(a.jobs)
    back, keep, pol = [], [], []
    for j in d["jobs"]:
        if j.get("state") != "failed":
            continue
        if (j.get("type") == "char" or j.get("error_kind") == "resource"
                or (j.get("attempts", 0) >= MAX_ATTEMPTS and j.get("error_kind") != "policy")):
            keep.append(f"{j['job_id']}（{j.get('type') or j.get('error_kind')}，第{j.get('attempts', 0)}次）")
            continue
        # 2026-12-07 用户令：policy（审核拦截）改提示词后重编译、重出到过审，CLI 不再拦轮次；
        # 每轮必须有一条语法修正由执行侧保证（写进 _jobs/决策记录.md）。
        if j.get("error_kind") == "policy":
            pol.append(j["job_id"])
        j["state"] = "pending"
        back.append(j["job_id"])
    save(a.jobs, d)
    if pol:
        print("注意：policy（审核拦截）作业已放回 pending，重提之前必须先改提示词并重编译，"
              "每轮一条语法修正、记 _jobs/决策记录.md（2026-12-07 用户令：重出到过审，不限轮次）")
    print(f"放回 pending {len(back)} 条" + (f"；不重试 {len(keep)} 条：{'、'.join(keep[:8])}" if keep else ""))
    return 0


def node_result(project, node_id):
    """读节点：有图就算出图。返回 url；读不到返回 ""。不花积分。"""
    if not node_id:
        return ""
    try:
        r = subprocess.run(["libtv", "node", node_id], cwd=project, capture_output=True,
                           text=True, encoding="utf-8", timeout=90)
        if r.returncode != 0:
            return ""
        o = json.loads(r.stdout or "{}")
    except Exception:
        return ""
    u = ((o.get("data") or {}) if isinstance(o, dict) else {}).get("url")
    if isinstance(u, list):
        return u[0] if u else ""
    return u if isinstance(u, str) else ""


def node_exists(project, node_id):
    if not node_id:
        return False
    try:
        r = subprocess.run(["libtv", "node", node_id], cwd=project, capture_output=True,
                           text=True, encoding="utf-8", timeout=90)
        return r.returncode == 0
    except Exception:
        return False


def cmd_verify_refs(a):
    """提交前查参考节点还在不在画布上（免费，不提交）。

    节点被镜像/手工替换/删除后，引用它的作业一定在生成时失败，还会牵连下游；
    这里提前把它们标 skipped，其余照常提交，不用等失败再手改。
    """
    d = load(a.jobs)
    project = os.path.dirname(os.path.dirname(os.path.abspath(a.jobs)))
    seen = {}
    bad = []
    for j in d["jobs"]:
        if j.get("state") in ("done", "skipped"):
            continue
        miss = []
        for r in j.get("refs") or []:
            nid = r.get("node_id")
            if not nid:
                continue
            if nid not in seen:
                seen[nid] = node_exists(project, nid)
            if not seen[nid]:
                miss.append(f"{r.get('name')}（{nid}）")
        if not miss:
            continue
        j["state"] = "skipped"
        j["error"] = "参考节点不在画布上：" + "、".join(miss)
        j["error_kind"] = "reference_missing"
        bad.append((j["job_id"], miss))
    save(a.jobs, d)
    for jid, miss in bad:
        print(f"✗ {jid} 参考缺失 → skipped：{'、'.join(miss)}")
    print(f"检查 {len(seen)} 个参考节点；{len(bad)} 条作业被隔离" if seen else "没有可检查的参考节点")
    return 4 if bad else 0


def cmd_reclaim(a):
    """卡在 submitting/submitted 的作业：先读画布节点确认，不靠猜。

    - 节点已有图 → done（并记 adopted），不重提、不算失败
    - 确实没有 → submitting 转 failed（提交结果未知，不自动重提）；submitted 保持原状并提示查 task_status
    """
    d = load(a.jobs)
    project = os.path.dirname(os.path.dirname(os.path.abspath(a.jobs)))
    now, n, got = time.time(), 0, 0
    for j in d["jobs"]:
        age = (now - j.get("submitted_at", now)) / 60
        if j.get("state") not in INFLIGHT or age < a.minutes:
            continue
        url = node_result(project, j.get("node_id"))
        if url:
            j.update({"state": "done", "url": url, "adopted": True})
            j.pop("error", None)
            j.pop("error_kind", None)
            got += 1
            print(f"{j['job_id']} 节点上已有图，认领为 done（不重提）")
            continue
        if j["state"] == "submitting" and not j.get("task_id"):
            j["state"], j["error"], j["error_kind"] = "failed", f"提交后 {age:.0f} 分钟无返回", "other"
            n += 1
            print(f"{j['job_id']} submitting 超时 → failed（提交结果未知；先查询，不自动重提，不能假定未扣费）")
        else:
            print(f"{j['job_id']} 已提交 {age:.0f} 分钟仍未出终态：用 task_status 查 {j.get('task_id')}，"
                  "不要重新提交")
    save(a.jobs, d)
    print(f"回收 {n} 条，认领 {got} 条")
    return 0


def cmd_refs(a):
    unp = unresolved_refs(load(a.jobs))
    print(json.dumps(unp, ensure_ascii=False) if unp else "参考节点都已解析")
    return 0


def cmd_set_ref(a):
    d = load(a.jobs)
    n = 0
    for j in d["jobs"]:
        for r in j.get("refs") or []:
            if r.get("name") == a.name:
                r["node_id"] = a.node_id
                n += 1
                if j.get("state") == "skipped" and not missing_refs(j):
                    j["state"] = "pending"
                    j.pop("error", None)
    if not n:
        sys.exit(f"没有作业引用 {a.name}")
    save(a.jobs, d)
    print(f"{a.name} → {a.node_id}（绑定 {n} 处）")
    return 0


def cmd_fetch(a):
    dest = a.out if os.path.isabs(a.out) else os.path.join(os.path.abspath(a.project), a.out)
    print(f"{dest}  {fetch(a.url, dest) / 1024:.0f} KB")
    return 0


def main():
    ap = argparse.ArgumentParser(description="MCP 作业文件中间层")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "refs", "retry", "verify-refs"):
        sub.add_parser(name).add_argument("--jobs", required=True)
    p = sub.add_parser("next")
    p.add_argument("--jobs", required=True); p.add_argument("--n", type=int, default=1)
    p.add_argument("--max-inflight", type=int, default=50)
    p = sub.add_parser("mark")
    p.add_argument("--jobs", required=True); p.add_argument("--job", required=True)
    p.add_argument("--state", default=""); p.add_argument("--node-id", default="")
    p.add_argument("--task-id", default=""); p.add_argument("--url", default="")
    p.add_argument("--error", default="")
    p = sub.add_parser("reclaim")
    p.add_argument("--jobs", required=True); p.add_argument("--minutes", type=float, default=60)
    p = sub.add_parser("set-ref")
    p.add_argument("--jobs", required=True); p.add_argument("--name", required=True)
    p.add_argument("--node-id", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--project", required=True); p.add_argument("--out", required=True)
    p.add_argument("--url", required=True)
    a = ap.parse_args()
    return {"status": cmd_status, "next": cmd_next, "mark": cmd_mark, "retry": cmd_retry,
            "verify-refs": cmd_verify_refs,
            "reclaim": cmd_reclaim, "refs": cmd_refs, "set-ref": cmd_set_ref,
            "fetch": cmd_fetch}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
