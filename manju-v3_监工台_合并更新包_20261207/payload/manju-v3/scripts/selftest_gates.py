# -*- coding: utf-8 -*-
"""门禁自测：往一份临时项目里注入已知坏样本，逐条确认门禁会红。

用法：
  python -I -X utf8 selftest_gates.py [--keep]
退出码：0 全部拦住；1 有门禁漏放。

样本来源：skill 自带夹具 _tests/fixture（来自一次真实假跑的 EP01/EP31，剧本只留这两集、
总表只留相关资产，分镜 skill 换成固定指纹的假 skill），拷到临时目录再改。
不依赖任何外部项目，也不随用户级分镜 skill 升级而失效。要换样本：环境变量 MANJU_SELFTEST_SRC 指到项目。
每个样本都断言"具体报错信息"，避免脚本崩了被当成拦住。
"""
import argparse
import glob
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DEFAULT = os.path.join(os.path.dirname(HERE), "_tests", "fixture")
SRC_ENV = "MANJU_SELFTEST_SRC"
SRC = SRC_DEFAULT
TMP = os.path.join(os.path.dirname(HERE), "_selftest")

# 样本项目必须具备的文件；缺一个就不能当自测源
NEED_FILES = ("00_剧本.txt", "_config.json", "01_总表/assets.json", "06_分镜/EP01.md", "06_分镜/EP31.md")


def resolve_src():
    """环境变量 → skill 自带夹具。不再扫描用户磁盘：扫到别的项目会让自测结果随项目内容漂移。"""
    for c in (os.environ.get(SRC_ENV), SRC_DEFAULT):
        if c and os.path.isdir(c) and all(os.path.exists(os.path.join(c, r)) for r in NEED_FILES):
            return os.path.abspath(c)
    return None


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def run(args, cwd=TMP, timeout=180, env=None):
    e = None
    if env:
        e = dict(os.environ)
        e.update({str(k): str(v) for k, v in env.items()})
    r = subprocess.run([sys.executable, "-I", "-X", "utf8"] + args, cwd=cwd,
                       capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                       env=e)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def cp(rel, dst=None):
    s = os.path.join(SRC, rel)
    d = os.path.join(TMP, dst or rel)
    os.makedirs(os.path.dirname(d), exist_ok=True)
    shutil.copy2(s, d)


def fresh():
    """清掉上一轮的临时项目。Windows 上刚跑完的子进程/杀软会短暂占着目录（rmtree 与
    rename 都报 WinError 5），所以两件事都重试几次；仍不行才认输，不要自己崩。"""
    if not os.path.isdir(TMP):
        return
    for _ in range(4):
        shutil.rmtree(TMP, ignore_errors=True)
        if not os.path.isdir(TMP):
            return
        time.sleep(0.15)
    for _ in range(3):
        try:
            os.rename(TMP, f"{TMP}.old{int(time.time() * 1000)}")
            return
        except OSError:
            time.sleep(0.2)
    # 目录清不掉就地复用：先把会让「断言没写出来」误判的产物删干净
    for rel in ("_jobs/storyboard/EP01.groups.json", "_jobs/storyboard/EP01.scenes.json",
                "_jobs/storyboard/EP01.seal.json"):
        try:
            os.remove(os.path.join(TMP, rel))
        except OSError:
            pass
    print(f"  ⚠ 临时目录被占用、清不干净，就地复用：{TMP}")


def setup(ep=1):
    fresh()
    for rel in ("00_剧本.txt", "_config.json", "01_总表/assets.json"):
        cp(rel)
    if os.path.isfile(os.path.join(SRC, "_fake_skill", "SKILL.md")):
        cp("_fake_skill/SKILL.md")
    for rel in (f"06_分镜/EP{ep:02d}.md", f"_jobs/storyboard/EP{ep:02d}.brief.txt",
                f"_jobs/storyboard/EP{ep:02d}.brief.json", f"_jobs/storyboard/EP{ep:02d}.dialogue.json"):
        cp(rel)
    # brief.json 里的路径改成临时项目，brief sha 按拷贝后的文件重算
    bj = os.path.join(TMP, f"_jobs/storyboard/EP{ep:02d}.brief.json")
    meta = json.load(io.open(bj, encoding="utf-8"))
    meta["brief_path"] = os.path.join(TMP, f"_jobs/storyboard/EP{ep:02d}.brief.txt").replace("\\", "/")
    meta["brief_sha"] = sha(meta["brief_path"])
    meta["out_path"] = os.path.join(TMP, f"06_分镜/EP{ep:02d}.md").replace("\\", "/")
    fake = os.path.join(TMP, "_fake_skill", "SKILL.md")
    if os.path.isfile(fake):
        # 分镜 skill 指纹固定在夹具里，用户级 skill 升级不会让 T1 等用例误红
        sys.path.insert(0, HERE)
        import storyboard as SB
        meta["skill_path"] = fake.replace("\\", "/")
        meta["skill_print"] = SB.skill_print(fake)
    json.dump(meta, io.open(bj, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def read(p):
    return io.open(p, encoding="utf-8").read()


def write(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    io.open(p, "w", encoding="utf-8", newline="\n").write(s)


RESULTS = []


def case(name, fn):
    try:
        ok, msg = fn()
    except Exception as e:
        ok, msg = False, f"自测自己崩了：{type(e).__name__}: {e}"
    RESULTS.append((name, ok, msg))
    print(("  ✓ " if ok else "  ✗ ") + name + " — " + msg)


# ---------------- 样本 ----------------
def t1_baseline():
    setup()
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1"])
    return rc == 0 and "已封存" in out or (rc == 0), (out.strip().splitlines() or [""])[-1][:90]


def _md_path():
    return os.path.join(TMP, "06_分镜", "EP01.md")


def _drop_line(md):
    """删掉一句台词，写回磁盘，返回 (改后的全文, 删掉的原文)。"""
    for ln in md.split("\n"):
        if ln.startswith("声音：") and "“" in ln:
            new = md.replace(ln, "声音：房间里安静下来。", 1)
            write(_md_path(), new)
            m = re.search(r"“([^”]+)”", ln)
            return new, (m.group(1) if m else "")
    raise RuntimeError("样本里没找到带引号的声音行")


def t2_missing_line():
    setup()
    md = read(_md_path())
    _, q = _drop_line(md)
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1"])
    return (rc != 0 and "没进导演稿" in out), f"删掉「{q[:12]}」后 seal rc={rc}，报错指到漏词"


def t3_audit_pollution():
    setup()
    md = read(_md_path())
    dropped, q = _drop_line(md)
    write(_md_path(), dropped.replace("\n# 审计", f"\n# 审计\n\n| D1「{q}」 | 001 | 测试 |\n", 1)
          if "\n# 审计" in dropped else dropped + f"\n\n# 审计\n\n| D1「{q}」 | 001 | 测试 |\n")
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1"])
    rc2, out2 = run([os.path.join(HERE, "dialogue_audit.py"), "check", "--project", TMP, "--ep", "1"])
    ok = rc != 0 and "没进导演稿" in out and ("漏 1" in out2 or "问题 1" in out2)
    return ok, f"台词只写进审计表：seal rc={rc}，check 仍报漏（{('漏 1' in out2)}）"


def t25_no_audit_passes():
    # 2026-11-27 用户定：审计段有没有、什么格式都听 skill 的；没有也必须放行
    setup()
    md = read(_md_path())
    write(_md_path(), md.split("\n# 审计", 1)[0].rstrip() + "\n")
    rc, out = run([os.path.join(HERE, "check_storyboard.py"), "--project", TMP, "--file", _md_path(),
                   "--ep", "1", "--mode", "director"])
    return rc == 0 and "T0-D04 记录" in out, f"删掉审计段后 director 门禁 rc={rc}（应 0，只记录）"


def t4_mixed_quotes():
    setup()
    md = read(_md_path())
    # 同一声音行里两个角色，一个用「」一个用“”
    lines = md.split("\n")
    for i, ln in enumerate(lines):
        if ln.startswith("声音：") and "“" in ln:
            m = re.search(r"“([^”]+)”", ln)
            lines[i] = "声音：晏辰同期：「%s」温晚柠同期：“%s”" % (m.group(1), m.group(1))
            break
    write(_md_path(), "\n".join(lines))
    rc, out = run([os.path.join(HERE, "dialogue_audit.py"), "verify", "--project", TMP, "--ep", "1"])
    return rc == 0 and "仍漏 0" in out, f"「」与“”同行的声音行，verify rc={rc}"


def t5_apply_idempotent():
    setup()
    md = read(_md_path())
    _drop_line(md)
    rc0, _ = run([os.path.join(HERE, "dialogue_audit.py"), "check", "--project", TMP, "--ep", "1"])
    rc1, out1 = run([os.path.join(HERE, "dialogue_audit.py"), "apply", "--project", TMP, "--ep", "1"])
    first = read(_md_path())
    rc2, out2 = run([os.path.join(HERE, "dialogue_audit.py"), "apply", "--project", TMP, "--ep", "1"])
    second = read(_md_path())
    aj = os.path.join(TMP, "_jobs/storyboard/EP01.dialogue_audit.json")
    n = len(json.load(io.open(aj, encoding="utf-8"))["edits"]) if os.path.isfile(aj) else -1
    ok = rc1 == 0 and rc2 == 0 and first == second and "已修 0 处" in out2 and n == 1
    return ok, f"apply 两次：第二次『已修 0 处』，md 不变={first == second}，记录 {n} 条"


def t6_anchor_beats():
    setup(31)
    seal = {"ep": 31, "sha256": sha(os.path.join(TMP, "06_分镜/EP31.md"))}
    write(os.path.join(TMP, "_jobs/storyboard/EP31.seal.json"), json.dumps(seal))
    rc, out = run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "31", "--dry"])
    ok = rc in (0, 1) and "场景头定场 4 镜" in out and "硬错 0" in out
    return ok, f"EP31 场景头定场 4 镜、硬错 0（rc={rc}，flag 仅光感缺失）"


def t7_scene_unresolved():
    setup(31)
    seal = {"ep": 31, "sha256": sha(os.path.join(TMP, "06_分镜/EP31.md"))}
    write(os.path.join(TMP, "_jobs/storyboard/EP31.seal.json"), json.dumps(seal))
    ap = os.path.join(TMP, "01_总表/assets.json")
    d = json.load(io.open(ap, encoding="utf-8"))
    for a in d["assets"]:
        if a["name"] == "温晚柠卧室门口":
            a["states"] = []
    json.dump(d, io.open(ap, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    rc, out = run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "31", "--dry"])
    hit = ("没挂到场景资产" in out) or ("对不上剧本场次" in out)
    return (rc == 2 and hit and "拒写" in out), f"删掉场景状态后拒写（rc={rc}）"


def t8_placeholder_lost():
    sys.path.insert(0, HERE)
    import build_video_nodes as B
    blocks = [{"g": "G02", "prompt": "{{Mixed 5}} 为这个视频的上一幕，这段视频为 {{Mixed 5}} 的延续\nG02｜20s｜1-1｜原镜 002—002\n正文"}]
    old = {"G02": {"g": "G02", "node": "n2", "prev": None}}
    real = B.read_node
    B.read_node = lambda P, nid: {"params": {"prompt": "为这个视频的上一幕，这段视频为 的延续\nG02｜20s｜1-1｜原镜 002—002\n正文"}}
    try:
        bad, lines = B.verify_prompts(".", blocks, old)
    finally:
        B.read_node = real
    return bad == 1 and "不一致" in "".join(lines), f"占位符被清空时复核报 {bad} 组不一致"


def t11_render_prev():
    sys.path.insert(0, HERE)
    import build_video_nodes as B
    b = {"g": "G02", "after": "G01", "prompt": "{{Mixed 5}} 为这个视频的上一幕，这段视频为 {{Mixed 5}} 的延续\nG02"}
    got = B.render_prompt(b, {"G01": "n1"}, {})
    miss = B.render_prompt({"g": "G03", "after": "G02", "prompt": "{{Mixed 5}} x"}, {}, {})
    ok = got == "{{Node n1}} 为这个视频的上一幕，这段视频为 {{Node n1}} 的延续\nG02" and miss is None
    return ok, f"占位符换成 {{Node n1}}={got.startswith('{{Node n1}}')}，上一组缺失时返回 None={miss is None}"


def t9_empty_jobs():
    sys.path.insert(0, HERE)
    import mcp_jobs as M
    p = os.path.join(TMP, "_jobs", "ep01_video.json")
    write(p, json.dumps({"schema": "x", "jobs": []})[:0] or "")
    try:
        M.load(p)
        ok, msg = False, "空文件没被拦住"
    except SystemExit as e:
        ok, msg = "结构不对" in str(e) or "合法 JSON" in str(e), str(e).splitlines()[0][:70]
    return ok, msg


def t10_brief_newer():
    setup()
    bp = os.path.join(TMP, "_jobs/storyboard/EP01.brief.txt")
    t = time.time() + 30
    os.utime(bp, (t, t))
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1"])
    return (rc != 0 and "派工单比导演稿新" in out), f"派工单改晚 30 秒后 seal rc={rc}"


# ---- 场次单调与证据（合成小项目，不依赖真实项目会变的稿子）----
MINI_SCRIPT = """第1集
1-1 夜 内 车站大厅
白薇：我们得赶紧上车了。
林川：车票在我这里。
1-2 夜 内 车厢内
白薇：这节车厢不对劲。
林川：别碰那扇门。
第2集
"""


def _mini(shots):
    """shots: [(镜号, 主体, 画面, 台词或None)] → 写临时项目并封存，返回 group dry 输出。"""
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), MINI_SCRIPT)
    assets = {"assets": [
        {"name": "车站大厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "车厢内", "type": "scene", "states": [{"sid": "S002-1", "label": "夜", "beats": ["1-2"]}]},
        {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]},
                                                   {"sid": "C001-2", "label": "车厢", "beats": ["1-2"]}]},
        {"name": "林川", "type": "char", "states": [{"sid": "C002-1", "label": "常态", "beats": ["1-1", "1-2"]}]}]}
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps(assets, ensure_ascii=False))
    md = ["# 第1集", ""]
    for no, subj, pic, line in shots:
        md += [f"### 镜头{no:03d}｜6秒", f"主体：{subj}", f"画面：{pic}",
               f"声音：{line}" if line else "声音：环境声。", ""]
    mp = os.path.join(TMP, "06_分镜/EP01.md")
    write(mp, "\n".join(md))
    write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"), json.dumps({"ep": 1, "sha256": sha(mp)}))
    return run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "1", "--dry"])


def _heads(out):
    return re.findall(r"G\d+｜\d+s｜(\d+-\d+)｜原镜 (\d+)—(\d+)", out)


def t12_no_backward():
    # 镜003 画面写到车厢内，镜004 无台词无地名：旧逻辑继承回 1-1，形成 1-1→1-2→1-1→1-2 倒走（EP18 同型）
    rc, out = _mini([
        (1, "白薇、林川", "人群涌向检票口。", "白薇同期：“我们得赶紧上车了。”"),
        (2, "白薇、林川", "林川掏出两张车票。", "林川同期：“车票在我这里。”"),
        (3, "白薇、林川", "两人走进车厢内，顶灯闪了一下。", None),
        (4, "白薇、林川", "白薇环顾四周，皱眉。", None),
        (5, "白薇、林川", "白薇压低声音。", "白薇同期：“这节车厢不对劲。”"),
        (6, "白薇、林川", "林川按住她的手。", "林川同期：“别碰那扇门。”")])
    hs = _heads(out)
    beats = [h[0] for h in hs]
    mono = beats == sorted(beats, key=lambda b: tuple(map(int, b.split("-"))))
    starts_2 = next((int(h[1]) for h in hs if h[0] == "1-2"), None)
    ok = rc in (0, 1) and mono and starts_2 == 3 and "硬错 0" in out
    return ok, f"组场次 {beats}，1-2 从镜{starts_2} 起，rc={rc}"


def t12b_flashback_hard():
    # 1-2 里又出现只属于 1-1 的台词（闪回/复述）：不许自动归场，必须硬错交人写 scenes.json
    rc, out = _mini([
        (1, "白薇", "人群涌向检票口。", "白薇同期：“我们得赶紧上车了。”"),
        (2, "白薇", "车厢内顶灯闪了一下。", "白薇同期：“这节车厢不对劲。”"),
        (3, "白薇", "她想起检票口。", "白薇OS：“我们得赶紧上车了。”")])
    return rc == 2 and "闪回倒走" in out and "拒写" in out, f"闪回倒走 rc={rc}"


def t13_subject_sid():
    # 镜003 无台词无地名，但主体写了白薇（C001-2），该状态只挂 1-2：这镜必须进 1-2
    rc, out = _mini([
        (1, "白薇、林川", "人群涌向检票口。", "白薇同期：“我们得赶紧上车了。”"),
        (2, "白薇、林川", "林川掏出两张车票。", "林川同期：“车票在我这里。”"),
        (3, "白薇（C001-2）、林川", "顶灯闪了一下。", None),
        (4, "白薇（C001-2）、林川", "白薇压低声音。", "白薇同期：“这节车厢不对劲。”")])
    hs = _heads(out)
    starts_2 = next((int(h[1]) for h in hs if h[0] == "1-2"), None)
    return rc in (0, 1) and starts_2 == 3, f"主体状态号定场：1-2 从镜{starts_2} 起，rc={rc}"


def t26_sole_scene_fallback():
    # 剧本场次头「车站大厅」，资产叫「血色车站·候车厅」：名字对不上，但 1-1 只挂这一个场景 → 按总表挂上
    # 对照：同一 beat 挂了两个场景就不许兜底，必须仍硬错
    def go(extra):
        fresh()
        write(os.path.join(TMP, "00_剧本.txt"), MINI_SCRIPT)
        sc = [{"name": "血色车站·候车厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1"]}]}] + extra
        write(os.path.join(TMP, "01_总表/assets.json"), json.dumps({"assets": sc + [
            {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]}]}]},
            ensure_ascii=False))
        mp = os.path.join(TMP, "06_分镜/EP01.md")
        write(mp, "# 第1集\n\n### 镜头001｜6秒\n主体：白薇\n画面：人群涌向检票口。\n声音：白薇同期：“我们得赶紧上车了。”\n")
        write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"), json.dumps({"ep": 1, "sha256": sha(mp)}))
        return run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "1", "--dry"])
    rc1, o1 = go([])
    rc2, o2 = go([{"name": "车站广场", "type": "scene", "states": [{"sid": "S002-1", "label": "夜", "beats": ["1-1"]}]}])
    ref1 = re.search(r"参考 (\S+)", o1)
    ok = (rc1 in (0, 1) and "硬错 0" in o1 and ref1 and "S001-1" in ref1.group(1) and "唯一绑定" in o1
          and "唯一绑定" not in o2 and "同时声明" in o2 and "拒写" in o2)
    return ok, f"唯一场景 rc={rc1} 参考 {ref1.group(1) if ref1 else '无'}（应挂 S001-1、硬错 0）；两个场景不兜底：{'唯一绑定' not in o2}"


def _conflict(shots, rooms=None, extra=None):
    """同 beat 两个场景状态的样本（1-1 同时挂车站大厅 S001-1 与车厢内 S002-1）。
    rooms: {"镜号": "状态号"} → 写 EP01.scenes.json。不传就不写，用来测门禁。
    extra: 追加给 group_storyboard.py 的参数（如 --allow-unresolved）。
    返回 (rc, out)；没加 --dry，groups.json 会落盘，供逐镜房间断言。"""
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"),
          "第1集\n1-1 夜 内 车站大厅\n白薇：我们得赶紧上车了。\n林川：车票在我这里。\n第2集\n")
    assets = {"assets": [
        {"name": "车站大厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "车厢内", "type": "scene", "states": [{"sid": "S002-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]}]},
        {"name": "林川", "type": "char", "states": [{"sid": "C002-1", "label": "常态", "beats": ["1-1"]}]}]}
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps(assets, ensure_ascii=False))
    md = ["# 第1集", ""]
    for no, subj, pic in shots:
        md += [f"### 镜头{no:03d}｜6秒", f"主体：{subj}", f"画面：{pic}", "声音：环境声。", ""]
    mp = os.path.join(TMP, "06_分镜/EP01.md")
    write(mp, "\n".join(md))
    write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"), json.dumps({"ep": 1, "sha256": sha(mp)}))
    if rooms:
        write(os.path.join(TMP, "_jobs/storyboard/EP01.scenes.json"),
              json.dumps({"rooms": rooms}, ensure_ascii=False))
    return run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "1"] + list(extra or []))


def t28_same_beat_two_places():
    # 同一 beat 挂两个不同地点（EP06 型）：不许静默取一个，必须拒写并指到 scenes.json 的 rooms
    rc, out = _conflict([(1, "白薇、林川", "夜，车站大厅，人群涌向检票口。"),
                         (2, "林川", "两人站在闸机前，他掏出车票。"),
                         (3, "白薇", "她低头看票，指尖压了一下。")])
    gp = os.path.join(TMP, "_jobs/storyboard/EP01.groups.json")
    ok = (rc == 2 and "同时声明" in out and "rooms" in out and "拒写" in out
          and not os.path.isfile(gp))
    return ok, f"同场次两地点 → 拒写 rc={rc}，groups.json {'未写' if not os.path.isfile(gp) else '写了'}"


def t30_conflict_not_bypassed_by_allow():
    # --allow-unresolved 是给「场次/资产解析不到」用的，不能拿来放行同 beat 多场景：
    # 带病写出的 groups 会把整集绑成错的房间（EP06 事故形态）
    rc, out = _conflict([(1, "白薇、林川", "夜，车站大厅，人群涌向检票口。"),
                         (2, "林川", "两人站在闸机前，他掏出车票。"),
                         (3, "白薇", "她低头看票，指尖压了一下。")],
                        extra=["--allow-unresolved"])
    gp = os.path.join(TMP, "_jobs/storyboard/EP01.groups.json")
    ok = (rc == 2 and "不放行" in out and not os.path.isfile(gp))
    return ok, f"--allow-unresolved 仍拒写 rc={rc}，groups.json {'未写' if not os.path.isfile(gp) else '写了'}"


def t29_scene_rooms_pin_flashback():
    # 写了 rooms 按镜指定：镜004–005 是插叙（车厢内），其余在车站大厅。开头几镜没证据要按最长段补，不能拿插叙那段往前带
    rc, out = _conflict([
        (1, "白薇、林川", "夜，车站大厅，人群涌向检票口。"),
        (2, "林川", "两人站在闸机前，他掏出两张车票。"),
        (3, "白薇", "她低头看票，指尖在票面上压了一下。"),
        (4, "白薇", "车厢内顶灯闪了一下，她想起那天。"),
        (5, "林川", "车厢内，门在画右，风从缝里进来。"),
        (6, "白薇", "车站大厅，白薇把票攥进手心。"),
        (7, "白薇", "她转身把票递过去，指尖还在抖。"),
        (8, "白薇、林川", "两人过了闸机，背影收在通道口。")],
        rooms={"4": "S002-1", "6": "S001-1"})
    gp = os.path.join(TMP, "_jobs/storyboard/EP01.groups.json")
    if not os.path.isfile(gp):
        return False, f"没写出 groups.json（rc={rc}）"
    d = json.load(io.open(gp, encoding="utf-8"))
    got = {}
    for g in d["groups"]:
        seg = g.get("rooms") or []
        for i, r in enumerate(seg):
            end = seg[i + 1]["from"] - 1 if i + 1 < len(seg) else g["shots"][1]
            for n in range(r["from"], end + 1):
                got[n] = r["scene"]
    want = {1: "车站大厅", 2: "车站大厅", 3: "车站大厅",
            4: "车厢内", 5: "车厢内",
            6: "车站大厅", 7: "车站大厅", 8: "车站大厅"}
    bad = {n: (got.get(n), w) for n, w in want.items() if got.get(n) != w}
    return not bad, f"逐镜房间 {got}（不等：{bad}）"


def t27_brief_fields():
    # 派工单只允许项目事实：带画幅，不带任何项目约束（2026-11-28 用户令）
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), "第1集\n1-1 夜 内 车站大厅\n白薇：走。\n")
    write(os.path.join(TMP, "_config.json"), json.dumps({
        "title": "自测", "style": "real", "genre": "男频", "aspect": "9:16",
        "video": {"ratio": "9:16", "enableSound": "on"},
        "storyboard_constraints": ["不设单集时长上限，严格按剧本完整拆镜；时长由后期剪辑处理"]},
        ensure_ascii=False))
    rc, out = run([os.path.join(HERE, "storyboard.py"), "brief", "--project", TMP, "--ep", "1"])
    bp = os.path.join(TMP, "_jobs/storyboard/EP01.brief.txt")
    txt = read(bp) if os.path.isfile(bp) else ""
    no_cons = "项目约束" not in txt and "不设单集时长上限" not in txt
    warned = "已忽略、未写进派工单" in out
    tier = "档位：本集按「卡前」写" in txt
    ok = rc == 0 and "画幅：9:16" in txt and tier and no_cons and warned
    return ok, (f"画幅行 {'有' if '画幅：9:16' in txt else '缺'}；"
                f"档位行 {'有' if tier else '缺'}；"
                f"约束未进单 {'是' if no_cons else '否'}；忽略告警 {'有' if warned else '无'}")


def t14_batch_seal_hot():
    setup()
    t = time.time()
    os.utime(_md_path(), (t, t))
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1-2"])
    none = not os.path.isfile(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"))
    return rc == 2 and "60 秒内还有写入" in out and none, f"刚写过的稿批量封存被拒 rc={rc}，未产生 seal={none}"


def t15_batch_seal_partial():
    setup()
    t = time.time() - 600
    os.utime(_md_path(), (t, t))
    os.utime(os.path.join(TMP, "_jobs/storyboard/EP01.brief.txt"), (t - 60, t - 60))
    rc, out = run([os.path.join(HERE, "storyboard.py"), "seal", "--project", TMP, "--ep", "1-2"])
    return rc == 1 and "封存 1/2" in out and "EP02" in out, f"EP01 封、EP02 缺派工记录：rc={rc}"


# ---- ④a 分组与装箱 ----
ROOM_SCRIPT = """第1集
1-1 夜 内 温馨之家
白薇：开饭了。
林川：我去书房拿本书。
白薇：快点回来。
林川：这书房不对劲。
第2集
"""


def _rooms(shots, bounds=None, extra=(), auto=True):
    """多房间场次样本：1-1 同时挂餐厅/走廊/书房三个场景状态。shots 同 _mini。
    bounds: [(组号, 起, 止)] → 先写一份 groups.json，供 --rebind 取组边界。
    auto: 写 rooms_auto 声明（同一处宅子的多房间场次，允许脚本按画面证据认房间）。返回 (rc, out)。"""
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), ROOM_SCRIPT)
    assets = {"assets": [
        {"name": "温馨之家·餐厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "温馨之家·走廊", "type": "scene", "states": [{"sid": "S002-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "温馨之家·书房", "type": "scene", "states": [{"sid": "S003-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]}]},
        {"name": "林川", "type": "char", "states": [{"sid": "C002-1", "label": "常态", "beats": ["1-1"]}]},
        {"name": "路人", "type": "char", "grade": "C", "states": [{"sid": "C003-1", "label": "常态", "beats": ["1-1"]}]}]}
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps(assets, ensure_ascii=False))
    md = ["# 第1集", ""]
    for no, subj, pic, line in shots:
        md += [f"### 镜头{no:03d}｜6秒", f"主体：{subj}", f"画面：{pic}",
               f"声音：{line}" if line else "声音：环境声。", ""]
    mp = os.path.join(TMP, "06_分镜/EP01.md")
    write(mp, "\n".join(md))
    write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"), json.dumps({"ep": 1, "sha256": sha(mp)}))
    if auto:
        write(os.path.join(TMP, "_jobs/storyboard/EP01.scenes.json"), json.dumps({"rooms_auto": True}))
    if bounds:
        write(os.path.join(TMP, "_jobs/storyboard/EP01.groups.json"),
              json.dumps({"groups": [{"g": g, "shots": [a, b], "seconds": 1} for g, a, b in bounds]}))
    return run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "1", "--dry", *extra])


def _refs(out):
    return {m[0]: m[1].split(",") for m in re.findall(r"(G\d+)｜.*?参考 (\S+)", out)}


ROOM_SHOTS = [
    (1, "白薇、林川", "餐厅里，两人坐在桌边。", "白薇同期：“开饭了。”"),
    (2, "林川", "林川起身，走进走廊，顶灯忽明忽暗。", "林川同期：“我去书房拿本书。”"),
    (3, "白薇", "餐厅里，白薇望着门口。", "白薇同期：“快点回来。”"),
    (4, "林川", "林川推开书房门，书架顶到天花板。", "林川同期：“这书房不对劲。”")]


def t18_rooms_split():
    # 一个场次三间房：组里换到哪间就挂哪间，不能只挂第一间（EP04/05 实际挂错过）
    rc, out = _rooms(ROOM_SHOTS)
    refs = [r for v in _refs(out).values() for r in v if r.startswith("S")]
    ok = rc in (0, 1) and {"S001-1", "S002-1", "S003-1"} <= set(refs)
    return ok, f"三间房都挂上：{sorted(set(refs))} rc={rc}"


def t19_rooms_crowd_no_carry():
    # 镜003 只有路人（C 级）且无地点：不能因为路人在镜001 去过走廊就把走廊带过来，
    # 应随上一镜留在餐厅。用 --rebind 把镜003 单独成组，直接看它挂的场景。
    rc, out = _rooms([
        (1, "林川、路人", "林川走进走廊，路人贴墙站着。", "林川同期：“我去书房拿本书。”"),
        (2, "白薇", "餐厅里，白薇放下碗筷。", "白薇同期：“开饭了。”"),
        (3, "路人", "路人低头擦手。", None)],
        bounds=[("G01", 1, 2), ("G02", 3, 3)], extra=("--rebind",))
    g2 = [r for r in _refs(out).get("G02", []) if r.startswith("S")]
    return rc in (0, 1) and g2 == ["S001-1"], f"只有路人的镜挂 {g2}（应只挂餐厅 S001-1） rc={rc}"


def t21_rebind_keeps_bounds():
    # --rebind：组边界照现有 groups.json（这里故意切成 1—2、3—4 两组），参考照常重算
    rc, out = _rooms(ROOM_SHOTS, bounds=[("G01", 1, 2), ("G02", 3, 4)], extra=("--rebind",))
    hs = re.findall(r"(G\d+)｜\d+s｜[^｜]+｜原镜 (\d+)—(\d+)", out)
    ok = rc in (0, 1) and hs == [("G01", "001", "002"), ("G02", "003", "004")]
    return ok, f"--rebind 组边界 {hs} rc={rc}"


PACK_SCRIPT = """第1集
1-1 夜 内 客厅
白薇：我们得赶紧上车了。
白薇：车票在我这里。
白薇：别碰那扇门。
第2集
"""
PACK_LINES = ["我们得赶紧上车了。", "车票在我这里。", "别碰那扇门。"]


def _pack(durs, pack=None):
    """单场次、同主体同发声人：没有任何合法切点，只能按档位装。返回 (rc, out)。"""
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), PACK_SCRIPT)
    assets = {"assets": [
        {"name": "客厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1"]}]},
        {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]}]}]}
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps(assets, ensure_ascii=False))
    md = ["# 第1集", ""]
    for i, d in enumerate(durs, 1):
        md += [f"### 镜头{i:03d}｜{d}秒", "主体：白薇", "画面：白薇站着。",
               f"声音：白薇同期：“{PACK_LINES[i - 1]}”", ""]
    mp = os.path.join(TMP, "06_分镜/EP01.md")
    write(mp, "\n".join(md))
    write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"), json.dumps({"ep": 1, "sha256": sha(mp)}))
    if pack:
        write(os.path.join(TMP, "_config.json"), json.dumps({"style": "real", "video": {"pack_mode": pack}}))
    return run([os.path.join(HERE, "group_storyboard.py"), "--project", TMP, "--ep", "1", "--dry"])


def t32_pack_scale_and_default_mode():
    # 2×10s：原文 20s → 折算 14s；默认档 20-30 下不足下限，标 short
    rc, out = _pack([10, 10])
    ok = "G01｜14s" in out and "折算 14.0s（原 20.0s）" in out and "[short]" in out
    return ok, f"20s 原文记 14s、默认档判短 rc={rc}"


def t32b_pack_short_mode():
    # 同一份 2×10s：10-15 档下 14s 正好落在区间，不再标 short
    rc, out = _pack([10, 10], pack="10-15")
    ok = "G01｜14s" in out and "[short]" not in out
    return ok, f"10-15 档 14s 不判短 rc={rc}"


def t32d_pack_relax_floor():
    # 2×11s：折算 15.4s，30s 内没有合法切点 → 20-30 档按 15s 下限放宽，不算 short
    rc, out = _pack([11, 11])
    ok = "G01｜15s" in out and "[relaxed]" in out and "[short]" not in out
    return ok, f"20-30 档无切点放宽到 15s rc={rc}"


def t32c_pack_over_cap_forces_cut():
    # 3×10s：折算 21s，10-15 档装不下，又没有合法切点 → 必须报被迫切开
    rc, out = _pack([10, 10, 10], pack="10-15")
    ok = "被迫切开" in out and "15s 内没有场次/入出画/话轮切点" in out
    return ok, f"10-15 档 21s 被迫切 rc={rc}"


TIER_SCRIPT = """第1集
1-1 夜 内 客厅
白薇：走。
第2集
2-1 夜 内 客厅
白薇：走。
第3集
3-1 夜 内 客厅
白薇：走。
第4集
4-1 夜 内 客厅
白薇：走。
第5集
5-1 夜 内 客厅
白薇：走。
第6集
6-1 夜 内 客厅
白薇：走。
第7集
7-1 夜 内 客厅
白薇：走。
第8集
8-1 夜 内 客厅
白薇：走。
第9集
9-1 夜 内 客厅
白薇：走。
第10集
10-1 夜 内 客厅
白薇：走。
第11集
11-1 夜 内 客厅
白薇：走。
第12集
"""


def _brief_tier(mode, ep):
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), TIER_SCRIPT)
    write(os.path.join(TMP, "_config.json"), json.dumps({
        "title": "档位自测", "style": "real", "genre": "男频", "aspect": "9:16",
        "tier_mode": mode, "video": {"ratio": "9:16", "enableSound": "on"}}, ensure_ascii=False))
    run([os.path.join(HERE, "storyboard.py"), "brief", "--project", TMP, "--ep", str(ep)])
    txt = read(os.path.join(TMP, "_jobs/storyboard", f"EP{ep:02d}.brief.txt"))
    m = re.search(r"档位：本集按「(卡前|卡后)」写", txt)
    return m.group(1) if m else "无"


def _red_eye_run(mutate):
    """改一处画面或声音行，跑 director 门禁，只看有没有 T0-D14（不看其他检查结果）。"""
    setup()
    write(_md_path(), mutate(read(_md_path())))
    rc, out = run([os.path.join(HERE, "check_storyboard.py"), "--project", TMP,
                   "--file", _md_path(), "--ep", "1", "--mode", "director"])
    return "T0-D14" in out


def t41_red_eye_in_picture_blocked():
    def mut(md):
        lines = md.split("\n")
        for i, ln in enumerate(lines):
            if ln.startswith("画面："):
                lines[i] = ln.rstrip("。") + "，红着眼圈看向画右。"
                break
        return "\n".join(lines)
    hit = _red_eye_run(mut)
    return hit, f"画面写「红着眼圈」→ T0-D14 {'有' if hit else '漏'}"


def t42_tear_line_allowed():
    def mut(md):
        lines = md.split("\n")
        for i, ln in enumerate(lines):
            if ln.startswith("画面："):
                lines[i] = ln.rstrip("。") + "，眼中带着泪光，抿了一下唇。"
                break
        return "\n".join(lines)
    hit = _red_eye_run(mut)
    return not hit, f"画面写「眼中带着泪光」→ T0-D14 {'误报' if hit else '没报'}"


def t43_dialogue_red_eye_allowed():
    def mut(md):
        lines = md.split("\n")
        for i, ln in enumerate(lines):
            if ln.startswith("声音：") and "“" in ln:
                m = re.search(r"“([^”]*)”", ln)
                lines[i] = ln[:m.start(1)] + "我红着眼也要说完，" + m.group(1) + ln[m.end(1):]
                break
        return "\n".join(lines)
    hit = _red_eye_run(mut)
    return not hit, f"台词原词带「红着眼」→ T0-D14 {'误报' if hit else '没报'}"


def t44_red_face_in_picture_blocked():
    def mut(md):
        lines = md.split("\n")
        for i, ln in enumerate(lines):
            if ln.startswith("画面："):
                lines[i] = ln.rstrip("。") + "，脸颊泛红，低下头。"
                break
        return "\n".join(lines)
    setup()
    write(_md_path(), mut(read(_md_path())))
    rc, out = run([os.path.join(HERE, "check_storyboard.py"), "--project", TMP,
                   "--file", _md_path(), "--ep", "1", "--mode", "director"])
    hit = "T0-D15" in out
    return hit, f"画面写「脸颊泛红」→ T0-D15 {'有' if hit else '漏'}"


def t45_shy_action_allowed():
    def mut(md):
        lines = md.split("\n")
        for i, ln in enumerate(lines):
            if ln.startswith("画面："):
                lines[i] = ln.rstrip("。") + "，耳尖一热，视线先错开，抿了一下唇。"
                break
        return "\n".join(lines)
    setup()
    write(_md_path(), mut(read(_md_path())))
    rc, out = run([os.path.join(HERE, "check_storyboard.py"), "--project", TMP,
                   "--file", _md_path(), "--ep", "1", "--mode", "director"])
    hit = "T0-D15" in out or "T0-D14" in out
    return not hit, f"画面写「耳尖一热、视线先错开」→ 红眼/脸红 {'误报' if hit else '没报'}"


def t40_tier_plan():
    got = {
        "精品1": _brief_tier("premium", 1), "精品11": _brief_tier("premium", 11),
        "常规10": _brief_tier("standard", 10), "常规11": _brief_tier("standard", 11),
        "下沉1": _brief_tier("downmarket", 1), "下沉11": _brief_tier("downmarket", 11),
    }
    want = {"精品1": "卡前", "精品11": "卡前", "常规10": "卡前", "常规11": "卡后",
            "下沉1": "卡后", "下沉11": "卡后"}
    bad = {k: (got[k], want[k]) for k in want if got[k] != want[k]}
    return not bad, f"档位计划 {got}（不等：{bad}）"


SEAM_SCRIPT = """第1集
1-1 夜 内 车站大厅
白薇：我们得赶紧上车了。
林川：车票在我这里。
第2集
2-1 夜 内 车站大厅
白薇：这节车厢不对劲。
林川：别碰那扇门。
第3集
"""


def _seam(ep2_shots, ep1_last=None, beats_c001_2=("2-1",)):
    """两集样本：EP01 收在车站大厅、白薇 C001-1；EP02 同一地点接着演。返回 seam_check 输出。"""
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), SEAM_SCRIPT)
    assets = {"assets": [
        {"name": "车站大厅", "type": "scene", "states": [{"sid": "S001-1", "label": "夜", "beats": ["1-1", "2-1"]}]},
        {"name": "白薇", "type": "char", "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1", "2-1"]},
                                                   {"sid": "C001-2", "label": "受伤", "beats": list(beats_c001_2)}]},
        {"name": "林川", "type": "char", "states": [{"sid": "C002-1", "label": "常态", "beats": ["1-1", "2-1"]}]}]}
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps(assets, ensure_ascii=False))
    ep1 = [(1, "白薇（C001-1）、林川（C002-1）", "车站大厅里人群涌动。", "白薇同期：“我们得赶紧上车了。”"),
           ep1_last or (2, "白薇（C001-1）、林川（C002-1）", "林川掏出车票。", "林川同期：“车票在我这里。”")]
    for ep, shots in ((1, ep1), (2, ep2_shots)):
        md = [f"# 第{ep}集", ""]
        for no, subj, pic, line in shots:
            md += [f"### 镜头{no:03d}｜6秒", f"主体：{subj}", f"画面：{pic}",
                   f"声音：{line}" if line else "声音：环境声。", ""]
        write(os.path.join(TMP, f"06_分镜/EP{ep:02d}.md"), "\n".join(md))
    return run([os.path.join(HERE, "seam_check.py"), "--project", TMP, "--ep", "all"])


def t22_seam_state_jump():
    ok_rc, ok_out = _seam([(1, "白薇（C001-1）、林川（C002-1）", "车站大厅里白薇回头。", "白薇同期：“这节车厢不对劲。”")])
    bad_rc, bad_out = _seam([(1, "白薇（C001-2）、林川（C002-1）", "车站大厅里白薇回头。", "白薇同期：“这节车厢不对劲。”")],
                            beats_c001_2=("9-1",))
    sched_rc, _ = _seam([(1, "白薇（C001-2）、林川（C002-1）", "车站大厅里白薇回头。", "白薇同期：“这节车厢不对劲。”")])
    ok = ok_rc == 0 and bad_rc == 1 and "J1 白薇" in bad_out and sched_rc == 0
    return ok, f"状态不变 rc={ok_rc}；跳到未排定状态 rc={bad_rc}（应 1）；跳到排定状态 rc={sched_rc}（应 0）"


def t23_seam_replay():
    rc, out = _seam([(1, "白薇（C001-1）、林川（C002-1）", "车站大厅里。", "林川同期：“车票在我这里。”"),
                     (2, "白薇（C001-1）", "白薇回头。", "白薇同期：“这节车厢不对劲。”")])
    rc2, out2 = _seam([(1, "白薇（C001-1）", "白薇回头。", "白薇同期：“这节车厢不对劲。”")],
                      ep1_last=(2, "白薇（C001-1）、林川（C002-1）", "林川拦住她。", "林川同期：“别碰那扇门。”"))
    ok = rc == 1 and "回放" in out and rc2 == 1 and "偷用下集" in out2
    return ok, f"下集开头回放上集台词 rc={rc}；上集结尾偷用下集台词 rc={rc2}（都应 1）"


def t24_coverage_reads_groups():
    # v2.2 起导演稿没有段头【参考】：coverage 必须从 groups.json 取组参考（曾经全剧读出 0 个状态）
    fresh()
    write(os.path.join(TMP, "06_分镜/EP01.md"), "# 第1集\n\n### 镜头001｜6秒\n主体：白薇\n画面：餐厅。\n")
    write(os.path.join(TMP, "06_分镜/EP02.md"), "# 第2集\n\n## 段1\n【参考】S009-1、C001-1\n")
    write(os.path.join(TMP, "_jobs/storyboard/EP01.groups.json"), json.dumps({"groups": [
        {"g": "G01", "refs": ["S001-1", "C001-1"]}, {"g": "G02", "refs": ["S001-1", "S002A-3"]}]}))
    sys.path.insert(0, HERE)
    import space as SP
    got = {k: sorted(v) for k, v in SP.storyboard_refs(TMP).items()}
    want = {"S001-1": ["EP01-G01", "EP01-G02"], "S002A-3": ["EP01-G02"], "S009-1": ["EP02-G01"]}
    return got == want, f"组参考 {got}（应 {want}：EP01 读 groups.json，EP02 旧稿退回段头）"


def t31_oblique_gate():
    # 斜俯是真实高机位：高度必须落在人与天花之间。缺 eye / 穿天花要拦，只比人眼高一点要提醒。
    sys.path.insert(0, HERE)
    import space as SP
    import build_jobs as BJ
    d = {"size": {"w": 8, "d": 7, "h": 3.4},
         "fixed": [{"id": "bed", "name": "床", "kind": "table", "rect": [1, 1, 2, 2]}]}
    base = {"view": "oblique", "at": [1.5, 1.5], "look": [5.0, 5.0],
            "why": "EP01-G01/G03 要看整间卧室的床与衣柜相对位置", "used_by": ["EP01-G01"]}
    good, _ = SP._oblique_errs(d, d["fixed"], dict(base, eye=3.0), "S001-1")
    no_eye, _ = SP._oblique_errs(d, d["fixed"], dict(base), "S001-1")
    high, _ = SP._oblique_errs(d, d["fixed"], dict(base, eye=3.3), "S001-1")
    _, low_warn = SP._oblique_errs(d, d["fixed"], dict(base, eye=2.0), "S001-1")
    bad_item, _ = SP._oblique_errs(d, d["fixed"], dict(base, eye=2.8, must_see=["sofa"]), "S001-1")
    # 提示词模板本身：12 个槽位填满后不能留 {xxx}
    tpl = BJ.scene_tpl("斜俯")
    filled = BJ.fill(tpl, {"style": "S", "w": "8", "d": "7", "front_cam": "南墙内侧",
                           "cam": "西北角", "eye": "3", "pitch": "26", "must_see": "床",
                           "walls": "北墙：衣柜", "anchor": "床", "light": "主光来自东窗",
                           "palette": "暖木、米白、墨绿"})
    left = re.findall(r"\{(\w+)\}", filled)
    ok = (not good and no_eye and high and low_warn and bad_item and not left
          and len(filled) > 200)
    # 俯角跟着 eye 与视距走：3 米高看 4 米远 → atan(1.4/4)≈19°；4.5 米看 3 米 → atan(2.9/3)≈44°
    s1 = BJ.oblique_slots({"views": {"oblique": {"at": [0, 0], "look": [4, 0], "eye": 3.0}}})
    s2 = BJ.oblique_slots({"views": {"oblique": {"at": [0, 0], "look": [3, 0], "eye": 4.5}}})
    ok = ok and s1 == {"eye": "3", "pitch": "19"} and s2 == {"eye": "4.5", "pitch": "44"}
    return ok, (f"合法 {len(good)} 缺eye {len(no_eye)} 穿天花 {len(high)} 低机位⚠ {len(low_warn)} "
                f"错构件 {len(bad_item)} 残留槽位 {left} 俯角 {s1['pitch']}°/{s2['pitch']}°")


def t33_asset_templates():
    """资产图模板固化：21:9 三格、胸线、锁骨与肩；三视图是角色真实身体 + 人台颈托封口 + 受限姿态。"""
    import importlib.util as u
    spec = u.spec_from_file_location("asset_prompts", os.path.join(HERE, "asset_prompts.py"))
    M = u.module_from_spec(spec)
    spec.loader.exec_module(M)

    face = M.face_prompt("<角色造型占位>")
    body = M.body_prompt("<角色造型占位>")
    body_collar = M.body_prompt("<角色造型占位>", True)

    need_face = ["真实商业美妆摄影棚拍，85mm焦段，软光",
                 "高光不过曝，暗部信息充足不死黑",
                 "是本角色的设定画报（肖像、三视图、细节特写、氛围图，含文字标注）",
                 "不得新增设定、替换服装或改变配色",
                 "21:9", "各占画幅宽度 32%",
                 "图片为三张真实头颈肩像", "上胸、锁骨及头部正面图",
                 "肩线允许被左右裁切",
                 "服装只作为下缘露出的领口上沿的颜色与材质参照",
                 "发型与配饰（耳饰、choker、发饰）的左右朝向以正面为解剖基准",
                 "反向提示词：镜像、斜侧", "完整胸部",
                 "面部占比优先于发尾完整",
                 "三格等高等宽、同一比例",
                 "这一格看的是头发", "散发就是垂落的散发，盘发就是同一个髻",
                 "不许为了露出后背把发型改掉",
                 "不执行角色提示词里的姿态与手势",
                 "头部严格垂直", "【肤色】", "【瞳色】",
                 "画面内不出现任何文字、字母、数字、标签与角度标注",
                 "三格背景为同一亮度值"]
    need_body = ["真实商业时尚摄影棚拍，85mm焦段，软光",
                 "第一张参考图是本角色的设定画报",
                 "4:3",
                 "画面里的身体是活人的身体",
                 "能看见细小的毛孔和一层几乎透明的绒毛",
                 "颈根以皮肤自然收口",
                 "颈根以下所有露出的部分都是活人的皮肤",
                 "不装任何硬质封口件",
                 "不出现伤口、血迹、肌肉组织、骨骼截面",
                 "只包含躯干、双臂、双手、双腿、鞋履",
                 "三格都必须看到两条独立的胳膊",
                 "角色描述里写的剧情动作、手势、视线、表情与重心一律不执行",
                 "中性站姿不把服装复位",
                 "单脚向前或向侧移不超过半个脚长",
                 "【同一套穿法】",
                 "滑落、脱到身侧、搭在手臂上",
                 "颈根收口线到鞋底只相当于完整身高的 87%–88%",
                 "颈根收口线到肩线只有可见高度的 7%",
                 "腰线 72%–74%",
                 "自脚底到胯线不得少于完整身高的 50%",
                 "这是漫剧资产，身材要优于常规真人的平均数据",
                 "只占格子宽度的 50%–62%",
                 "血迹、伤口、断颈、肌肉横截面"]
    miss_face = [k for k in need_face if k not in face]
    # 2026-12-06 用户令：裸肩（疑似大批量不过审的原因）与抗红词（实测无用）不许回潮
    back = [w for w in ("不穿衣物", "裸露的皮肤", "服装类的一件都不画", "没有红晕", "不泛红",
                        "异常红润", "腮红", "衣物、领口、肩带") if w in face]
    miss_face += [f"★回潮「{w}」" for w in back]
    miss_body = [k for k in need_body if k not in body]

    # 两种颈托接法必须互斥：露肩款落在锁骨线，立领款从领内伸出
    neck_in = M.NECKLINE_OPEN in body and M.NECKLINE_COLLAR not in body
    neck_out = M.NECKLINE_COLLAR in body_collar and M.NECKLINE_OPEN not in body_collar
    left = re.findall(r"\{(\w+)\}", face + body)
    # 角色段必须真的被插进去，不是空模板
    placed = "<角色造型占位>" in face and "<角色造型占位>" in body

    # 生图模型写死（2026-11-29 用户定 + 同日实测）：面部 21:9 用 3K；三视图 3:2 的 3K
    # 平台会报「生成失败，积分已返还」，同一节点降到 2K 立刻出图，所以三视图固定 2K。
    model_ok = (M.MODEL == "Seedream 5.5" and M.QUALITY == "3K"
                and getattr(M, "QUALITY_BODY", None) == "3K"
                and getattr(M, "RATIO_BODY", None) == "4:3")
    # 旧的错腰线（40%–43%，实际是胯的位置）不许回潮
    no_old_waist = "40%–43%" not in body
    # 肤色不再写死冷白：按角色定稿字段执行，身体不得比脸深、不得比脸暖（2026-12-01 用户令）
    # 2026-12-06 20:05 标准面部模板去掉了【肤色】段（肤色由角色段承载），只查三视图那侧的守卫
    skin_ok = ("冷白瓷肌" not in face
               and "身体不得比脸深" in body and "不取参考图的肤色" in body)

    ok = (not miss_face and not miss_body and neck_in and neck_out and not left
          and placed and model_ok and no_old_waist and skin_ok)
    return ok, (f"面部缺 {miss_face or '无'}；三视图缺 {miss_body or '无'}；"
                f"露肩颈托 {'有' if neck_in else '缺'}／立领颈托 {'有' if neck_out else '缺'}；"
                f"残留槽位 {left or '无'}；角色段 {'已插入' if placed else '没插'}；"
                f"旧腰线 {'无' if no_old_waist else '★回潮 40%–43%'}；"
                f"肤色 {'按定稿' if skin_ok else '★写死冷白或未禁身体取参考图肤色'}；"
                f"模型 {M.MODEL} 面部 {M.QUALITY} / 三视图 {getattr(M, 'QUALITY_BODY', '缺')} "
                f"{'✓' if model_ok else '✗ 必须 Seedream 5.5，面部 3K、三视图 2K'}")


def t34_stitch_6k():
    """合图默认等高贴齐（放大较矮者、两列齐平、细缝）；--equal none 退回原尺寸直贴；--width 仍可用。"""
    import importlib.util as u
    from PIL import Image
    spec = u.spec_from_file_location("stitch_assets", os.path.join(HERE, "stitch_assets.py"))
    M = u.module_from_spec(spec)
    spec.loader.exec_module(M)

    d = os.path.join(TMP, "_stitch")
    os.makedirs(d, exist_ok=True)
    a, b, out = (os.path.join(d, x) for x in ("face.png", "body.png", "out.png"))
    # 各埋一个定位色块：验证直贴时是 1:1，没有被 resize
    ia = Image.new("RGB", (2100, 900), (255, 255, 255))
    ia.putpixel((100, 100), (255, 0, 0))
    ia.save(a)                                                  # 21:9
    ib = Image.new("RGB", (1500, 1000), (255, 255, 255))
    ib.putpixel((100, 100), (0, 0, 255))
    ib.save(b)                                                  # 4:3

    # 默认：等高贴齐。高取较高者 1000，左边放大到 2333×1000，右边原样，缝 12
    size, sa, sb = M.stitch(a, b, out, 0)
    im = Image.open(out)
    wa = int(round(2100 * 1000 / 900))
    want = (wa + M.GAP_EQUAL + 1500, 1000)
    ok = im.size == size == want
    # 两列同高即齐平；中缝必须是白细缝，不能贴死
    mid_x = wa + M.GAP_EQUAL // 2
    seam = im.getpixel((mid_x, size[1] // 2))
    ok = ok and seam == (255, 255, 255)

    # --equal none：退回原尺寸直贴，两张 1:1、顶对齐、矮的下方留白
    gap, margin = 60, 40
    size2, _, _ = M.stitch(a, b, out + ".raw.png", 0, gap, margin, "top", "none")
    im2 = Image.open(out + ".raw.png")
    want_raw = (2 * margin + 2100 + gap + 1500, 1000 + 2 * margin)
    ok = ok and im2.size == size2 == want_raw
    # 色块必须落在原坐标上（缩放会移位或糊掉）
    ok = ok and im2.getpixel((margin + 100, margin + 100)) == (255, 0, 0)
    ok = ok and im2.getpixel((margin + 2100 + gap + 100, margin + 100)) == (0, 0, 255)
    # 左边矮 100px：左图下方应是白，不是被拉伸填满
    tail = im2.getpixel((margin + 500, margin + 950))
    ok = ok and tail == (255, 255, 255)

    # 显式 --width 仍要能锁总宽
    size3, _, _ = M.stitch(a, b, out + ".w.png", 6144, gap, margin)
    ok = ok and abs(size3[0] - 6144) <= 2

    # 命令行默认走合规版：任一边 <6000、比例 0.4–2.5（2026-12-01 平台硬线）
    size4, _, _, _ = M.stitch_fit(a, b, out + ".fit.png")
    im4 = Image.open(out + ".fit.png")
    r4 = size4[0] / size4[1]
    ok = ok and max(size4) < 6000 and 0.4 < r4 < 2.5 and im4.size == size4

    # 2026-12-07 起默认改成上下拼：上头部、下全身，全身先裁掉外围白边
    from PIL import ImageDraw
    pad = Image.new("RGB", (900, 700), (255, 255, 255))
    ImageDraw.Draw(pad).rectangle([100, 200, 800, 500], fill=(0, 0, 255))
    pad.save(out + ".pad.png")
    size5, _, _, cell5 = M.stitch_stack(a, out + ".pad.png", out + ".stack.png")
    im5 = Image.open(out + ".stack.png")
    top_rgb = im5.getpixel((size5[0] // 2, 20))
    bot_rgb = im5.getpixel((size5[0] // 2, size5[1] - 20))
    # 上红下蓝＝顺序对；下半高明显小于未裁的 700×缩比＝裁边生效
    ok5 = top_rgb[0] > 200 and bot_rgb[2] > 200 and cell5[2] < 500
    ok = ok and ok5 and im5.size == size5 and max(size5) < 6000 and 0.4 < size5[0] / size5[1] < 2.5

    return ok, (f"等高 {size[0]}×{size[1]}（应 {want[0]}×{want[1]}），中缝 {seam}；"
                f"直贴 {size2[0]}×{size2[1]}（应 {want_raw[0]}×{want_raw[1]}），色块 1:1，左底留白 {tail}；"
                f"限宽版 {size3[0]}×{size3[1]}；合规版 {size4[0]}×{size4[1]}＝{r4:.2f}；"
                f"上下版 {size5[0]}×{size5[1]}（上 {cell5[0]}×{cell5[1]} 下 {cell5[0]}×{cell5[2]}，裁边{'生效' if ok5 else '没生效'}）")


def t35_ghost_templates():
    """v2 人台方案（--ghost）：三元素版式、无头无颈、两套 style、比例默认用修正值。"""
    import importlib.util as u
    spec = u.spec_from_file_location("asset_prompts", os.path.join(HERE, "asset_prompts.py"))
    M = u.module_from_spec(spec)
    spec.loader.exec_module(M)

    real = M.ghost_prompt("<角色造型占位>", "real", "3:2")
    real169 = M.ghost_prompt("<角色造型占位>", "real", "16:9")
    d3 = M.ghost_prompt("<角色造型占位>", "3d", "3:2")
    old = M.ghost_prompt("<角色造型占位>", "real", "3:2", True)
    collar = M.ghost_prompt("<角色造型占位>", "real", "3:2", False, True)
    slit_l = M.ghost_prompt("月白缎面绣鞋，开衩从腰侧开到大腿中段", "real", "3:2", False, True, "left")
    # 蒸馏版：角色段的脸色发型与姿态必须被删掉，服装身材后背要留，总字数压到四成以内
    fake = ("鹅蛋脸偏长，颧骨高，眼尾上挑，右眼尾有一颗小痣，唇形偏薄，发间一支白玉簪；"
            "骨架成熟，肩线平、腰细、胯圆；交领右衽月白重缎长袍，立领只到锁骨上方；"
            "开衩从腰侧开到大腿中段，站定时合拢；脚下月白缎面绣鞋；"
            "右手抬到颈后，指尖碰着链扣、没有解；下颌微抬，目光平视。")
    slim = M.slim_prompt(fake, "real", "3:2", True, "left")
    slim_ratio = len(slim) / len(M.ghost_prompt(fake, "real", "3:2", False, True, "left"))
    slim_ok = (slim_ratio < 0.45 and "眼尾上挑" not in slim and "白玉簪" not in slim
               and "指尖碰着链扣" not in slim and "下颌微抬" not in slim
               and "交领右衽" in slim and "开衩从腰侧开到大腿中段" in slim
               and "站定时合拢" not in slim and "薄底平跟的绣鞋" in slim)
    guard_ok = ("高跟鞋、细跟" in slit_l and "开衩被收窄" in slit_l
                and "高跟鞋、细跟" not in M.ghost_prompt("尖头高跟鞋", "real"))

    need = [
        "第一张参考图是本角色的设定画报",
        "这张图没有头，参考图上有头也不许照搬",
        "全图只有三个服装展示人台",
        "隐形模特效果（ghost mannequin）",
        "人台头部、脸、五官、头发、颈部及头部配饰完全不存在",
        "哑光、无毛孔、与皮肤材质明显不同",
        "露肩、无领、深 V 款式",
        "收口顶端到肩线的距离只有可见高度的 7%",
        "从左到右依次为正面、标准90度正侧面、背面",
        "三台等高、等距、脚底同线",
        "只包含躯干、双臂、双手、双腿、鞋履",
        "每台都是两臂两腿、十个手指",
        "占格子高度的 94%–96%",
        "只占格子宽度的 50%–62%",
        "绝不向上伸出颈柱、颈托、立柱",
        "领带结正好压在领口最上一颗扣子上",
        "鞋履必须是同一双",
        "写绣鞋、布鞋、锦鞋、皂靴、软底鞋的，画成薄底平跟鞋",
        "开衩是这套造型的关键特征",
        "全图禁止水平镜像",
        "以下五条是硬约束，任何一条不满足，整张图作废",
        "三格顶部不出现任何颈柱、颈托、立柱或圆柱体",
        "最后按五条硬约束自查一遍",
        "肩背、手臂、手、腿、脚踝的肤色必须与参考图里人物的脸完全一致",
        "不许出现人台本体的米白、象牙白、塑料白",
        "结头压在后领顶端正中",
        "角色描述里的剧情动作、手势、视线、神情与重心不执行",
        "三台是同一个人、同一套穿法",
        "肩颈收口到鞋底只相当于完整身高的 87%–88%",
        "腰线 72%–74%",
        "头身比女性 7.8–8.2、男性 8.2–8.6",
        "颈柱", "肩背垂发", "项圈、choker",
        "<角色造型占位>",
    ]
    miss = [k for k in need if k not in real]

    # 版式不能被带回 v2 的五元素：出现左列、头肩、五元素就是又拼回总图了
    back = [k for k in ("左列", "左头肩", "五元素", "五个元素", "头肩特写") if k in real]
    # 默认不许用 v2 的旧腰线，只有 --v2-numbers 才切回去
    old_off = "40%–43%" not in real and "40%–43%" in old and "7.5 至 8 头身" in old
    # 两套 style 的媒介句必须分叉：real 禁 3D CG，3d 必须禁低模且写非实拍
    style_ok = ("3D CG" in real and "低模" not in real
                and "低模" in d3 and "3D CG" not in d3 and "非实拍照片" in d3)
    # 画幅不同，单格宽高比也要跟着变
    ratio_ok = "1:2.1 至 1:2.3" in real and "1:2.3 至 1:2.5" in real169 and "16:9" in real169
    # 槽位必须被填掉
    left = re.findall(r"\{(\w+)\}", real + real169 + d3)
    # 颈根两种接法互斥：默认露肩兜底，--collar 给立领收口（白薇 C003-2 那种交领立领袍）
    neck_in = M.GHOST_NECK_OPEN in real and M.GHOST_NECK_COLLAR not in real
    neck_out = (M.GHOST_NECK_COLLAR in collar and M.GHOST_NECK_OPEN not in collar
                and "立领的上缘就是收口线" in collar
                and "领子上缘只比肩线高出一指半到两指" in collar
                and "前文那个 7% 是封片能到的最高点，不是领子的高度" in collar)

    slit_ok = ("必须落在画面的左半边" in slit_l and "必须落在画面的左半边" not in real)
    ok = (not miss and not back and old_off and style_ok and ratio_ok and not left
          and neck_in and neck_out and guard_ok and slit_ok and slim_ok)
    return ok, (f"缺句 {miss or '无'}；版式回潮 {back or '无'}；"
                f"旧腰线 {'只在 --v2-numbers 出现' if old_off else '★默认漏了或没切回'}；"
                f"两套 style {'分叉正确' if style_ok else '★媒介句串了'}；"
                f"画幅格宽 {'随画幅变' if ratio_ok else '★没变'}；"
                f"颈根 露肩{'有' if neck_in else '★缺'}／立领{'有' if neck_out else '★缺'}；"
                f"画面侧开衩 {'可指定' if slit_ok else '★没接上'}；动态禁止串 {'按卡补' if guard_ok else '★失灵'}；"
                f"蒸馏 {round(slim_ratio * 100)}% {'✓' if slim_ok else '★删错了或没压下来'}；"
                f"残留槽位 {left or '无'}")



def t36_design_rules():
    """02 模板的设计总则与肉感写法不许被删（2026-11-29 校服与大胸两次翻车后补）"""
    md = io.open(os.path.join(os.path.dirname(HERE), "references", "02_资产提示词模板.md"), encoding="utf-8").read()
    must = [
        "先写一句定性，再写八项",
        "配色不许落在模板色上",
        "设计点必须画得出来",
        "禁止用形容词写身材",
        "胸省被完全撑开",
        "外套敞开不扣",
        "藏青外套，深蓝外套，navy blazer",
    ]
    miss = [x for x in must if x not in md]
    # 反向：模板里不许再出现「不是模特架子」这类纯否定堆砌（已被正向描述取代）
    bad = "不是模特架子、不是服装道具、不是假人模型" in md
    return (not miss and not bad,
            f"缺 {miss if miss else '无'}；否定堆砌 {'还在' if bad else '无'}")


def t37_state_template():
    """多状态默认形态＝无头全身三视图 B（2026-11-30）：装造声明在、参考换成首状态合图、不写剧情。"""
    import importlib.util as u
    spec = u.spec_from_file_location("asset_prompts", os.path.join(HERE, "asset_prompts.py"))
    M = u.module_from_spec(spec)
    spec.loader.exec_module(M)

    st = M.state_prompt("<角色造型占位>", False, {"slit": "无", "back": ""}, "药浴湿身")
    uni = M.union_prompt("<角色造型占位>")

    need = ["【只出装造，不出剧情画面】", "纯白背景与三个无头的全身视图",
            "没有水面与浴桶", "没有床榻", "只取身材与这一套装扮",
            "该角色这一套装造的资产合图", "一律沿用参考图", "4:3", "三格等距", "颈根", "只包含躯干、双臂、双手、双腿、鞋履",
            "【同一套穿法】", "【比例】", "角色造型占位"]
    miss = [x for x in need if x not in st]
    # 不许回潮成 p3a 的「设定画报」参考，也不许把三视图做成带脸
    old_ref = "第一张参考图是本角色的设定画报" in st
    miss_lock = M.G.required_missing(st, "body")
    # U 只服务头身同变：单人、全身、不拼版、无人台
    need_uni = ["纯白无缝背景", "全身完整入画", "不拼版", "不出现服装展示人台", "脸只从参考图取"]
    miss_uni = [x for x in need_uni if x not in uni]
    ok = not miss and not old_ref and not miss_lock and not miss_uni
    return ok, (f"B 缺 {miss or '无'}；旧画报参考 {'回潮' if old_ref else '无'}；"
                f"锁 {miss_lock or '齐'}；U 缺 {miss_uni or '无'}")


def t38_pair_verify():
    """产物形态门禁（2026-11-30）：三件套齐才过；05_多状态 里出现单张剧情图必须红。"""
    import importlib.util as u
    from PIL import Image
    spec = u.spec_from_file_location("pair_mod", os.path.join(HERE, "pair.py"))
    PAI = u.module_from_spec(spec)
    spec.loader.exec_module(PAI)

    d = os.path.join(TMP, "_pairtest")
    for sub in ("01_总表", "04_精修", "05_多状态"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    assets = {"assets": [{"id": "C001", "name": "测试", "type": "char",
                          "states": [{"sid": "C001-1"}, {"sid": "C001-2"}]}]}
    pair = {"chars": {"C001": {
        "faces": [{"id": "F01", "label": "初始", "trigger": "初始", "states": ["C001-1", "C001-2"]}],
        "bodies": [{"id": "B01", "state": "C001-1"}, {"id": "B02", "state": "C001-2"}]}},
        "states": {"C001-1": {"face": "F01", "body": "B01", "union": None},
                   "C001-2": {"face": "F01", "body": "B02", "union": None}}}
    io.open(os.path.join(d, "01_总表", "assets.json"), "w", encoding="utf-8").write(
        json.dumps(assets, ensure_ascii=False))
    io.open(os.path.join(d, "01_总表", "配对.json"), "w", encoding="utf-8").write(
        json.dumps(pair, ensure_ascii=False, indent=1))
    Image.new("RGB", (2100, 900), "white").save(os.path.join(d, "04_精修", "C001-1_面部.png"))
    for s in ("C001-1", "C001-2"):
        Image.new("RGB", (1500, 1000), "white").save(os.path.join(d, "04_精修", s + "_三视图.png"))
        Image.new("RGB", (3000, 1000), "white").save(os.path.join(d, "04_精修", s + "_资产合图.png"))

    import contextlib
    buf0 = io.StringIO()
    with contextlib.redirect_stdout(buf0):
        rc_clean = PAI.verify(d)                   # 三件套齐、没有多余单图 → 0
    Image.new("RGB", (1600, 900), "white").save(os.path.join(d, "05_多状态", "C001-2_试跑.png"))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_story = PAI.verify(d)                   # 16:9 剧情单图且没标 union → 1
    out = buf.getvalue()
    caught = "绕过了两段式" in out and "C001-2_试跑" in out
    # 缺 配对.json 时 check 必须红（build_jobs 的 pair_gate 依赖它）
    os.remove(os.path.join(d, "01_总表", "配对.json"))
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc_nopair = PAI.check(d)
    ok = rc_clean == 0 and rc_story == 1 and caught and rc_nopair == 1 and "缺配对表" in buf2.getvalue()
    return ok, (f"齐套 rc={rc_clean}(应0)；剧情图 rc={rc_story}(应1) 抓到={caught}；"
                f"缺配对表 rc={rc_nopair}(应1)")


def t39_state_prompt_gate():
    """check_prompts 的多状态必含项：没装造结构、正向写成剧情画面、设计模块八项缺项、
    资产图设计模块缺节或缺项，都必须红（2026-11-30 后四条全为硬 ✗）。"""
    import importlib.util as u
    spec = u.spec_from_file_location("check_prompts", os.path.join(HERE, "check_prompts.py"))
    CP = u.module_from_spec(spec)
    spec.loader.exec_module(CP)

    P = os.path.join(TMP, "_pairtest")            # 没有配对表 → 不按 no_costume 放行
    mod = ("1. 头部三视 F：21:9 三格\n2. 全身三视 B：4:3 无头三格\n3. 纯白底：单一亮度值\n"
           "4. 一个朝向：正→侧→背\n5. 无人台：活人身体\n6. 拼版说明：左列 F ＋ 右列 B")
    feat8 = ("色彩三色：朱红为主\n材质语言：重锦\n形状语言：硬朗直线\n剪影辨识：高髻＋宽肩\n"
             "面部特征锚点：左眉断痕\n服装自上而下：交领长袍、腰封、皂靴\n"
             "姿态基线：重心压左腿\n连续性锁定句：见下节")
    good_sec = {"关键视觉特征": feat8, "资产图设计模块": mod}
    good = CP.state_structure_errs(P, "C001-2", good_sec, "朱红重锦长袍，交领右衽，腰封收在胸下三指")
    no_garment = CP.state_structure_errs(P, "C001-2", {"关键视觉特征": "气质：冷"}, "静态站姿")
    scene = CP.state_structure_errs(P, "C001-2", good_sec, "水面没过腰线一掌，蒸汽弥漫，湿发贴颈")
    # 湿身写成皮肤痕迹不算场景
    wet_ok = CP.state_structure_errs(
        P, "C001-2", good_sec, "皮肤挂一层水膜，湿衣贴住肩背，发梢滴水")
    # 设计模块八项缺项 / 缺「资产图设计模块」一节，都要红
    miss8 = CP.state_structure_errs(P, "C001-2", {"关键视觉特征": "色彩三色：朱红", "资产图设计模块": mod}, "朱红长袍")
    nomod = CP.state_structure_errs(P, "C001-2", {"关键视觉特征": feat8}, "朱红长袍")
    ok = (not good and no_garment and scene and not wet_ok and miss8 and nomod)
    return ok, (f"合格稿 {len(good)} 条（应0）；无装造 {len(no_garment)} 条（应>0）；"
                f"剧情画面 {len(scene)} 条（应>0）；湿身痕迹 {len(wet_ok)} 条（应0）；"
                f"八项缺项 {len(miss8)} 条（应>0）；缺设计模块 {len(nomod)} 条（应>0）")


def t46_tension_gate():
    """设计定稿门禁（2026-12-01）：合格稿过；缝死、缺落点、只写心理、锚点没进 02 必红。"""
    import importlib.util as u
    spec = u.spec_from_file_location("check_tension", os.path.join(HERE, "check_tension.py"))
    CT = u.module_from_spec(spec)
    spec.loader.exec_module(CT)

    P = os.path.join(TMP, "_design_gate")
    d = os.path.join(P, "01_总表", "设计")
    os.makedirs(d, exist_ok=True)
    md = """# C901-1 测试 · 设计定稿

## a 题材
- 题材：仙侠、修真、古风
- 材质主线：素绢、玉扣
- 题材禁写：无

## b 骨架
- B节：启用｜年龄：成年（25岁）｜依据：情感线
- 定性：一套为她改过的窄袖素绢长袍
- 主机制：结构延迟
- 副机制：未完成
- 重点部位：胸、腰
- 机制落地：斜襟三枚盘扣，解开顺序从右向左

## c 料色光
- 材质语言：素绢做面，玉扣做关
- 配色：身份色 月白素绢 65%｜反色 玄青缎 30%｜失控色 朱红丝线 5%
- 肤色：冷白，明度高，不带暖黄
- 光位：主光侧上方略偏后，腰侧留一道暗

## d 形
- 形状语言：直线为主，腰侧一道弧
- 目标剪影：窄袖直身，斜襟一道斜线

## e 落地
- 服装拆解：发簪—立领—斜襟—窄袖—腰封—长裙—布鞋
- 分件总数：4
- 姿态基线：静止直立
- 连续性锁定句：鹅蛋脸，眉平，鼻直，唇薄，黑发，肤色偏冷

## f 校验
- 可画性：斜襟与盘扣均有先验；腰封有专名；能与相邻结构一句话分开；正面与侧面视图可见
- 三视图一致性：正面看斜襟三道扣；侧面看腰封压痕；背面完整一片
- 关：斜襟第三枚盘扣｜部位：胸｜可解：从右向左逐枚解开｜当前：扣袢被拉成椭圆
- 正在失败：腰｜锚点：后腰左侧带结｜现象：结头滑到带孔外半寸｜尚未：整条腰封松脱
- 落点：胸｜锚点：斜襟第三枚盘扣｜证据：扣眼被拉成椭圆｜视图：正面
- 落点：腰｜锚点：后腰左侧带结｜证据：腰侧布面绷出三道斜褶｜视图：侧面、背面
- 障碍：立领与腰封仍承担身份
- 完成度：0.5｜方向：下一枚盘扣将要脱开
- 关闭式处理：无
- 剪影回看：窄袖直身仍成立
"""
    fp = os.path.join(d, "C901-1.md")
    pos = ("月白素绢窄袖长袍，胸前的斜襟第三枚盘扣扣袢被拉成椭圆，"
           "后腰左侧带结滑到带孔外半寸，腰侧布面绷出三道斜褶。")

    def errs(text, prompt=pos):
        write(fp, text)
        return CT.design_errs(P, "C901-1", prompt)

    good = errs(md)
    closed = errs(md.replace("扣袢被拉成椭圆", "缝死，不再打开"))
    no_land = errs(md.replace(
        "- 落点：腰｜锚点：后腰左侧带结｜证据：腰侧布面绷出三道斜褶｜视图：侧面、背面\n", ""))
    mental = errs(md.replace("结头滑到带孔外半寸", "她想被看见"))
    no_anchor = errs(md, "月白素绢窄袖长袍，腰侧有三道斜褶。")
    write(fp, md)
    block = CT.preservation_block(P, "C901-1")
    preserved = ("【角色资产定稿保留】" in block and "斜襟第三枚盘扣" in block
                 and "后腰左侧带结" in block and "中性姿态" in block)
    ok = bool(not good and closed and no_land and mental and no_anchor and preserved)
    return ok, (f"合格 {len(good)}（应0）；缝死 {len(closed)}；缺落点 {len(no_land)}；"
                f"心理当现象 {len(mental)}；锚点缺 {len(no_anchor)}；保留块 {'有' if preserved else '缺'}")


def _poster_fixture():
    """P7 新流程样本：原文卡 + 清单（都市豪门 3D，冷感纤细）。返回 (P, card, lst)。"""
    P = os.path.join(TMP, "_poster_gate")
    d = os.path.join(P, "01_总表", "设计")
    os.makedirs(d, exist_ok=True)
    write(os.path.join(P, "00_剧本.txt"),
          "第1集\n林晚，二十六岁，沈氏集团的首席设计师。她一身黑色丝绒长裙，高开衩，腰间一条细细的金色腰链。"
          "她身段极好，走路带风。众人都说她是冰山美人。\n")
    write(os.path.join(P, "_config.json"), json.dumps({"theme": "都市豪门", "style": "3d"}, ensure_ascii=False))
    card = ("# C901-1 林晚 原文卡\n\n| 集 | 原句 | 类 | 对应插槽 | 可展开度 |\n|---|---|---|---|---|\n"
            "| 1 | 林晚，二十六岁 | ②年龄 | ③ | 不可展开 |\n"
            "| 1 | 沈氏集团的首席设计师 | ①身份 | ③ | 不可展开 |\n"
            "| — | 剧本未写 | ③外貌 | ④ | — |\n"
            "| 1 | 她一身黑色丝绒长裙，高开衩，腰间一条细细的金色腰链 | ④装束 | ⑦ | 可展开 |\n"
            "| 1 | 她身段极好，走路带风 | ⑤体态 | ⑤ | 可展开 |\n"
            "| 1 | 众人都说她是冰山美人 | ⑥评价 | ⑪ | 可展开 |\n")
    lst = {
        "线": "3D", "名": "林晚", "题材": "都市豪门", "角色级": "主要",
        "材质插槽": ["丝绒的绒面光泽"],
        "③": {"年龄": "二十六岁", "身份": "集团首席设计师"},
        "④": {"发": ["黑色及腰直发"], "肤": ["冷白皮"],
              "眼": {"型": "狭长凤眼", "尾": "眼尾上挑", "瞳": "深褐色瞳孔"},
              "鼻": {"梁": "鼻梁高挺", "头": "鼻头小巧"}, "唇": {"形": "薄唇", "色": "豆沙红", "微动态": "唇角微抿"}},
        "⑤": {"A": "A2", "B": "B2", "C": "C2", "E": "E2", "D": "D3", "组合": "冷感纤细", "版本": "满"},
        "⑥": ["指尖修长"],
        "⑦": {"主色": ["黑"], "品类": "丝绒长裙", "定性": "一件只为她改过的高定",
              "剪裁结构": ["剪裁大胆贴身", "高开衩", "腰间一条细金腰链"], "材质": "丝绒吃光",
              "装饰": ["裙摆一圈细碎金线"], "密度": "克制，但每一处都精致",
              "密度依据": {"世界观": "都市豪门讲究高级克制不堆砌", "剧情": "她是设计师，审美冷静自持"},
              "设计特征": ["布料比身材紧一号"], "主机制": "材料诚实"},
        "⑧": [], "⑨": {"鞋": "黑色细带高跟鞋", "腿": ""}, "⑩": None, "⑪": ["冷", "静", "不容靠近"],
        "来源": {"材质插槽": "推断:原文写黑色丝绒长裙，所以给丝绒光泽", "③": "原文卡:1,2", "④": "题材:都市豪门",
                 "⑤": "档位:冷感纤细", "⑥": "推断:设计师身份，手是她工作的工具",
                 "⑦.主色": "原文卡:4", "⑦.品类": "原文卡:4", "⑦.定性": "题材:都市豪门", "⑦.剪裁结构": "原文卡:4",
                 "⑦.材质": "原文卡:4", "⑦.装饰": "题材:都市豪门", "⑦.密度": "推断:世界观与剧情两句见密度依据",
                 "⑦.设计特征": "题材:都市豪门", "⑨": "推断:晚礼服配细带高跟鞋是常见搭配", "⑪": "原文卡:6"},
    }
    return P, card, lst


def t57_poster_gate():
    """P7 原文卡 + 清单门禁：合格过、check_tension 走新路；十类错误各自必红。"""
    import copy
    import importlib.util as u
    sys.path.insert(0, HERE)
    spec = u.spec_from_file_location("assemble_poster", os.path.join(HERE, "assemble_poster.py"))
    A = u.module_from_spec(spec)
    spec.loader.exec_module(A)
    spec = u.spec_from_file_location("check_tension", os.path.join(HERE, "check_tension.py"))
    CT = u.module_from_spec(spec)
    spec.loader.exec_module(CT)
    P, card, lst = _poster_fixture()
    cp, lp = A.card_path(P, "C901-1"), A.list_path(P, "C901-1")

    def run_case(c=card, l=lst):
        if c is None:
            if os.path.isfile(cp):
                os.remove(cp)
        else:
            write(cp, c)
        write(lp, json.dumps(l, ensure_ascii=False))
        return A.poster(P, "C901-1")

    def mut(fn):
        x = copy.deepcopy(lst)
        fn(x)
        return run_case(l=x)[2]

    text, neg, good = run_case()
    ct_errs = CT.design_errs(P, "C901-1")
    route = (CT.is_new(P, "C901-1") and not ct_errs and CT.preservation_block(P, "C901-1") == ""
             and CT.skin_of(P, "C901-1") == "冷白皮")
    shape = ("身形纤细，胸腰臀有体量、腰极细、胯宽、臀线高，腿极长。" in text and "高开衩" in text
             and neg == ["大 logo", "满身水钻", "廉价蕾丝", "职业套装感"])
    bad = {
        "缺原文卡": run_case(c=None)[2],
        "原句造假": run_case(c=card.replace("走路带风", "走路带火"))[2],
        "一个词标可展开": run_case(c=card.replace("众人都说她是冰山美人", "冰山美人").replace(
            "走路带风。众人都说她是冰山美人", "走路带风。冰山美人"))[2],
        "主角 D1": mut(lambda x: (x["⑤"].update(D="D1"), x["⑤"].pop("组合"))),
        "组合不在题材候选": mut(lambda x: x["⑤"].update(A="A3", B="B4", C="C2", E="E2", D="D2", 组合="满体量")),
        "结构词无原句": mut(lambda x: x["⑦"]["剪裁结构"].append("交叉领口")),
        "竖瞳": mut(lambda x: x["④"]["眼"].update(瞳="金色竖瞳")),
        "同句两个位置词": mut(lambda x: x["⑥"].__setitem__(0, "胸前与胯前各压一枚饰片")),
        "密度缺依据": mut(lambda x: x["⑦"].pop("密度依据")),
        "设计特征两条": mut(lambda x: x["⑦"]["设计特征"].append("有一处没系好")),
        "来源乱写": mut(lambda x: x["来源"].update({"⑥": "我觉得"})),
        "超字数": mut(lambda x: x["⑥"].extend(["耳垂上挂着一粒很小的黑珍珠耳钉，颈侧有一颗浅浅的痣"] * 8)),
    }
    soft_ok = not mut(lambda x: x["⑪"].__setitem__(2, "妩媚"))     # 妩媚已降软
    write(cp, card)
    write(lp, json.dumps(lst, ensure_ascii=False))
    miss = [k for k, v in bad.items() if not v]
    ok = not good and route and shape and not miss and soft_ok
    return ok, (f"合格 {len(good)}（应0）{good[:2] if good else ''}；check_tension 新路={'对' if route else '错'}；"
                f"⑤满版句与负面行={'对' if shape else '错'}；漏拦 {miss or '无'}；妩媚降软={'是' if soft_ok else '否'}")


def t58_poster_regress():
    """P10 回归：只开 11 个结构开关，7 条样本 ≥2 条逐字一致、最低相似度 0.9935；全开关 7/7 逐字。"""
    rc, out = run([os.path.join(HERE, "assemble_poster.py"), "--regress"])
    m = re.search(r"逐字一致 (\d)/7，最低相似度 ([\d.]+)", out)
    import importlib.util as u
    spec = u.spec_from_file_location("assemble_poster", os.path.join(HERE, "assemble_poster.py"))
    A = u.module_from_spec(spec)
    spec.loader.exec_module(A)
    L = json.load(io.open(os.path.join(A.REG_DIR, "lists.json"), encoding="utf-8"))
    S = json.load(io.open(A.REG_SAMPLES, encoding="utf-8"))
    full = sum(A.assemble(L[k], all_switches=True, fixed=False) == S[i] for i, k in enumerate(A.REG_ORDER))
    # 2026-12-06：④ 后固定字段【无异常红晕、脸红】默认每条都带，且紧跟在 ④ 句号之后、⑤ 之前
    fixed = all(A.assemble(L[k]).count(A.NO_FLUSH) == 1
                and A.assemble(L[k]).replace(A.NO_FLUSH, "", 1) == A.assemble(L[k], fixed=False)
                and ("。" + A.NO_FLUSH + A.body_sentence(L[k]["⑤"], A._switches(L[k]))) in A.assemble(L[k])
                for k in A.REG_ORDER)
    ok = rc == 0 and bool(m) and full == 7 and fixed
    return ok, f"rc={rc}；{m.group(0) if m else '没读到结果'}；全开关逐字 {full}/7；④后固定字段={'对' if fixed else '错'}"


def t60_full_change_route():
    """完全换装路由（2026-12-06 用户令）：full_change 才出新画报；其余状态基准＝最近的完全换装或首状态；
    full_change 必须开新 F、不能标在首状态；新大头三视图挂两张参考且锁仍齐；B 参考沿用衣服。"""
    import importlib.util as u
    import contextlib
    sys.path.insert(0, HERE)
    spec = u.spec_from_file_location("pair_fc", os.path.join(HERE, "pair.py"))
    PAI = u.module_from_spec(spec)
    spec.loader.exec_module(PAI)
    spec = u.spec_from_file_location("asset_prompts_fc", os.path.join(HERE, "asset_prompts.py"))
    AP = u.module_from_spec(spec)
    spec.loader.exec_module(AP)

    d = os.path.join(TMP, "_fulltest")
    os.makedirs(os.path.join(d, "01_总表"), exist_ok=True)
    sids = ["C001-1", "C001-2", "C001-3", "C001-4"]
    assets = {"assets": [{"id": "C001", "name": "测试", "type": "char",
                          "states": [{"sid": s} for s in sids]}]}
    io.open(os.path.join(d, "01_总表", "assets.json"), "w", encoding="utf-8").write(
        json.dumps(assets, ensure_ascii=False))

    def pair_doc(fc_sid="C001-3", f2=("C001-3", "C001-4"), extra=None):
        f1 = [s for s in sids if s not in f2]
        faces = [{"id": "F01", "label": "初始", "trigger": "初始", "states": f1}]
        if f2:
            faces.append({"id": "F02", "label": "换装", "trigger": "换装", "states": list(f2)})
        rows = {}
        for i, s in enumerate(sids):
            rows[s] = {"face": "F02" if s in f2 else "F01", "body": f"B{i + 1:02d}", "union": None}
        if fc_sid:
            rows[fc_sid]["full_change"] = True
        for k, v in (extra or {}).items():
            rows[k].update(v)
        return {"chars": {"C001": {"faces": faces,
                                   "bodies": [{"id": f"B{i + 1:02d}", "state": s} for i, s in enumerate(sids)]}},
                "states": rows}

    def rc_of(doc):
        io.open(os.path.join(d, "01_总表", "配对.json"), "w", encoding="utf-8").write(
            json.dumps(doc, ensure_ascii=False))
        with contextlib.redirect_stdout(io.StringIO()):
            return PAI.check(d)

    good = pair_doc()
    bases = [PAI.base_of(good, sids, s) for s in sids]
    base_ok = bases == ["C001-1", "C001-1", "C001-3", "C001-3"]
    over = PAI.base_of(pair_doc(extra={"C001-4": {"base": "C001-1"}}), sids, "C001-4") == "C001-1"
    rc_good = rc_of(good)
    rc_first = rc_of(pair_doc(fc_sid="C001-1", f2=()))                       # 首状态标 full_change
    rc_oldf = rc_of(pair_doc(f2=()))                                          # 完全换装没开新 F
    rc_badbase = rc_of(pair_doc(extra={"C001-4": {"base": "C001-2"}}))       # 基准不是首/完全换装
    rc_late = rc_of(pair_doc(extra={"C001-2": {"base": "C001-3"}}))          # 基准比自己晚
    rc_good2 = rc_of(good)
    fc_flag = AP.is_full_change(d, "C001-3") and not AP.is_full_change(d, "C001-2")

    face = AP.face_prompt("<角色占位>", full_change=True)
    # 2026-12-06 用户给了新模板：两张参考用 {{Image 1}}/{{Image 2}} 指代，编译时换成 {{Node <id>}}
    # 2026-12-06 20:27 换装模板换成用户新稿：没有【左右基准】、【服装按参考图】、肤色/瞳色槽
    face_ok = ("是本角色这一套新造型" in face and "延用其所有面部信息" in face
               and "必须与第二张参考图是同一个人" in face
               and "服装只作为下缘露出的领口上沿的颜色与材质参照" in face
               and "{{Image 2}}" in face
               and "<角色占位>" in face
               and "{装造参考}" not in face and "{脸部参考}" not in face
               and "{肤色}" not in face and "{瞳色}" not in face)
    face_lock = AP.G.required_missing(face, "face")
    plain = AP.face_prompt("<角色占位>")
    # 2026-12-06 20:05 标准模板把「服装按参考图」换成「只作领口上沿的颜色与材质参照」，照样算穿着
    plain_ok = ("第二张参考图" not in plain and "裸肩" not in plain
                and ("【服装按参考图】" in plain or "领口只露上沿" in plain))
    poster_ok = "只用来锁脸" in AP.POSTER_FACE_REF and "一律不沿用" in AP.POSTER_FACE_REF
    b_keep = "一律沿用参考图" in AP.REF_ANCHOR_STATE and "这一套装造的资产合图" in AP.REF_ANCHOR_STATE

    ok = (base_ok and over and rc_good == 0 and rc_good2 == 0 and rc_first == 1 and rc_oldf == 1
          and rc_badbase == 1 and rc_late == 1 and fc_flag and face_ok and not face_lock
          and plain_ok and poster_ok and b_keep)
    return ok, (f"基准={bases}（{'对' if base_ok else '错'}）/base 覆盖={over}；合格 rc={rc_good}；"
                f"首状态标 rc={rc_first}、没开新 F rc={rc_oldf}、基准非法 rc={rc_badbase}、基准偏晚 rc={rc_late}（应全 1）；"
                f"is_full_change={fc_flag}；两参考大头={face_ok} 锁缺={face_lock or '无'}；"
                f"首状态大头不裸肩={plain_ok}；新画报锁脸句={poster_ok}；B 沿用衣服={b_keep}")


def t59_moderation_and_slim():
    """审核预检：妩媚降软、四个审核高危词、25 号失效写法、同句位置词累积；slim 认 40 号画报上限。"""
    import importlib.util as u
    sys.path.insert(0, HERE)
    spec = u.spec_from_file_location("check_prompts", os.path.join(HERE, "check_prompts.py"))
    CP = u.module_from_spec(spec)
    spec.loader.exec_module(CP)
    soft = not CP.moderation_errs("她眼神妩媚。") and "妩媚" in CP.PLATFORM_BAN_SOFT
    hard = all(CP.moderation_errs(f"她{w}。") for w in ("拉客", "勾人", "眼底压着一点暗", "黑丝"))
    failed = bool(CP.moderation_errs("胸点向前探出。")) and bool(CP.moderation_errs("腰细胯宽。"))
    alone_ok = not CP.moderation_errs("腰细胯宽、臀线高。")
    pos2 = bool(CP.moderation_errs("胸前两枚小小的金属饰片，胯前一片甲。"))
    pos_split = not CP.moderation_errs("胸前两枚小小的金属饰片。胯前一片甲。")
    milk = not CP.moderation_errs("乳白色的胸前缎带。")
    P, _, _ = _poster_fixture()
    long_p = os.path.join(TMP, "_poster_gate", "long.txt")
    write(long_p, "3D 超写实 CG 角色设定画报，" + "细节" * 420 + "\n禁止：" + "，".join(["x"] * 30) + "。")
    short_p = os.path.join(TMP, "_poster_gate", "short.txt")
    write(short_p, "3D 超写实 CG 角色设定画报，" + "细节" * 380 + "\n禁止：" + "，".join(["很长的负面词"] * 30) + "。")
    _, o1 = run([os.path.join(HERE, "slim.py"), long_p])
    _, o2 = run([os.path.join(HERE, "slim.py"), short_p])
    slim_ok = "画报正向 " in o1 and "> 800" in o1 and "> 800" not in o2
    ok = soft and hard and failed and alone_ok and pos2 and pos_split and milk and slim_ok
    return ok, (f"妩媚降软={soft}；高危词四个={hard}；失效写法={failed}；腰细胯宽带档位不拦={alone_ok}；"
                f"同句两位置={pos2}；拆句放行={pos_split}；乳白不算={milk}；slim 800 线（负面不计）={slim_ok}")


def t47_asset_consistency():
    """生成器不再把定稿修回合身无痕（2026-12-01）：中性姿态只限表演，服装状态必须保留。"""
    import importlib.util as u
    spec = u.spec_from_file_location("asset_prompts", os.path.join(HERE, "asset_prompts.py"))
    M = u.module_from_spec(spec)
    spec.loader.exec_module(M)

    body = M.body_prompt("<角色造型占位>")
    ghost = M.ghost_prompt("<角色造型占位>", "real", "3:2")
    uni = M.union_prompt("<角色造型占位>")
    bad = ["所有服装必须剪裁高级、版型准确、合身但不紧绷"]
    need_body = ["中性站姿不把服装复位", "角色段写明的解开、敞开、半褪、错位、压痕"]
    need_ghost = ["未写明的部件不允许任意滑落", "设计定稿执行"]
    hit_bad = [x for x in bad if x in body or x in ghost]
    miss = ([x for x in need_body if x not in body] + [x for x in need_ghost if x not in ghost])
    ok = not hit_bad and not miss and "按角色设计定稿执行" in uni
    return ok, f"旧句回潮 {hit_bad or '无'}；缺 {miss or '无'}；联合图光位 {'按定稿' if '按角色设计定稿执行' in uni else '★仍写死'}"


def t48_no_voices_json_still_builds():
    """M16b：项目没有 07_音色/voices.json 时只警告、照常建节点，不因开口角色被跳过。
    用纯角色（C001-1 经 _nodemap.json 挂到节点 n1）、无场景、无 voices.json 的最小项目跑 --dry。"""
    sys.path.insert(0, HERE)
    import build_video_nodes as B
    fresh()
    write(os.path.join(TMP, "00_剧本.txt"), "第1集\n1-1 夜 内 客厅\n白薇：我们得赶紧上车了。\n第2集\n")
    write(os.path.join(TMP, "01_总表/assets.json"), json.dumps({"assets": [
        {"id": "C001", "name": "白薇", "type": "char",
         "states": [{"sid": "C001-1", "label": "便装", "beats": ["1-1"]}]}]}, ensure_ascii=False))
    mp = os.path.join(TMP, "06_分镜/EP01.md")
    write(mp, "# 第1集\n\n### 镜头001｜6秒｜近景\n主体：白薇\n画面：白薇站着。\n"
              "声音：白薇同期：“我们得赶紧上车了。”\n")
    write(os.path.join(TMP, "_jobs/storyboard/EP01.groups.json"), json.dumps({"groups": [
        {"g": "G01", "shots": [1, 1], "seconds": 6, "beat": "1-1",
         "head": "G01｜6s｜1-1｜原镜 001—001"}], "source_sha256": sha(mp)}, ensure_ascii=False))
    write(os.path.join(TMP, "_jobs/storyboard/EP01.seal.json"),
          json.dumps({"ep": 1, "sha256": sha(mp)}))
    # 角色资产挂到节点 n1，避免「必要资产缺失」干扰音色这一条；场景一个不挂。
    write(os.path.join(TMP, "_nodemap.json"), json.dumps({"C001-1": "n1"}))
    write(os.path.join(TMP, "_config.json"), json.dumps({
        "style": "real", "video": {"model": "star-video2.5", "ratio": "9:16",
                                    "resolution": "1080p", "enableSound": "on",
                                    "modeType": "mixed2video", "count": 1}}, ensure_ascii=False))
    # 明确不写 07_音色/voices.json
    rc, out = run([os.path.join(HERE, "build_video_nodes.py"), "--project", TMP, "--ep", "1", "--dry"])
    built = "[dry]" in out
    not_blocked = ("缺 voices.json" not in out and "组级隔离" not in out
                   and "build_skipped" not in out)
    warn = "没有 07_音色/voices.json" in out
    ok = rc == 0 and built and not_blocked and warn
    return ok, (f"rc={rc}；建节点 {'[dry] 有' if built else '缺'}；"
                f"未因缺音色被跳过={'是' if not_blocked else '否'}；缺音色警告={'有' if warn else '无'}")


def t49_unnumbered_multi_refs_warn_not_block():
    """M07（2026-12-02 修订）：参考表由脚本按实际连边顺序生成，缺表/顺序不符拒建。
    旧契约「多参考没写编号只警告」已废止（用户选 A）。"""
    sys.path.insert(0, HERE)
    import build_video_nodes as B
    by_sid = {"C001-1": {"type": "char", "name": "白薇"},
              "C002-1": {"type": "char", "name": "林川"}}
    items = [("n1", "C001-1"), ("n2", "C002-1")]
    table = B.render_ref_table(items, by_sid)
    auto_ok = ("参考图1是C001-1（角色·白薇）" in table
               and "参考图2是C002-1（角色·林川）" in table)
    ok_checks = not B.check_ref_table(table, items)
    missing = any(lv == "err" for lv, _ in B.check_ref_table("白薇与林川对峙。", items))
    mismatch = any(lv == "err" for lv, _ in
                   B.check_ref_table(table.replace("C002-1", "C999-9"), items))
    ok = bool(auto_ok and ok_checks and missing and mismatch)
    return ok, (f"自动表={'对' if auto_ok else '错'}；正例={'过' if ok_checks else '报错'}；"
                f"缺表拒={'是' if missing else '否'}；顺序不符拒={'是' if mismatch else '否'}")


def t50_video_gate_blocks_without_pass():
    """T50 视频放行门禁：无凭据拒跑；凭据对得上才放；参考边/音色/提示词任一改动后凭据失效。
    用户 2026-12-01 令：这一关无法绕行，--only/--heads-only/--redo 都必须过。"""
    sys.path.insert(0, HERE)
    import video_gate as VG
    import run_videos as RV
    import tempfile
    P = tempfile.mkdtemp(prefix="gate_")
    os.makedirs(os.path.join(P, "_jobs"))
    node = {"params": {"imageList": [{"nodeId": "i1"}, {"nodeId": "i2"}],
                       "audioList": [{"nodeId": "a1"}]}}
    real = RV.read_node
    RV.read_node = lambda _p, _n: node
    try:
        ok0, _ = RV.gate_check(P, 2, "G01", "n1", "prompt")           # 无凭据 → 拒
        fp = VG.group_fp("G01", "prompt", ["i1", "i2"], ["a1"])
        io.open(os.path.join(P, "_jobs", "ep02_gate.json"), "w", encoding="utf-8").write(
            json.dumps({"schema": VG.GATE_SCHEMA, "ep": 2, "passed": True,
                        "groups": {"G01": {"fp": fp, "node": "n1"}}}))
        okp, _ = RV.gate_check(P, 2, "G01", "n1", "prompt")           # 只有放行凭据、没有预检凭据 → 拒
        io.open(os.path.join(P, "_jobs", "ep02_preflight.json"), "w", encoding="utf-8").write(
            json.dumps({"schema": VG.PREFLIGHT_SCHEMA, "ep": 2, "passed": True, "groups": ["G01"],
                        "inputs": VG.preflight_inputs(P, 2)}))
        ok1, _ = RV.gate_check(P, 2, "G01", "n1", "prompt")           # 凭据对上 → 放
        ok2, _ = RV.gate_check(P, 2, "G01", "n1", "prompt 改过")       # 提示词变了 → 拒
        node["params"]["audioList"] = []                               # 音色边掉了 → 拒
        ok3, _ = RV.gate_check(P, 2, "G01", "n1", "prompt")
        node["params"]["audioList"] = [{"nodeId": "a1"}]
        node["params"]["imageList"] = [{"nodeId": "i1"}]               # 少一张参考 → 拒
        ok4, _ = RV.gate_check(P, 2, "G01", "n1", "prompt")
    finally:
        RV.read_node = real
    ok = (not ok0) and (not okp) and ok1 and (not ok2) and (not ok3) and (not ok4)
    return ok, (f"无凭据拒={not ok0}；无预检凭据拒={not okp}；凭据对上放={ok1}；改提示词拒={not ok2}；"
                f"掉音色边拒={not ok3}；少参考图拒={not ok4}")


def t51_preflight_catches_wrong_state():
    """T51 建前预检：状态装造不属于本场次必须报硬问题；正文提到却没挂参考必须告警。
    用户 2026-12-01：「用错角色资产的事非常常见」，所以这道要放在建节点之前。"""
    sys.path.insert(0, HERE)
    import video_gate as VG
    import tempfile
    P = tempfile.mkdtemp(prefix="pre_")
    for d in ("01_总表", "06_分镜", os.path.join("_jobs", "storyboard")):
        os.makedirs(os.path.join(P, d), exist_ok=True)
    assets = {"assets": [
        {"type": "char", "id": "C001", "name": "白薇", "grade": "A", "aliases": [],
         "states": [{"sid": "C001-1", "label": "日间常服", "beats": ["1-1"]},
                    {"sid": "C001-2", "label": "夜行常服", "beats": ["2-1"]}]},
        {"type": "char", "id": "C002", "name": "林川", "grade": "A", "aliases": [],
         "states": [{"sid": "C002-1", "label": "西装", "beats": ["1-1"]}]},
        {"type": "scene", "id": "S001", "name": "卧室",
         "states": [{"sid": "S001-1", "label": "日", "beats": ["1-1"]}]}]}
    io.open(os.path.join(P, "01_总表", "assets.json"), "w", encoding="utf-8").write(
        json.dumps(assets, ensure_ascii=False))
    io.open(os.path.join(P, "_config.json"), "w", encoding="utf-8").write(
        json.dumps({"style": "real", "title": "预检测试"}, ensure_ascii=False))
    md = ("# 预检测试\n# 第1集\n\n"
          "### 镜头001｜3.0秒｜中景\n\n主体：白薇、林川\n\n画面：两人对视。\n\n声音：同期空调声。\n\n"
          "### 镜头002｜3.0秒｜近景\n\n主体：白薇\n\n画面：白薇转头。\n\n声音：同期。\n")
    io.open(os.path.join(P, "06_分镜", "EP01.md"), "w", encoding="utf-8").write(md)
    gj = {"ep": 1, "source": "06_分镜/EP01.md", "source_sha256": "x",
          "groups": [{"g": "G01", "scene": "1-1 卧室", "beat": "1-1", "shots": [1, 2],
                      "seconds": 6.0, "raw_seconds": 6.0, "head": "G01｜6s｜1-1｜原镜 001—002",
                      "refs": ["C001-2", "S001-1"]}], "flags": []}
    io.open(os.path.join(P, "_jobs", "storyboard", "EP01.groups.json"), "w", encoding="utf-8").write(
        json.dumps(gj, ensure_ascii=False))
    rows, err = VG.preflight_ep(P, 1)
    if err or not rows:
        return False, f"预检没跑起来：{err}"
    r = rows[0]
    wrong_state = any("不含本组场次" in f for f in r["fails"])
    # 2026-12-02 起「正文提到未挂」是硬问题，不再是告警
    missing_ref = any("没挂它的参考" in f for f in r["fails"])
    return wrong_state and missing_ref, (f"装造不属于本场次={'报出' if wrong_state else '漏'}；"
                                         f"正文提到未挂参考={'硬拦' if missing_ref else '漏/只告警'}")


ZEUS_SCRIPT = """《测试》


第一集
日 外 神殿
人物：宙斯、赫拉
▲宙斯和赫拉在神殿。
宙斯：奥林匹斯的神祇还少啊。

赫拉：那会让我神力衰退的。

1-2 日 外 空中
人物：宙斯、哈迪斯
▲哈迪斯飘在半空。
哈迪斯：神王的位置该换人了。

1-3 夜 外 雪谷
人物：克劳德
克劳德：那是诸神在战斗。

（接1-2）
宙斯：滚回你的冥界去吧。

1-4 夜 内 卧室
人物：伊莱娜
伊莱娜：这里是北境银风城。

【闪回】
1-5 夜 外 露台
伊莱娜：这枚戒指我收下了。
【闪回结束】
伊莱娜：你伤得很重别乱动。

第二集
2-1 日 内 铁匠铺
"""


def _zeus_project():
    import tempfile
    P = tempfile.mkdtemp(prefix="beats_")
    for d in ("01_总表", "06_分镜", os.path.join("_jobs", "storyboard")):
        os.makedirs(os.path.join(P, d), exist_ok=True)
    write(os.path.join(P, "00_剧本.txt"), ZEUS_SCRIPT)
    st = lambda sid, b: {"sid": sid, "label": sid, "beats": b}
    assets = {"assets": [
        {"type": "char", "id": "C001", "name": "宙斯", "grade": "A", "aliases": [],
         "states": [st("C001-1", ["1-1"]), st("C001-2", ["1-2"])]},
        {"type": "char", "id": "C003", "name": "赫拉", "grade": "A", "aliases": [], "states": [st("C003-1", ["1-1"])]},
        {"type": "char", "id": "C004", "name": "哈迪斯", "grade": "A", "aliases": [], "states": [st("C004-1", ["1-2"])]},
        {"type": "char", "id": "C005", "name": "克劳德", "grade": "A", "aliases": [], "states": [st("C005-1", ["1-3"])]},
        {"type": "char", "id": "C002", "name": "伊莱娜", "grade": "A", "aliases": [],
         "states": [st("C002-1", ["1-4", "1-5"])]},
        {"type": "scene", "id": "S001", "name": "神殿", "states": [st("S001-1", ["1-1"])]},
        {"type": "scene", "id": "S002", "name": "空中", "states": [st("S002-1", ["1-2"])]},
        {"type": "scene", "id": "S003", "name": "雪谷", "states": [st("S003-1", ["1-3"])]},
        {"type": "scene", "id": "S004", "name": "卧室", "states": [st("S004-1", ["1-4"])]},
        {"type": "scene", "id": "S005", "name": "露台", "states": [st("S005-1", ["1-5"])]}]}
    write(os.path.join(P, "01_总表", "assets.json"), json.dumps(assets, ensure_ascii=False))
    write(os.path.join(P, "_config.json"), json.dumps({"style": "real", "title": "t"}, ensure_ascii=False))
    def shot(n, subj, pic, say=None):
        snd = f"声音：{subj}（同期）：「{say}」" if say else "声音：同期风声。"
        return f"### 镜头{n:03d}｜3.0秒｜近景\n\n主体：{subj}\n\n画面：{pic}\n\n{snd}\n\n"
    md = "# 测试\n\n# 第1集\n\n## 1-1 神殿 日 外\n\n" + "".join([
        shot(1, "宙斯", "宙斯半躺。", "奥林匹斯的神祇还少啊"),
        shot(2, "赫拉", "赫拉推开他。", "那会让我神力衰退的"),
        shot(3, "哈迪斯", "黑雾里哈迪斯悬在半空。"),
        shot(4, "哈迪斯", "哈迪斯抬头。", "神王的位置该换人了"),
        shot(5, "克劳德", "雪谷里克劳德仰头。", "那是诸神在战斗"),
        shot(6, "宙斯", "宙斯低头。", "滚回你的冥界去吧"),
        shot(7, "伊莱娜", "伊莱娜擦汗。", "这里是北境银风城"),
        shot(8, "伊莱娜", "月光下伊莱娜看着戒指。", "这枚戒指我收下了"),
        shot(9, "伊莱娜", "伊莱娜按住他。", "你伤得很重别乱动")])
    write(os.path.join(P, "06_分镜", "EP01.md"), md)
    return P


def t52_beats_parse():
    """T52 剧本场次解析（2026-12-02 宙斯 EP01）：空行不丢下标；无编号首场补成 1-1；
    （接1-2）与【闪回】…【闪回结束】按段识别；31-1 不被切成 3 和 1-1；逐镜场次全对、无倒走硬错。"""
    sys.path.insert(0, HERE)
    import importlib
    import group_storyboard as G
    importlib.reload(G)
    P = _zeus_project()
    lines = G._ep_lines(P, 1)
    bs = [(b["beat"], b["kind"]) for b in G._beats_of(lines)]
    want_bs = [("1-1", "bare"), ("1-2", "head"), ("1-3", "head"), ("1-2", "resume"),
               ("1-4", "head"), ("1-5", "head"), ("1-4", "resume")]
    # 下标：台词「这里是北境银风城」所在行必须落在 1-4 段里
    i = next(k for k, x in enumerate(lines) if "北境银风城" in x)
    seg = next(b for b in G._beats_of(lines) if b["i"] <= i < b["end"])
    split = [b["beat"] for b in G._beats_of(["第三十一集 31-1 夜 内 卧室", "▲x", "31-2 日 外 门口"])]
    shots = G.parse(os.path.join(P, "06_分镜", "EP01.md"))
    for sh in shots:
        sh["beat"], sh["scene"] = None, None
    G.derive_beats(P, 1, shots)
    _, hard, _, fatal = G.reconcile_beats(P, 1, shots)
    got = [sh["beat"] for sh in shots]
    want = ["1-1", "1-1", "1-2", "1-2", "1-3", "1-2", "1-4", "1-5", "1-4"]
    ok = (bs == want_bs and seg["beat"] == "1-4" and split == ["31-1", "31-2"]
          and got == want and not fatal and not hard)
    return ok, (f"段={'对' if bs == want_bs else bs}；北境台词落 {seg['beat']}；31-1 切分={split}；"
                f"逐镜={'对' if got == want else got}；硬错={fatal + hard or '无'}")


def t53_preflight_per_shot():
    """T53 建前预检逐镜判场次：groups.json 把 1-2 的镜头算进 1-1，预检必须红（不许拿分组自己的 beat 证明自己）；
    本组镜头主体里的哈迪斯没挂 → 硬问题，不是告警。"""
    sys.path.insert(0, HERE)
    import importlib
    import video_gate as VG
    importlib.reload(VG)
    P = _zeus_project()
    gj = {"ep": 1, "source": "06_分镜/EP01.md", "source_sha256": "x", "flags": [],
          "groups": [{"g": "G01", "scene": "1-1 神殿", "beat": "1-1", "shots": [1, 4], "seconds": 8.4,
                      "raw_seconds": 12.0, "head": "G01｜8s｜1-1｜原镜 001—004",
                      "refs": ["C001-1", "C003-1", "S001-1"]},
                     # 其余镜头也要有组覆盖（parse_director 不许漏镜）；本条只看 G01
                     {"g": "G02", "scene": "1-3 雪谷", "beat": "1-3", "shots": [5, 9], "seconds": 10.5,
                      "raw_seconds": 15.0, "head": "G02｜10s｜1-3｜原镜 005—009", "refs": ["S003-1"]}]}
    write(os.path.join(P, "_jobs", "storyboard", "EP01.groups.json"), json.dumps(gj, ensure_ascii=False))
    rows, err = VG.preflight_ep(P, 1)
    if err:
        return False, f"预检没跑起来：{err}"
    f = rows[0]["fails"]
    wrong_beat = any("独立证据指向别的场次" in x and "镜004" in x for x in f)
    wrong_state = any("S001-1" in x and "不含本组场次 1-2" in x for x in f)
    hades = any("哈迪斯" in x and "没挂它的参考" in x for x in f)
    return wrong_beat and wrong_state and hades, (
        f"分组场次错={'报出' if wrong_beat else '漏'}；装造按逐镜场次核={'报出' if wrong_state else '漏'}；"
        f"主体提到未挂={'硬拦' if hades else '漏'}")


def t54_pass_needs_preflight():
    """T54 --pass 必须先有预检凭据；告警放行要逐镜原文证据，「误报」两字不算；
    预检后改了 groups.json，凭据作废。"""
    sys.path.insert(0, HERE)
    import importlib
    import video_gate as VG
    importlib.reload(VG)
    P = _zeus_project()
    # 本条只测「主体没提到」告警的放行；合图缺失是另一条告警，这里先补占位合图，免得它混进来
    for sid in ("C004-1", "C001-2"):
        write(os.path.join(P, "04_精修", f"{sid}_资产合图.png"), "placeholder")
    gj = {"ep": 1, "source": "06_分镜/EP01.md", "source_sha256": "x", "flags": [],
          "groups": [{"g": "G00", "scene": "1-1 神殿", "beat": "1-1", "shots": [1, 2], "seconds": 4.2,
                      "raw_seconds": 6.0, "head": "G00｜4s｜1-1｜原镜 001—002", "refs": ["S001-1"]},
                     {"g": "G01", "scene": "1-2 空中", "beat": "1-2", "shots": [3, 4], "seconds": 4.2,
                      "raw_seconds": 6.0, "head": "G01｜4s｜1-2｜原镜 003—004",
                      "refs": ["C004-1", "C001-2", "S002-1"]},
                     {"g": "G02", "scene": "1-3 雪谷", "beat": "1-3", "shots": [5, 9], "seconds": 10.5,
                      "raw_seconds": 15.0, "head": "G02｜10s｜1-3｜原镜 005—009", "refs": ["S003-1"]}]}
    gpath = os.path.join(P, "_jobs", "storyboard", "EP01.groups.json")
    write(gpath, json.dumps(gj, ensure_ascii=False))
    write(os.path.join(P, "07_音色", "voices.json"), json.dumps(
        {"schema": "manju-voices/v1", "voices": {"C004": {"audio_node": "a4"}}}))
    ok0, _ = VG.preflight_cert_ok(P, 1, {"G01"})                                   # 没跑预检 → 拒
    rows, _ = VG.preflight_ep(P, 1, {"G01"})
    w = [x for x in rows[0]["warns"] if "没提到" in x]                     # 挂了宙斯但主体没提
    hard_free = not rows[0]["fails"]
    c1, _ = VG.write_preflight_cert(P, 1, rows)                            # 告警未说明 → 不写
    ack = os.path.join(P, "_jobs", "ep01_preflight_ack.json")
    k = VG.warn_key("G01", w[0]) if w else "x"
    write(ack, json.dumps({"acks": {k: {"shots": [3], "evidence": [], "why": "误报"}}}, ensure_ascii=False))
    rows, _ = VG.preflight_ep(P, 1, {"G01"})
    c2, _ = VG.write_preflight_cert(P, 1, rows)                            # 只写「误报」→ 不写
    write(ack, json.dumps({"acks": {k: {"shots": [9], "evidence": ["伊莱娜按住他"],
                                        "why": "镜号在组外，证据也不在本组镜头里"}}}, ensure_ascii=False))
    rows, _ = VG.preflight_ep(P, 1, {"G01"})
    c3, _ = VG.write_preflight_cert(P, 1, rows)                            # 镜号不在组内 → 不写
    write(ack, json.dumps({"acks": {k: {"shots": [3, 4], "evidence": ["黑雾里哈迪斯悬在半空", "哈迪斯抬头"],
                                        "why": "宙斯在下一组才以金甲态出场，本组挂上是为了金甲态首帧连续"}}},
                          ensure_ascii=False))
    rows, _ = VG.preflight_ep(P, 1, {"G01"})
    c4, _ = VG.write_preflight_cert(P, 1, rows)                            # 逐镜证据齐 → 写
    ok4, _ = VG.preflight_cert_ok(P, 1, {"G01"})
    gj["groups"][1]["refs"] = ["C004-1", "S002-1"]
    write(gpath, json.dumps(gj, ensure_ascii=False))
    ok5, why5 = VG.preflight_cert_ok(P, 1, {"G01"})                                 # 预检后改分组 → 作废
    ok = (not ok0) and bool(w) and hard_free and (not c1) and (not c2) and (not c3) and c4 and ok4 and (not ok5)
    return ok, (f"无预检拒={not ok0}；有告警={bool(w)}；未说明不写={not c1}；只写误报不写={not c2}；"
                f"镜号在组外不写={not c3}；逐镜证据齐写={c4}；凭据有效={ok4}；改分组后作废={not ok5}")


LYX_MD = """# 走廊测试

**画幅**：16:9
**估时**：2 组，17.0 秒

## 三、站位

### 2-A｜办公区外走廊（G1–G2）
陈雪站在茶水间门口，侧身对走廊；王楚在走廊中段偏左，两人相距约两米。机位在她身后偏右，略高。

## 五、分镜

### 1-1 办公区外走廊 日 内

**功能**：交接

### G1｜交接（约8秒，2镜）

```txt
【生成需求】写实真人电影质感，16:9 横屏。
【参考】［陈雪］深灰西装；［王楚］深灰西装；［场景·办公区外走廊］白天光；［站位图2-A］锁定人物位置和机位。
【场景与站位】走廊，茶水间在画左。
【人物表演】陈雪说话，王楚看着。
【口音】普通话
镜头1（0–4秒）：陈雪递过文件。台词："这份你签一下。"
镜头2（4–8秒）：王楚接过。台词："我看看。"
【声音】走廊空调低鸣。
【末态】两人面对面。
```

### G2｜离场（约9秒，2镜）

```txt
【生成需求】写实真人电影质感，16:9 横屏。
【参考】［陈雪］深灰西装；［王楚］深灰西装；［场景·办公区外走廊］白天光；［站位图2-A］锁定人物位置和机位。
【场景与站位】同一走廊，陈雪转身往画右。
【人物表演】陈雪转身走开，王楚留在原地。
【口音】普通话
镜头1（0–4.5秒）：陈雪转身。台词："明天再说。"
镜头2（4.5–9秒）：王楚站着没动。
【声音】脚步声。
【末态】陈雪出画。
```
"""

LYX_SCRIPT = """第一集

1-1 办公区外走廊 日 内

陈雪把文件递过去。

陈雪：这份你签一下。

王楚接过。

王楚：我看看。

陈雪转身。

陈雪：明天再说。
"""


def _lyx_project():
    """李元袖 G 组稿的最小项目：2 组 4 镜，一个站位 2-A，三份资产。"""
    if os.path.isdir(TMP):
        fresh()
    for d in ("01_总表", "06_分镜", "_jobs/storyboard"):
        os.makedirs(os.path.join(TMP, d), exist_ok=True)
    write(os.path.join(TMP, "00_剧本.txt"), LYX_SCRIPT)
    st = lambda sid, b, lab: {"sid": sid, "label": lab, "beats": b}
    assets = {"assets": [
        {"type": "char", "id": "C001", "name": "陈雪", "grade": "A", "aliases": [],
         "states": [st("C001-1", ["1-1"], "深灰西装")]},
        {"type": "char", "id": "C002", "name": "王楚", "grade": "A", "aliases": [],
         "states": [st("C002-1", ["1-1"], "深灰西装")]},
        {"type": "scene", "id": "S001", "name": "办公区外走廊",
         "states": [st("S001-1", ["1-1"], "白天")]}]}
    write(os.path.join(TMP, "01_总表", "assets.json"), json.dumps(assets, ensure_ascii=False))
    write(os.path.join(TMP, "_config.json"), json.dumps(
        {"style": "real", "title": "走廊测试", "aspect": "16:9", "video": {"ratio": "16:9"},
         "models": {"t2i": "doubao-seedream-5-5"}}, ensure_ascii=False))
    md = os.path.join(TMP, "06_分镜", "EP01.md")
    write(md, LYX_MD)
    write(os.path.join(TMP, "_jobs", "storyboard", "EP01.seal.json"),
          json.dumps({"sha256": sha(md), "ep": 1}, ensure_ascii=False))
    groups = {"ep": 1, "route": "liyuanxiu", "source_sha256": sha(md), "flags": [], "groups": [
        {"g": "G01", "scene": "1-1 办公区外走廊", "beat": "1-1", "shots": [1, 2], "seconds": 8,
         "raw_seconds": 8.0, "head": "G01｜8s｜1-1｜原镜 001—002", "title": "交接",
         "refs": ["C001-1", "C002-1", "S001-1"], "blocking": ["2-A"],
         "ref_names": ["陈雪", "王楚", "场景·办公区外走廊", "站位图2-A"]},
        {"g": "G02", "scene": "1-1 办公区外走廊", "beat": "1-1", "shots": [3, 4], "seconds": 9,
         "raw_seconds": 9.0, "head": "G02｜9s｜1-1｜原镜 003—004", "title": "离场",
         "refs": ["C001-1", "C002-1", "S001-1"], "blocking": ["2-A"],
         "ref_names": ["陈雪", "王楚", "场景·办公区外走廊", "站位图2-A"]}]}
    write(os.path.join(TMP, "_jobs", "storyboard", "EP01.groups.json"), json.dumps(groups, ensure_ascii=False))
    return TMP


def t55_liyuanxiu_route():
    """T55 仿真人横屏李元袖路线：路由、G 组解析、秒数半秒向上取整、参考行原位替换、
    站位图只挂审过 pass 的、红眼族扫非台词文字。"""
    sys.path.insert(0, HERE)
    import importlib
    import liyuanxiu as LY
    import storyboard as SB
    import build_video_nodes as BV
    import video_gate as VG
    importlib.reload(LY)
    importlib.reload(SB)
    importlib.reload(BV)
    importlib.reload(VG)
    P = _lyx_project()
    md = os.path.join(P, "06_分镜", "EP01.md")
    gj = os.path.join(P, "_jobs", "storyboard", "EP01.groups.json")

    r16 = SB.route_of({"style": "real", "video": {"ratio": "16:9"}})
    r9 = SB.route_of({"style": "real", "video": {"ratio": "9:16"}})
    r3d = SB.route_of({"style": "3d", "video": {"ratio": "16:9"}})

    doc = LY.parse(io.open(md, encoding="utf-8").read())
    bl = doc.get("blocking") or {}
    bl_ok = (set(bl) == {"2-A"} and bl["2-A"]["groups"] == ["G01", "G02"]
             and "茶水间" in bl["2-A"]["text"])
    seqs = [sh["seq"] for g in doc["groups"] for sh in g["shots"]]

    # 秒数：8.0→8、9.0→9；半秒向上取整 13.5→14（g_ceil 是装箱唯一的取整口径）
    import group_storyboard as GS
    blocks = BV.parse_lyx(md, 1, gj)
    durs = [b["dur"] for b in blocks]
    ceil_ok = (GS.g_ceil(13.5) == 14 and GS.g_ceil(8.0) == 8 and GS.g_ceil(9.4) == 10
               and doc["groups"][0]["seconds"] == 8.0 and durs == [8, 9])

    # 参考行原位替换：只换【参考】这一行，别的行一个字不动，不加媒介句
    before = blocks[0]["prompt"]
    table = BV.render_ref_table([("n1", "C001-1"), ("n2", "S001-1")], {})
    after, note = BV.swap_ref_line(before, table)
    la, lb = before.split("\n"), after.split("\n")
    same_other = len(la) == len(lb) and all(
        x == y for x, y in zip(la, lb) if not x.startswith("【参考】"))
    ref_ok = (after.count("【参考】") == 1 and ("【参考】" + table) in after
              and "［陈雪］" not in after and same_other and not note
              and BV.check_ref_table(after, [("n1", "C001-1"), ("n2", "S001-1")]) == [])

    # 说话人：G 稿没有「声音／台词」行，按台词原文归属认人
    import voices as VO
    importlib.reload(VO)
    who = VO.g_speakers(P, blocks[0]["prompt"], VO.chars(P))

    # 站位图：只有 p4s done + 像素审查 pass 的才该挂
    def p4s(verdict):
        write(os.path.join(P, "_jobs", "p4s.json"), json.dumps({"jobs": [
            {"job_id": "p4s:EP01:2-A", "kind": "p4s", "ep": 1, "code": "2-A", "state": "done",
             "node_id": "ndBlockA", "visual_verdict": verdict}]}, ensure_ascii=False))
        return BV.blocking_nodes(P, 1)
    got_pass, got_fail = p4s("pass"), p4s("fail")
    p4s(("pass"))   # 留给下面的预检用
    rows, err = VG.preflight_ep(P, 1)
    row = (rows or [{}])[0]
    mark = [it[4] for it in row.get("items") or [] if it[0] == "站位图2-A"]
    p4s_ok = (got_pass == {"2-A": "ndBlockA"} and got_fail == {} and not err
              and mark == ["预检"])

    # 红眼族：G 稿没有「画面：」行，人物表演里的也要扫
    def gate_of(text):
        p = os.path.join(P, "06_分镜", "_T.md")
        write(p, text)
        return run([os.path.join(HERE, "check_storyboard.py"), "--project", P,
                    "--file", p, "--ep", "1"])
    rc_ok, out_ok = gate_of(LYX_MD)
    rc_bad, out_bad = gate_of(LYX_MD.replace("陈雪说话，王楚看着。", "陈雪红着眼圈，王楚看着。"))

    # p4s 作业编译：每集每个被引用的站位编号一条，参考里场景在前、角色在后，模板填对
    import build_jobs as BJ
    importlib.reload(BJ)
    import argparse as _ap
    import contextlib as _ctx
    assets = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))["assets"]
    _buf = io.StringIO()
    with _ctx.redirect_stdout(_buf):    # 编译器的告警归它自己，别混进自测报告
        p4s_jobs = BJ.p4s_jobs(P, {"aspect": "16:9"}, assets, _ap.Namespace(ep="1"))
    j0 = (p4s_jobs or [{}])[0]
    p4s_ok2 = (len(p4s_jobs) == 1 and j0.get("job_id") == "p4s:EP01:2-A"
               and j0.get("max_refs") == 10 and j0.get("groups") == ["G01", "G02"]
               and "陈雪站在茶水间门口" in (j0.get("prompt") or "")
               and "21:9构图" in (j0.get("prompt") or "")
               and [r.get("name") for r in (j0.get("refs") or [])][:1] == ["场景终稿:S001-1"])
    with _ctx.redirect_stdout(_buf):
        legacy_jobs = BJ.p4s_jobs(P, {"aspect": "16:9", "plate_ratio": "16:9"}, assets, _ap.Namespace(ep="1"))
    p4s_ok2 = p4s_ok2 and ((legacy_jobs or [{}])[0].get("params") or {}).get("ratio") == "16:9"

    # ④ 链路：选型卡 → brief → 台词审核 → seal（G 稿的镜数与时长按稿内时间轴记）
    d = os.path.join(P, "_jobs", "storyboard")
    card = os.path.join(d, "选型卡.md")
    write(card, "# 选型卡\n**主导**：克制长镜\n")
    write(os.path.join(d, "pick.json"), json.dumps(
        {"card_path": card.replace("\\", "/"), "sha256": sha(card), "lead": "克制长镜", "borrow": [],
         "line": "导演手法：主导 克制长镜；无借用（选型卡推荐，自动采用）"}, ensure_ascii=False))
    # 门禁不依赖机器上有没有装 liyuanxiu-storyboard：放一个最小 stub，用 MANJU_LYX_DIR 指过去。
    # 否则没装这个 skill 的电脑一装包就报「56/57」，把环境问题当成版本问题。
    stub = os.path.join(TMP, "_lyx_stub")
    write(os.path.join(stub, "SKILL.md"),
          "---\nname: liyuanxiu-storyboard\nversion: selftest-stub\n---\n# stub\n")
    lyx_env = {"MANJU_LYX_DIR": stub.replace("\\", "/")}
    S = os.path.join(HERE, "storyboard.py")
    rc_b, _ = run([S, "brief", "--project", P, "--ep", "1"], env=lyx_env)
    rc_d, _ = run([os.path.join(HERE, "dialogue_audit.py"), "check", "--project", P, "--ep", "1"])
    rc_s, out_s = run([S, "seal", "--project", P, "--ep", "1"], env=lyx_env)
    sl = {}
    if os.path.isfile(os.path.join(d, "EP01.seal.json")):
        sl = json.load(io.open(os.path.join(d, "EP01.seal.json"), encoding="utf-8"))
    seal_ok = (rc_b == 0 and rc_d == 0 and rc_s == 0 and sl.get("route") == "liyuanxiu"
               and sl.get("shots") == 4 and abs(float(sl.get("seconds") or 0) - 17.0) < 0.01)

    ok = (r16 == "liyuanxiu" and r9 == "real" and r3d == "3d"
          and bl_ok and seqs == [1, 2, 3, 4] and ceil_ok and ref_ok and p4s_ok and p4s_ok2
          and who == ["C001", "C002"] and seal_ok
          and rc_ok == 0 and "T0-D14" in out_bad)
    return ok, (f"路由 16:9={r16}/9:16={r9}/3d={r3d}；站位小节={'对' if bl_ok else bl.keys()}；"
                f"镜号={seqs}；秒数={durs}（13.5→14 {'对' if ceil_ok else '错'}）；"
                f"参考行原位换={'对' if ref_ok else '错'}；开口={who}；"
                f"站位图 pass→{len(got_pass)}/fail→{len(got_fail)}/预检标={mark}；"
                f"p4s 作业 {len(p4s_jobs or [])} 条（{'对' if p4s_ok2 else '错'}）；"
                f"封存 {sl.get('shots')} 镜 {sl.get('seconds')}s route={sl.get('route')}"
                f"（brief rc={rc_b}/审核 rc={rc_d}/seal rc={rc_s}）；"
                f"G 稿门禁 合格稿 rc={rc_ok}、红眼 rc={rc_bad}（应 1）、T0-D14 {'有' if 'T0-D14' in out_bad else '无'}")


BLK_SCRIPT = """第一集

1-1 日 内 按摩店前厅

林晚在前台内侧抬头。

林晚：你找谁？

赵大海往前半步。

赵大海：找你们老板。

林晚退到柜台后。

林晚：明天再来。

林晚把账本合上。

林晚：今天打烊了。

林晚把灯关掉。

林晚：走吧。
"""

BLK_MD = """# 《站位测试》EP01 导演分镜

- 项目锁：女频、真人写实、9:16 竖屏

---

## 1-1 日 内 按摩店前厅

### 站位1-1A｜按摩店前厅
结构：前台在画面右中，玻璃隔断在后墙，两扇玻璃门在南墙正中，门口两级台阶。
- 林晚｜画面中偏右·前景（前台内侧）｜面朝南（门口）｜与赵大海隔一整张前台约三米｜脚踩前厅地砖｜无持物
- 赵大海｜画面左后·中景（门口）｜面朝北（林晚）｜与林晚隔前台约三米｜脚踩前厅地砖｜手里拎着塑料袋

### 镜头001｜7.2秒｜中景

主体：林晚、赵大海

画面：日内前厅，林晚在前台内侧抬头。

声音：林晚同期：“你找谁？”

### 镜头002｜7.2秒｜近景

主体：赵大海

画面：赵大海往前半步。

声音：赵大海同期：“找你们老板。”

### 站位1-1B｜前台内
结构：柜台横在画面中段，玻璃隔断在后墙，玻璃门在南墙正中。
- 林晚｜画面中·中景（柜台后）｜背对画面右、面朝画左｜与赵大海约四米｜脚踩前台内地砖｜无持物
- 赵大海｜画面左·中景（门口内侧）｜面朝画右（林晚）｜与林晚约四米｜脚踩前厅地砖｜手里拎着塑料袋

### 镜头003｜7.2秒｜中景

主体：林晚

画面：林晚退到柜台后。

声音：同期脚步。

### 镜头004｜7.2秒｜近景

主体：林晚

画面：林晚把账本抽出来。

声音：林晚同期：“明天再来。”

### 站位1-1C｜门口
结构：两扇玻璃门在画面中段，门框做框中框，门内两级台阶。
- 林晚｜画面中·中景（门内半步）｜背对店内、面朝门｜与赵大海隔门约一步｜脚踩门内台阶第一级｜右手推着门扇
- 赵大海｜画面右·中景（门外）｜侧身朝她｜与林晚隔门约一步｜脚踩门外地面｜无持物

### 镜头005｜7.2秒｜近景

主体：林晚

画面：林晚从柜台后绕出来。

声音：林晚同期：“今天打烊了。”

## （接1-1）日 内 按摩店前厅

### 站位1-1A｜按摩店前厅

### 镜头006｜7.2秒｜近景

主体：林晚

画面：林晚把灯关掉。

声音：林晚同期：“走吧。”
"""


def _blk_project(md_text=BLK_MD):
    """一镜一段导演稿（1024 真人 9:16）＋站位小节的最小项目。"""
    if os.path.isdir(TMP):
        fresh()
    for d in ("01_总表", "06_分镜", "_jobs/storyboard"):
        os.makedirs(os.path.join(TMP, d), exist_ok=True)
    write(os.path.join(TMP, "00_剧本.txt"), BLK_SCRIPT)
    st = lambda sid, b, lab: {"sid": sid, "label": lab, "beats": b}
    assets = {"assets": [
        {"type": "scene", "id": "S001", "name": "按摩店前厅",
         "states": [st("S001-1", ["1-1"], "日")]},
        {"type": "char", "id": "C001", "name": "林晚", "states": [st("C001-1", ["1-1"], "工装")]},
        {"type": "char", "id": "C002", "name": "赵大海", "states": [st("C002-1", ["1-1"], "夹克")]}]}
    write(os.path.join(TMP, "01_总表", "assets.json"), json.dumps(assets, ensure_ascii=False))
    write(os.path.join(TMP, "_config.json"), json.dumps(
        {"style": "real", "title": "站位测试", "aspect": "9:16", "genre": "女频",
         "video": {"ratio": "9:16", "pack_mode": "10-15"}}, ensure_ascii=False))
    md = os.path.join(TMP, "06_分镜", "EP01.md")
    write(md, md_text)
    write(os.path.join(TMP, "_jobs", "storyboard", "EP01.seal.json"),
          json.dumps({"sha256": sha(md), "ep": 1}, ensure_ascii=False))
    return TMP, md


def t56_blocking_1024():
    """T56 一镜一段稿的站位小节（1024，2026-12-03）：组不跨站位码、每组带 blocking、
    站位文字不进视频提示词、p4s 每个被引用的站位一条、站位码写错/眼红族要拦。"""
    sys.path.insert(0, HERE)
    import blocking as BK
    import group_storyboard as GS
    import build_video_nodes as BV
    import build_jobs as BJ
    import argparse as _ap
    import contextlib as _ctx
    P, md = _blk_project()

    doc = BK.parse(read(md))
    bl_ok = (list(doc["defs"]) == ["1-1A", "1-1B", "1-1C"]
             and doc["shot"] == {1: "1-1A", 2: "1-1A", 3: "1-1B", 4: "1-1B", 5: "1-1C", 6: "1-1A"})

    rc_dry, out_dry = run([os.path.join(HERE, "group_storyboard.py"), "--project", P, "--ep", "1", "--dry"])
    # rc 可以是 1（本样本没有空间档案，光感缺是 flag 不是硬错）；判的是分组本身
    dry_ok = ("硬错 0" in out_dry and "站位小节 3 个" in out_dry
              and "G01｜10s｜1-1｜原镜 001—002" in out_dry and "站位 1-1A" in out_dry
              and "G02｜10s｜1-1｜原镜 003—004" in out_dry and "站位 1-1B" in out_dry
              and "G03｜5s｜1-1｜原镜 005—005" in out_dry and "不跨站位合并" in out_dry
              and "G04｜5s｜1-1｜原镜 006—006" in out_dry and "不跨场次合并" in out_dry)

    rc_g, _ = run([os.path.join(HERE, "group_storyboard.py"), "--project", P, "--ep", "1"])
    gj = os.path.join(P, "_jobs", "storyboard", "EP01.groups.json")
    groups = json.load(io.open(gj, encoding="utf-8")).get("groups") if os.path.isfile(gj) else []
    gj_ok = ([g.get("blocking") for g in groups] == [["1-1A"], ["1-1B"], ["1-1C"], ["1-1A"]]
             and [list(g["shots"]) for g in groups] == [[1, 2], [3, 4], [5, 5], [6, 6]])

    blocks = BV.parse_director(md, 1, gj) if groups else []
    no_blk_text = all("机位在前厅" not in b["prompt"] and "站位1-1" not in b["prompt"]
                      and "框中框" not in b["prompt"] for b in blocks)
    bv_ok = (len(blocks) == 4 and blocks[0]["blocking"] == ["1-1A"]
             and blocks[2]["blocking"] == ["1-1C"] and no_blk_text)

    # p4s：每个被组引用的站位码一条；参考里场景在前；站位文字原样进提示词
    assets = json.load(io.open(os.path.join(P, "01_总表", "assets.json"), encoding="utf-8"))["assets"]
    _buf = io.StringIO()
    with _ctx.redirect_stdout(_buf):
        jobs = BJ.p4s_jobs(P, {"aspect": "9:16"}, assets, _ap.Namespace(ep="1"))
    j0 = (jobs or [{}])[0]
    pr = j0.get("prompt") or ""
    p4s_ok = (len(jobs) == 3 and j0.get("job_id") == "p4s:EP01:1-1A"
              and j0.get("groups") == ["G01", "G04"]
              and "画面里只有这 2 个人" in pr and "脚踩前厅地砖" in pr
              and "｜面朝南（门口）｜" in pr
              and [r.get("name") for r in (j0.get("refs") or [])][:1] == ["场景终稿:S001-1"])
    # 画幅：9:16 项目默认跟场景终稿 21:9（站位图竖屏暂停，2026-12-04 用户令）；显式 p4s_ratio 才走竖条
    p4s_ok = p4s_ok and (j0.get("params") or {}).get("ratio") == "21:9"
    with _ctx.redirect_stdout(io.StringIO()):
        jobs_v = BJ.p4s_jobs(P, {"aspect": "9:16", "p4s_ratio": "9:16"}, assets, _ap.Namespace(ep="1"))
    vert_ok = ((jobs_v or [{}])[0].get("params") or {}).get("ratio") == "9:16"

    # 门禁：合格稿 rc=0；站位码写错、站位写眼红族 都要红
    def gate_of(text):
        p = os.path.join(P, "06_分镜", "_T.md")
        write(p, text)
        return run([os.path.join(HERE, "check_storyboard.py"), "--project", P, "--file", p, "--ep", "1"])
    rc_ok, out_ok = gate_of(BLK_MD)
    rc_bad, out_bad = gate_of(BLK_MD.replace("### 站位1-1B｜", "### 站位1B｜"))
    rc_eye, out_eye = gate_of(BLK_MD.replace("手里拎着塑料袋", "赵大海眼眶泛红"))
    gate_ok = (rc_ok == 0 and rc_bad == 1 and "T0-D16" in out_bad
               and rc_eye == 1 and "T0-D16" in out_eye and "眼红族" in out_eye)

    ok = bl_ok and dry_ok and gj_ok and bv_ok and p4s_ok and vert_ok and gate_ok
    return ok, (f"站位码={list(doc['defs'])}（{'对' if bl_ok else '错'}）；"
                f"分 dry rc={rc_dry}/组 {[g.get('blocking') for g in groups]}（{'对' if dry_ok and gj_ok else '错'}）；"
                f"节点 {len(blocks)} 组、站站位文字{'已去掉' if no_blk_text else '还在提示词里'}；"
                f"p4s {len(jobs)} 条（{'对' if p4s_ok else '错'}）、默认 21:9／点名 9:16（{'对' if vert_ok else '错'}）；"
                f"门禁 合格 rc={rc_ok}/码写错 rc={rc_bad}/眼红 rc={rc_eye}")


def t64_state_pair(temp):
    """状态图两张：变化取 state_visual 三行、带力度句；产物命名必须旁挂「状态」，不许占老名字。"""
    import json as J, os as O, sys as S
    import importlib.util as u
    P = O.path.join(temp, "t64")
    O.makedirs(O.path.join(P, "01_总表", "设计"), exist_ok=True)
    O.makedirs(O.path.join(P, "02_提示词"), exist_ok=True)
    O.makedirs(O.path.join(P, "_jobs"), exist_ok=True)
    J.dump({"assets": [{"id": "C001", "type": "char", "name": "测试", "states": [
        {"sid": "C001-1", "label": "首"},
        {"sid": "C001-2", "label": "破损", "change": "相对首状态：破损",
         "state_visual": {"body": "校服肩线撕裂、下摆沾血污", "face": "灰土糊在两颊与鼻梁",
                          "hair": "几缕被汗与灰粘结贴在颊侧"}}]}]},
        io.open(O.path.join(P, "01_总表", "assets.json"), "w", encoding="utf-8"), ensure_ascii=False)
    spec = u.spec_from_file_location("_ap64", O.path.join(HERE, "asset_prompts.py"))
    AP = u.module_from_spec(spec); spec.loader.exec_module(AP)
    face, body = AP.state_pair(P, "C001-2")
    ok_face = ("灰土糊在两颊与鼻梁" in face and "几缕被汗与灰粘结贴在颊侧" in face
               and "校服肩线撕裂" not in face and "变化的力度" in face)
    ok_body = ("校服肩线撕裂、下摆沾血污" in body and "灰土糊在两颊" not in body
               and "变化的力度" in body)
    # 缺 state_visual 必须拦住
    J.dump({"assets": [{"id": "C001", "type": "char", "name": "测试", "states": [
        {"sid": "C001-9", "label": "无分析", "change": "相对首状态：某变化"}]}]},
        io.open(O.path.join(P, "01_总表", "assets.json"), "w", encoding="utf-8"), ensure_ascii=False)
    try:
        AP.state_pair(P, "C001-9"); blocked = False
    except SystemExit:
        blocked = True
    # 命名与绑定：状态面部必须落到 state_face，不许进 face
    bspec = u.spec_from_file_location("_bj64", O.path.join(HERE, "build_jobs.py"))
    BJ = u.module_from_spec(bspec); bspec.loader.exec_module(BJ)
    J.dump({"jobs": [
        {"job_id": "p3b:C001-2:状态面部", "sid": "C001-2", "state": "done", "node_id": "n1",
         "out": "04_精修/C001-2_状态面部.png", "view": "state_face"},
        {"job_id": "p3b:C001-2:状态全身", "sid": "C001-2", "state": "done", "node_id": "n2",
         "out": "04_精修/C001-2_三视图.png", "view": "body"}]},
        io.open(O.path.join(P, "_jobs", "p3b.json"), "w", encoding="utf-8"), ensure_ascii=False)
    nodes = BJ.char_asset_nodes(P, "full").get("C001-2") or {}
    ok_map = nodes.get("state_face") == "n1" and nodes.get("body") == "n2" and "face" not in nodes
    return (ok_face and ok_body and blocked and ok_map), (
        f"面部只带脸与发={ok_face}；全身只带身上={ok_body}；缺 state_visual 拦住={blocked}；"
        f"绑定 state_face/body 不串 face={ok_map}")


def t65_no_split_rule(temp):
    """2026-12-06 用户令：同一套装造只改表情/语气/站位不算新状态，这条要同时写进总监与资产阶段两份文档。"""
    key = "同装造不新增状态"
    hits = []
    for f in ("01_资产设定总监.md", "30_资产阶段.md"):
        p = os.path.join(os.path.dirname(HERE), "references", f)
        hits.append(os.path.isfile(p) and key in io.open(p, encoding="utf-8").read())
    return all(hits), f"01 号={hits[0]}；30 号={hits[1]}"


def main():
    global SRC
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    found = resolve_src()
    if not found:
        print("找不到自测样本：skill 自带的 _tests/fixture 缺文件（需要 %s）。" % " / ".join(NEED_FILES))
        print("重新安装本 skill，或用环境变量 %s=<项目路径> 指定一个同结构的项目。" % SRC_ENV)
        return 2
    SRC = found
    print("门禁自测：样本项目 " + SRC)
    print("临时项目 " + TMP)
    case("T1 基线能封存", t1_baseline)
    case("T2 漏词必须拦住", t2_missing_line)
    case("T3 台词只写进审计表也必须拦住", t3_audit_pollution)
    case("T4 「」与“”混用不算漏", t4_mixed_quotes)
    case("T5 apply 幂等", t5_apply_idempotent)
    case("T6 场景头归场", t6_anchor_beats)
    case("T7 场景资产缺失即拒写", t7_scene_unresolved)
    case("T8 节点提示词被清占位符能查出", t8_placeholder_lost)
    case("T9 空作业文件给可读错误", t9_empty_jobs)
    case("T11 上一幕显式换成上一组节点", t11_render_prev)
    case("T10 派工单晚于导演稿", t10_brief_newer)
    case("T12 场次不倒走（无台词镜不继承回上一场）", t12_no_backward)
    case("T12b 台词证据倒走必须硬错", t12b_flashback_hard)
    case("T13 主体状态号作场次证据", t13_subject_sid)
    case("T14 批量封存遇到仍在写的稿整批拒", t14_batch_seal_hot)
    case("T15 批量封存逐集独立出结果", t15_batch_seal_partial)
    case("T18 多房间场次：组内换到哪间挂哪间", t18_rooms_split)
    case("T19 多房间场次：群演不带房间", t19_rooms_crowd_no_carry)
    case("T21 --rebind 组边界照现有 groups.json", t21_rebind_keeps_bounds)
    case("T32 装箱折算：原文 20s 记 14s，默认 20-30 档判短", t32_pack_scale_and_default_mode)
    case("T32b 装箱档 10-15：14s 落在区间不判短", t32b_pack_short_mode)
    case("T32c 装箱档 10-15：21s 无切点必须报被迫切开", t32c_pack_over_cap_forces_cut)
    case("T32d 装箱档 20-30：无合法切点时放宽到 15s，不算 short", t32d_pack_relax_floor)
    case("T22 接缝：状态跳到总表没排的状态必须拦", t22_seam_state_jump)
    case("T23 接缝：回放上集台词 / 偷用下集台词必须拦", t23_seam_replay)
    case("T24 场景覆盖从 groups.json 取组参考", t24_coverage_reads_groups)
    case("T25 没有审计段也放行（只记录）", t25_no_audit_passes)
    case("T26 场次名对不上但总表只挂一个场景：按总表挂；挂两个仍拦", t26_sole_scene_fallback)
    case("T27 派工单带画幅；约束里出现自造的加镜措辞要告警", t27_brief_fields)
    case("T28 同一场次两个地点：不许静默取一个，拒写并指到 rooms", t28_same_beat_two_places)
    case("T29 scenes.json 的 rooms 按镜指定：插叙段与前段各归各屋", t29_scene_rooms_pin_flashback)
    case("T30 --allow-unresolved 不放行同 beat 多场景", t30_conflict_not_bypassed_by_allow)
    case("T31 斜俯机位高度门禁与提示词模板", t31_oblique_gate)
    case("T33 资产图模板固化：21:9 三格；三视图真实身体 + 颈托封口 + 受限姿态", t33_asset_templates)
    case("T34 合图：默认等高贴齐（放大较矮者、两列齐平、细缝）；--equal none 退回原尺寸直贴；限宽仍可用", t34_stitch_6k)
    case("T35 人台方案：三元素版式、无头无颈、两套 style、比例默认修正值", t35_ghost_templates)
    case("T36 设计总则与肉感写法：定性句、配色防模板色、细节可见、体格写布料受力", t36_design_rules)
    case("T37 多状态默认形态＝无头全身三视图 B：装造声明在、参考为首状态合图、U 单人全身", t37_state_template)
    case("T38 产物形态门禁：三件套齐才过；05_多状态 出现剧情单图必红；缺配对表必红", t38_pair_verify)
    case("T39 多状态提示词必含项：无装造结构／剧情画面／设计模块八项缺项／缺资产图设计模块，四类必红；湿身痕迹放行", t39_state_prompt_gate)
    case("T40 档位模式：精品全剧卡前；常规 10 集卡前、11 起卡后；下沉全剧卡后", t40_tier_plan)
    case("T41 画面写红眼族必须报 T0-D14", t41_red_eye_in_picture_blocked)
    case("T42 画面写「眼中带着泪光」不报", t42_tear_line_allowed)
    case("T43 台词原词里的红着眼不拦（只查画面行）", t43_dialogue_red_eye_allowed)
    case("T44 画面写脸红族必须报 T0-D15", t44_red_face_in_picture_blocked)
    case("T45 画面写「耳尖一热、视线先错开」不报", t45_shy_action_allowed)
    case("T46 旧设计定稿兼容（12-06 前项目）：缝死／缺落点／心理当现象／锚点没进 02 必红", t46_tension_gate)
    case("T47 资产提示词保留定稿：不再统一合身无痕，光位按定稿", t47_asset_consistency)
    case("T48 无 voices.json 时照常建节点（M16b，不因开口角色被跳过）", t48_no_voices_json_still_builds)
    case("T49 参考表按连边顺序自动生成；缺表/顺序不符整组拒建（M07）", t49_unnumbered_multi_refs_warn_not_block)
    case("T50 视频放行门禁：无凭据拒跑，放行后改参考/音色/提示词即失效", t50_video_gate_blocks_without_pass)
    case("T51 建前预检：装造不属于本场次报错，正文提到却没挂参考硬拦", t51_preflight_catches_wrong_state)
    case("T52 剧本场次解析：空行不错位、无号首场、（接1-2）、闪回、31-1 不误切", t52_beats_parse)
    case("T53 建前预检逐镜判场次：分组判错必红，主体提到未挂硬拦", t53_preflight_per_shot)
    case("T54 --pass 需预检凭据；告警放行要逐镜原文证据；预检后改分组凭据作废", t54_pass_needs_preflight)
    case("T55 仿真人横屏李元袖：路由、G 组秒数向上取整、参考行原位换、站位图只挂 pass、红眼扫非台词", t55_liyuanxiu_route)
    case("T56 一镜一段稿的站位小节：组不跨站位码、站位文字不进视频提示词、p4s 按站位出图、码错/眼红要拦", t56_blocking_1024)
    case("T57 原文卡 + 清单门禁（P7）：合格过；缺卡／原句造假／主角 D1／结构词无原句／竖瞳／位置词叠／超字数等必红", t57_poster_gate)
    case("T58 画报拼装回归（P10）：11 个结构开关 ≥2/7 逐字、≥0.9935；全开关 7/7", t58_poster_regress)
    case("T59 审核预检与 slim：妩媚降软、高危词、失效写法、同句位置词；slim 认 800 线不计负面", t59_moderation_and_slim)
    case("T60 完全换装路由：基准状态、full_change 门禁、新大头两张参考、B 沿用衣服", t60_full_change_route)
    case("T65 提取规则：同装造不新增状态写进两处文档", lambda: t65_no_split_rule(TMP))
    case("T64 状态图两张：变化取 state_visual、力度句、状态面部旁挂不串脸", lambda: t64_state_pair(TMP))
    bad = [x for x in RESULTS if not x[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 条门禁拦住；漏放 {len(bad)}")
    if not a.keep:
        fresh()
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
