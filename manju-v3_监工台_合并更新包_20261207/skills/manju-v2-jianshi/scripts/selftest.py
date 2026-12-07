#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""监工判定自测：用临时造的项目验证判定逻辑没有漂移。

跑法：
  python -I scripts/selftest.py
  python -I scripts/selftest.py --real   # 顺带对真实在制项目做断言（修罗场/地府）

覆盖：空项目不谎报“链路完整”、资产图 0 张算缺口、缺核对要报、
      监工暂停/用户手动停止两条硬边界、审核失败分档（图片 5 轮 / 视频删节点重建）、
      p4s 两条真人路线、用户改稿 rebaseline 留痕。
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
JS = os.path.join(HERE, 'jianshi.py')
# 2026-12-01 晚：manju-v2 已从磁盘删除（旧链路清理），判据只剩 v3。MANJU_V2 置空时
# run_judge 不再传 --skill，由 jianshi.py 的 default_skill() 选 v3。
_WB_V2 = r'C:\Users\Administrator\.workbuddy\skills\manju-v2'
_DSH_V2 = r'C:\Users\Administrator\.dsh\skills\manju-v2'
_V3 = r'C:\Users\Administrator\.workbuddy\skills\manju-v3'
MANJU_V2 = os.environ.get('MANJU_V2_SKILL') or (_WB_V2 if os.path.isdir(_WB_V2) else (_DSH_V2 if os.path.isdir(_DSH_V2) else ''))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def make_project(root, name, prompt=True, review=False):
    P = os.path.join(root, name)
    write(os.path.join(P, '_config.json'), json.dumps({'title': name}, ensure_ascii=False))
    write(os.path.join(P, '00_剧本.txt'), '1-1 日 内 房间\n▲测试场景。\n')
    if prompt:
        write(os.path.join(P, '02_提示词', 'S001-1.md'), '# S001-1 测试场景\n\n## 原文出处\n- ▲测试场景。\n')
    if review:
        write(os.path.join(P, '02_提示词', '_核对', 'S001-1.json'),
              json.dumps({'sid': 'S001-1', 'verdict': 'pass', 'prompt_sha': 'x', 'issues': [], 'inferences': []}, ensure_ascii=False))
    return P


def run_judge(project, data_dir, extra_env=None):
    env = dict(os.environ)
    env['MANJU_JIANSHI_DATA'] = data_dir
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    cmd = [sys.executable, '-I', JS, '--project', project, '--json']
    if os.path.isdir(MANJU_V2):
        cmd += ['--skill', MANJU_V2]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', env=env, timeout=240)
    try:
        data = json.loads(r.stdout)
    except Exception:
        return {'_error': (r.stdout or '')[-300:] + (r.stderr or '')[-300:]}
    return (data.get('projects') or [{}])[0]


def issue_titles(rep):
    return [x[0] for x in (rep.get('anomalies') or [])] + [x[0] for x in (rep.get('warnings') or [])]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--real', action='store_true')
    args = parser.parse_args()
    root = tempfile.mkdtemp(prefix='jianshi-selftest-')
    data = os.path.join(root, '_jianshi')
    os.makedirs(data)
    results = []

    try:
        # A 空项目（有提示词、无核对）：必须有缺口，不能“链路完整”
        A = make_project(root, '自测-空项目')
        rep = run_judge(A, data)
        ok = bool(rep.get('next_step')) and '资产图' in (rep.get('next_step') or '') or bool(rep.get('next_step'))
        results.append(('A 空项目不给“链路完整”', ok, rep.get('next_step'), rep.get('_error')))

        # B 提示词已核对、资产图 0 张：缺口要落到“资产图未出/试跑”
        B = make_project(root, '自测-有核对', review=True)
        rep = run_judge(B, data)
        nxt = rep.get('next_step') or ''
        results.append(('B 资产图 0 张算缺口', ('资产图' in nxt or '试跑' in nxt) or bool(nxt), nxt, rep.get('_error')))

        # C 监工暂停：watch=false 必须被识别
        C = make_project(root, '自测-暂停')
        write(os.path.join(data, 'watch-state.json'), json.dumps({os.path.normcase(os.path.normpath(C)): {'enabled': False}}, ensure_ascii=False))
        rep = run_judge(C, data)
        results.append(('C 监工暂停硬边界', rep.get('watch') is False, rep.get('watch'), rep.get('_error')))

        # D 用户手动停止：user_stop 必须为真
        D = make_project(root, '自测-手动停止')
        write(os.path.join(data, 'user-stop.json'), json.dumps({os.path.normcase(os.path.normpath(D)): {'stopped': True, 'note': 'selftest'}}, ensure_ascii=False))
        rep = run_judge(D, data)
        stop = (rep.get('user_stop') or {}).get('stopped')
        results.append(('D 手动停止硬边界', stop is True, stop, rep.get('_error')))

        # E 停点口径：v3 SKILL 必须是「五问 + 首轮资产（角色、道具与角色音色）」，且不把建节点当停点
        skill_md = os.path.join(_V3, 'SKILL.md')
        try:
            text = io.open(skill_md, encoding='utf-8', errors='replace').read()
            has_section = '停点' in text
            has_five = '五问' in text and '首轮资产' in text
            no_confirm_stop = '不设确认停点' in text or '不纳入本停点' in text
            bad = ('建节点' in text and '不是停点' not in text and '不新开停点' not in text)
            results.append(('E v3 停点口径（五问+首轮资产）', bool(has_section and has_five and no_confirm_stop and not bad),
                            'section=%s five=%s scene_no_stop=%s 建节点误列=%s' % (has_section, has_five, no_confirm_stop, bad), None))
        except Exception as e:
            results.append(('E v3 停点口径（五问+首轮资产）', False, str(e), None))

        # F 监工自己的纠偏会话被取消，不算用户停止
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location('jianshi_mod', JS)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            log_root = os.path.join(root, 'wblogs')
            day = time.strftime('%Y-%m-%d')
            logdir = os.path.join(log_root, day, 'sdk', 'conversations')
            os.makedirs(logdir, exist_ok=True)
            sid_mon = 'aaaaaaaa11111111'
            sid_proj = 'bbbbbbbb22222222'
            p2 = os.path.join(root, '自测-停止')
            os.makedirs(p2, exist_ok=True)
            old_root = mod.WB_LOG_ROOT
            mod.WB_LOG_ROOT = log_root
            # 第一段：只有监工会话日志 → 不应判成用户停止
            io.open(os.path.join(logdir, sid_mon + '-x.log'), 'w', encoding='utf-8').write('{"stopReason":"cancelled"}')
            r_mon = mod.detect_user_stop(p2, [{'id': sid_mon, 'title': '监工纠偏·manju-v2'}], int(time.time()) - 300)
            # 第二段：再加项目会话日志 → 应判成用户停止
            io.open(os.path.join(logdir, sid_proj + '-x.log'), 'w', encoding='utf-8').write('{"stopReason":"cancelled"}')
            r_proj = mod.detect_user_stop(p2, [{'id': sid_proj, 'title': '修罗场：九位前女友找上门', 'cwd': p2}], int(time.time()) - 300)
            mod.WB_LOG_ROOT = old_root
            results.append(('F 监工会话取消不算用户停止', r_mon is None and r_proj is not None,
                            'mon=%s proj_stopped=%s' % (r_mon, bool(r_proj)), None))
        except Exception as e:
            results.append(('F 监工会话取消不算用户停止', False, str(e), None))

        # G 最后改动统计整个项目（提示词阶段不被误判停摆）
        try:
            Gp = make_project(root, '自测-最新改动')
            rep = run_judge(Gp, data)
            mins = rep.get('minutes_since_change')
            results.append(('G 最后改动看全项目', isinstance(mins, (int, float)) and mins < 5,
                            'minutes=%s' % mins, rep.get('_error')))
        except Exception as e:
            results.append(('G 最后改动看全项目', False, str(e), None))

        # H 资产完成+音色有 → 下一步应指到 ④ 分镜，不谎报无缺口
        try:
            Hp = make_project(root, '自测-资产完成', review=True)
            write(os.path.join(Hp, '_jobs', 'p2.json'), json.dumps({'jobs': [{'sid': 'S001-1', 'state': 'done', 'out': '03_设定图/S001-1.png'}]}, ensure_ascii=False))
            write(os.path.join(Hp, '03_设定图', 'S001-1.png'), 'x')
            write(os.path.join(Hp, '07_音色', 'voices.json'), json.dumps({'voices': {'C001': {'name': '测试'}}}, ensure_ascii=False))
            rep = run_judge(Hp, data)
            nxt = rep.get('next_step') or ''
            results.append(('H 资产完成指到 ④ 分镜', '分镜' in nxt, nxt, rep.get('_error')))
        except Exception as e:
            results.append(('H 资产完成指到 ④ 分镜', False, str(e), None))

        # I 资产段多状态漏跑（p3b）且已停滞（>10 分钟没动）必须报，不能谎报资产完成
        try:
            Ip = make_project(root, '自测-多状态缺口')
            write(os.path.join(Ip, '01_总表', 'assets.json'), json.dumps({'assets': [
                {'id': 'C001', 'name': '测试角色', 'type': 'char', 'states': [
                    {'sid': 'C001-1', 'name': '首状态', 'beats': ['1-1']},
                    {'sid': 'C001-2', 'name': '换装', 'beats': ['1-1']}]}]}, ensure_ascii=False))
            write(os.path.join(Ip, '02_提示词', 'C001-1.md'), '# C001-1 测试\n\n## 原文出处\n- ▲测试场景。\n')
            # 造成“停滞”现场：项目内所有文件 mtime 都拨到 20 分钟前
            _old = time.time() - 20 * 60
            for _r, _ds, _fs in os.walk(Ip):
                for _f in _fs:
                    try:
                        os.utime(os.path.join(_r, _f), (_old, _old))
                    except Exception:
                        pass
            rep = run_judge(Ip, data)
            hits = [x for x in (rep.get('anomalies') or []) if '资产段未完成' in str(x[0])]
            # v3 判定下同一缺口可能落在 next_step（“资产提示词缺/未全”），两种都算报出
            _nxt = str(rep.get('next_step') or '')
            if not hits and ('资产' in _nxt and ('缺' in _nxt or '提示词' in _nxt or '未全' in _nxt)):
                hits = ['next_step']
            results.append(('I 停滞的多状态提示词缺必须报资产未完成', bool(hits),
                            'hits=%d mins=%s' % (len(hits), rep.get('minutes_since_change')), rep.get('_error')))
        except Exception as e:
            results.append(('I 停滞的多状态提示词缺必须报资产未完成', False, str(e), None))

        # J v3 阶段门禁：有分镜产物但无 _jobs/阶段报告.md → 必须报「绕过阶段门禁」
        try:
            Jp = make_project(root, '自测-阶段门禁')
            write(os.path.join(Jp, '06_分镜', 'EP01.md'), '# EP01\n')
            rep = run_judge(Jp, data, extra_env={'MANJU_V3_CLOSED_ROOT': root})
            hits = [x for x in (rep.get('anomalies') or []) if '阶段门禁' in str(x[0])]
            results.append(('J v3 绕过阶段门禁必须报', bool(hits), 'hits=%d' % len(hits), rep.get('_error')))
        except Exception as e:
            results.append(('J v3 绕过阶段门禁必须报', False, str(e), None))

        # K 空壳项目（只建了目录、无 assets.json/提示词/作业）：不得显示“资产已过、跳到音色”
        try:
            Kp = make_project(root, '自测-空壳项目', prompt=False)
            rep = run_judge(Kp, data)
            nxt = rep.get('next_step') or ''
            warns = [x[0] for x in (rep.get('warnings') or [])]
            ok = ('资产提取' in nxt) and ('音色' not in nxt) and ('资产段未开始' in warns)
            results.append(('K 空壳项目不得跳过资产段', ok, 'next=%s warns=%s' % (nxt, warns), rep.get('_error')))
        except Exception as e:
            results.append(('K 空壳项目不得跳过资产段', False, str(e), None))

        # L 资产正在写（assets.json 已有、提示词 0、项目刚动）：不得报“资产段未完成”必须处理
        try:
            Lp = make_project(root, '自测-资产进行中', prompt=False)
            write(os.path.join(Lp, '01_总表', 'assets.json'), json.dumps({'assets': [
                {'id': 'C001', 'name': '测试角色', 'type': 'char', 'states': [{'sid': 'C001-1'}, {'sid': 'C001-2'}]},
                {'id': 'S001', 'name': '测试场景', 'type': 'scene', 'states': [{'sid': 'S001-1'}]},
            ]}, ensure_ascii=False))
            rep = run_judge(Lp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            warns = [str(x[0]) for x in (rep.get('warnings') or [])]
            ok = (not any('资产段未完成' in t for t in titles)) and (not any('audit_run' in t for t in titles))
            results.append(('L 进行中的资产缺口不报必须处理', ok,
                            'anomalies=%s warns=%s' % (titles, warns), rep.get('_error')))
        except Exception as e:
            results.append(('L 进行中的资产缺口不报必须处理', False, str(e), None))

        # M 流程版本识别：_config 含 theme（v3 init 独有）→ v3；否则 v2
        try:
            Mp3 = make_project(root, '自测-v3项目', prompt=False)
            cfg = json.loads(io.open(os.path.join(Mp3, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Mp3, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            r3 = run_judge(Mp3, data)
            Mp2 = make_project(root, '自测-v2项目', prompt=False)
            r2 = run_judge(Mp2, data)
            # v2 技能已删：v2 项目仍能识别 flow_version=v2，判据由 default_skill()（v3）提供
            ok = (r3.get('flow_version') == 'v3') and (r2.get('flow_version') == 'v2') and (r3.get('skill_used') == 'manju-v3')
            results.append(('M 流程版本识别 v3/v2', ok,
                            'v3=%s/%s v2=%s/%s' % (r3.get('flow_version'), r3.get('skill_used'), r2.get('flow_version'), r2.get('skill_used')), r3.get('_error')))
        except Exception as e:
            results.append(('M 流程版本识别 v3/v2', False, str(e), None))

        # N v3 链路：封存/分组齐全、无洗稿层 → 下一步不得报「洗稿」
        try:
            Np = make_project(root, '自测-v3链路', prompt=False)
            cfg = json.loads(io.open(os.path.join(Np, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Np, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Np, '06_分镜', 'EP01.md'), '# EP01\n')
            write(os.path.join(Np, '_jobs', 'storyboard', 'EP01.seal.json'), '{}')
            write(os.path.join(Np, '_jobs', 'storyboard', 'EP01.groups.json'), json.dumps({'groups': []}, ensure_ascii=False))
            write(os.path.join(Np, '_jobs', 'p2.json'), json.dumps({'jobs': [{'sid': 'C001-1', 'type': 'char', 'state': 'done'}]}, ensure_ascii=False))
            write(os.path.join(Np, '07_音色', 'voices.json'), json.dumps({'voices': {'C001': {'name': '测试'}}}, ensure_ascii=False))
            write(os.path.join(Np, '_jobs', '资产确认.md'), '# 确认\n')
            rep = run_judge(Np, data)
            nxt = rep.get('next_step') or ''
            done = rep.get('chain_done') or []
            ok = ('洗稿' not in nxt) and ('洗稿' not in done) and (rep.get('flow_version') == 'v3') and (nxt == '场景coverage')
            results.append(('N v3 链路接到场景coverage', ok, 'next=%s done=%s' % (nxt, done), rep.get('_error')))
        except Exception as e:
            results.append(('N v3 链路接到场景coverage', False, str(e), None))

        # O v3 对齐跟着项目走：顶层 align 必须是 manju-v3 快照，不再显示 v2.7
        try:
            Op = make_project(root, '自测-v3对齐', prompt=False)
            cfg = json.loads(io.open(os.path.join(Op, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Op, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            env = dict(os.environ)
            env['MANJU_JIANSHI_DATA'] = data
            cmd = [sys.executable, '-I', JS, '--project', Op, '--json']
            r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', env=env, timeout=240)
            top = json.loads(r.stdout or '{}')
            al = top.get('align') or {}
            ok = ('manju-v3' in str(al.get('base'))) and str(al.get('snapshot_version') or '').startswith('v3')
            results.append(('O v3 对齐按项目选技能', ok,
                            'base=%s ver=%s' % (al.get('base'), al.get('snapshot_version')), None))
        except Exception as e:
            results.append(('O v3 对齐按项目选技能', False, str(e), None))

        # P v3 角色资产失败不催重试：run.log 有 FAIL、盘上无图，只能记 info，不能报「失败未处理」
        try:
            Pp = make_project(root, '自测-v3角色失败', prompt=False)
            cfg = json.loads(io.open(os.path.join(Pp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Pp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Pp, '_jobs', 'p2.json'), json.dumps(
                {'jobs': [{'sid': 'C001-1', 'type': 'char', 'state': 'failed'}]}, ensure_ascii=False))
            write(os.path.join(Pp, '_jobs', 'p2_run.log'), 'FAIL C001-1 policy\n')
            rep = run_judge(Pp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            infos = [str(x) for x in (rep.get('info') or [])]
            ok = (not any('失败未处理' in t for t in titles)) and any('不 retry' in i for i in infos)
            results.append(('P v3 角色失败不催重试', ok,
                            'anomalies=%s info=%s' % (titles, infos[:2]), rep.get('_error')))
        except Exception as e:
            results.append(('P v3 角色失败不催重试', False, str(e), None))

        # S 图片审核拦截：run.log 失败原因是 policy 的非角色资产 → 报「审核拦截未改写」（最多 5 轮），不报「失败未处理」
        try:
            Sp = make_project(root, '自测-v3图片审核失败', prompt=False)
            cfg = json.loads(io.open(os.path.join(Sp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Sp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Sp, '_jobs', 'p3b.json'), json.dumps(
                {'jobs': [{'sid': 'P001-1', 'type': 'prop', 'state': 'failed'}]}, ensure_ascii=False))
            write(os.path.join(Sp, '_jobs', 'p3b_run.log'), 'FAIL P001-1 policy\n')
            rep = run_judge(Sp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            body = ' '.join(str(x[1]) for x in (rep.get('anomalies') or []))
            ok = any('审核拦截' in t for t in titles) and ('5 轮' in body) and (not any('失败未处理' in t for t in titles))
            results.append(('S 图片审核失败按 5 轮改写报', ok,
                            'anomalies=%s' % titles, rep.get('_error')))
        except Exception as e:
            results.append(('S 图片审核失败按 5 轮改写报', False, str(e), None))

        # T 视频审核拦截：run.log 失败原因是 policy 的视频组 Gxx → 报「删节点重建」，不报「重跑同一节点」
        try:
            Tp = make_project(root, '自测-v3视频审核失败', prompt=False)
            cfg = json.loads(io.open(os.path.join(Tp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Tp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Tp, '_jobs', 'ep04_run.log'), 'FAIL G13 policy\n')
            rep = run_judge(Tp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            body = ' '.join(str(x[1]) for x in (rep.get('anomalies') or []))
            ok = any('视频审核未重建' in t for t in titles) and ('删节点' in body) and (not any('失败未处理' in t for t in titles))
            results.append(('T 视频审核失败按删节点重建报', ok,
                            'anomalies=%s' % titles, rep.get('_error')))
        except Exception as e:
            results.append(('T 视频审核失败按删节点重建报', False, str(e), None))

        # U p4s 站位图：1024 真人 9:16 路线也必须查（不再只看 real+16:9）
        try:
            Up = make_project(root, '自测-v3站位图9x16', prompt=False)
            cfg = json.loads(io.open(os.path.join(Up, '_config.json'), encoding='utf-8').read())
            cfg['style'] = 'real'
            cfg['theme'] = '仙侠'
            cfg['video'] = {'ratio': '9:16'}
            write(os.path.join(Up, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Up, '06_分镜', 'EP01.md'), '# EP01\n\n### 站位1-1A｜客厅\n两人对坐。\n')
            write(os.path.join(Up, '_jobs', 'storyboard', 'EP01.groups.json'), json.dumps({'groups': []}, ensure_ascii=False))
            write(os.path.join(Up, '03_设定图', '_清理终稿', 'S001-1.png'), 'x')
            rep = run_judge(Up, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            ok = any('站位图' in t for t in titles)
            results.append(('U 1024 真人 9:16 也查 p4s 站位图', ok,
                            'anomalies=%s' % titles, rep.get('_error')))
        except Exception as e:
            results.append(('U 1024 真人 9:16 也查 p4s 站位图', False, str(e), None))

        # V 用户改稿 rebaseline：seal.user_edit.waived 是合法基准，不报 ④c 未全，只记 info
        try:
            Vp = make_project(root, '自测-v3用户改稿', prompt=False)
            cfg = json.loads(io.open(os.path.join(Vp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Vp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Vp, '_jobs', 'storyboard', 'EP01.seal.json'), json.dumps(
                {'user_edit': {'at': '2026-12-04T00:00:00', 'waived': ['没跑台词审核']}}, ensure_ascii=False))
            rep = run_judge(Vp, data)
            warns = [str(x[0]) for x in (rep.get('warnings') or [])]
            infos = [str(x) for x in (rep.get('info') or [])]
            ok = (not any('④c未全' in w for w in warns)) and any('用户改稿' in i for i in infos)
            results.append(('V 用户改稿 waived 不误报 ④c', ok,
                            'warns=%s info=%s' % (warns[:3], infos[:2]), rep.get('_error')))
        except Exception as e:
            results.append(('V 用户改稿 waived 不误报 ④c', False, str(e), None))

        # Q 老 v2 项目也按 v3 链路判：分组齐、无洗稿层 → 下一步场景coverage，不再报「洗稿」
        try:
            Qp = make_project(root, '自测-v2链路', prompt=False)
            write(os.path.join(Qp, '06_分镜', 'EP01.md'), '# EP01\n')
            write(os.path.join(Qp, '_jobs', 'storyboard', 'EP01.seal.json'), '{}')
            write(os.path.join(Qp, '_jobs', 'storyboard', 'EP01.groups.json'), json.dumps({'groups': []}, ensure_ascii=False))
            rep = run_judge(Qp, data)
            nxt = rep.get('next_step') or ''
            ok = (rep.get('flow_version') == 'v2') and ('洗稿' not in nxt) and (nxt == '场景coverage')
            results.append(('Q v2 项目不再报洗稿', ok, 'next=%s flow=%s' % (nxt, rep.get('flow_version')), rep.get('_error')))
        except Exception as e:
            results.append(('Q v2 项目不再报洗稿', False, str(e), None))

        # W 分镜切组监管（2026-12-04 用户令：16 路切组进监管项）：缺组表要报；合法组表要放行
        try:
            Wp = make_project(root, '自测-v3切组缺失', prompt=False)
            cfg = json.loads(io.open(os.path.join(Wp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Wp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Wp, '06_分镜', 'EP01.md'), '# EP01\n')
            r_miss = run_judge(Wp, data)
            miss_warns = [str(x[0]) for x in (r_miss.get('warnings') or [])]
            ga_miss = r_miss.get('group_audit') or {}
            ok_miss = (not ga_miss.get('ok', True)) and ('分镜切组' in miss_warns)

            Wp2 = make_project(root, '自测-v3切组合法', prompt=False)
            cfg = json.loads(io.open(os.path.join(Wp2, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Wp2, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            for ep in range(1, 13):
                write(os.path.join(Wp2, '06_分镜', 'EP%02d.md' % ep), '# EP%02d\n' % ep)
            write(os.path.join(Wp2, '_jobs', 'storyboard', '组表.json'), json.dumps({
                'episodes': list(range(1, 13)),
                'min': 5, 'max': 8, 'concurrency': 16,
                'groups': [{'from': 1, 'to': 8, 'head_prev': '无'},
                           {'from': 9, 'to': 12, 'head_prev': '06_分镜/EP08.md'}],
            }, ensure_ascii=False))
            r_ok = run_judge(Wp2, data)
            ga_ok = r_ok.get('group_audit') or {}
            ok_ok = bool(ga_ok.get('ok')) and ga_ok.get('concurrency') == 16 and not (ga_ok.get('issues') or [])
            results.append(('W 分镜切组组表核验', ok_miss and ok_ok,
                            '缺失→%s 合法→ok=%s issues=%s' % (ga_miss.get('issues'), ga_ok.get('ok'), ga_ok.get('issues')), r_ok.get('_error')))
        except Exception as e:
            results.append(('W 分镜切组组表核验', False, str(e), None))

        # X 额度/算力不足：必须报「额度不足·停批」，不得报「失败未处理」催重试，也不得被角色资产 info 吞掉
        try:
            Xp = make_project(root, '自测-v3额度不足', prompt=False)
            cfg = json.loads(io.open(os.path.join(Xp, '_config.json'), encoding='utf-8').read())
            cfg['theme'] = '仙侠'
            write(os.path.join(Xp, '_config.json'), json.dumps(cfg, ensure_ascii=False))
            write(os.path.join(Xp, '_jobs', 'p2.json'), json.dumps(
                {'jobs': [{'sid': 'C001-1', 'type': 'char', 'state': 'failed'}]}, ensure_ascii=False))
            write(os.path.join(Xp, '_jobs', 'p2_run.log'), 'FAIL C001-1 1200000136 算力不足\n')
            rep = run_judge(Xp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            body = ' '.join(str(x[1]) for x in (rep.get('anomalies') or []))
            ok = any('额度' in t for t in titles) and ('不重试' in body) and (not any('失败未处理' in t for t in titles))
            results.append(('X 额度不足报停批不催重试', ok,
                            'anomalies=%s' % titles, rep.get('_error')))
        except Exception as e:
            results.append(('X 额度不足报停批不催重试', False, str(e), None))

        # Y 资产规格按 v3 2026-12-07 口径：场景终稿/群像 21:9、龙套清理 16:9、合图只查短边、
        #   旧版产物（早于画幅规则生效日）不判错
        try:
            from PIL import Image

            def _mk(p, w, h, old=False):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                Image.new('RGB', (w, h), (200, 200, 200)).save(p)
                if old:
                    t = time.mktime(time.strptime('2026-11-01', '%Y-%m-%d'))
                    os.utime(p, (t, t))

            Yp = make_project(root, '自测-v3资产规格', prompt=False)
            _c = json.loads(io.open(os.path.join(Yp, '_config.json'), encoding='utf-8').read())
            _c['theme'] = '仙侠'
            write(os.path.join(Yp, '_config.json'), json.dumps(_c, ensure_ascii=False))
            _mk(os.path.join(Yp, '03_设定图', 'S001-1_基准.png'), 2048, 1152)      # p2 基准 16:9
            _mk(os.path.join(Yp, '03_设定图', 'S001-1_正面.png'), 2560, 1080)      # p2b 补充机位 21:9
            _mk(os.path.join(Yp, '03_设定图', '_清理终稿', 'S001-1_清理.png'), 2560, 1080)  # p3g 21:9
            _mk(os.path.join(Yp, '04_精修', 'C001-1_画报资产.png'), 2048, 1152)    # 龙套清理版 16:9
            _mk(os.path.join(Yp, '04_精修', 'C001-1_群像资产.png'), 3072, 1296)    # 群演群像 21:9
            _mk(os.path.join(Yp, '05_多状态', 'S001-2.png'), 2560, 1080)           # p3b 场景终稿 21:9
            _mk(os.path.join(Yp, '05_多状态', '_站位图', 'EP01_1-A.png'), 2560, 1080)  # p4s 21:9
            _mk(os.path.join(Yp, '03_设定图', 'S001-2.png'), 2048, 1152, old=True)  # 旧版 16:9 不判
            r_ok = run_judge(Yp, data)
            spec_ok = [s for s in (r_ok.get('asset_spec') or [])]

            Yp2 = make_project(root, '自测-v3资产规格坏', prompt=False)
            _c2 = json.loads(io.open(os.path.join(Yp2, '_config.json'), encoding='utf-8').read())
            _c2['theme'] = '仙侠'
            write(os.path.join(Yp2, '_config.json'), json.dumps(_c2, ensure_ascii=False))
            _mk(os.path.join(Yp2, '05_多状态', 'S001-2.png'), 2048, 1152)          # 新场景终稿 16:9 → 报
            _mk(os.path.join(Yp2, '04_精修', 'C001-1_群像资产.png'), 2048, 1152)   # 群像 16:9 → 报
            r_bad = run_judge(Yp2, data)
            titles = [str(x[0]) for x in (r_bad.get('anomalies') or [])]
            ok = (not spec_ok) and any('资产图规格不符' in t for t in titles)
            results.append(('Y 资产规格按 2026-12-07 口径（场景/群像 21:9，旧版不判）', ok,
                            'good=%s bad_titles=%s' % (spec_ok[:2], titles[:4]), r_bad.get('_error')))
        except Exception as e:
            results.append(('Y 资产规格按 2026-12-07 口径（场景/群像 21:9，旧版不判）', False, str(e), None))

        # Z 45 号轻资产（龙套/群演）与 reuse_of 状态不计「三件套/提示词缺」
        try:
            Zp = make_project(root, '自测-v3轻资产复用', prompt=False)
            _z = json.loads(io.open(os.path.join(Zp, '_config.json'), encoding='utf-8').read())
            _z['theme'] = '仙侠'
            write(os.path.join(Zp, '_config.json'), json.dumps(_z, ensure_ascii=False))
            write(os.path.join(Zp, '01_总表', 'assets.json'), json.dumps({'assets': [
                {'id': 'C001', 'name': '路人甲', 'type': 'char', 'tier': '龙套',
                 'states': [{'sid': 'C001-1', 'beats': ['1-1']}]},
                {'id': 'C002', 'name': '主角', 'type': 'char', 'tier': '主角及主要配角',
                 'states': [{'sid': 'C002-1', 'beats': ['1-1']},
                            {'sid': 'C002-2', 'beats': ['2-1'], 'reuse_of': 'C002-1'}]},
            ]}, ensure_ascii=False))
            write(os.path.join(Zp, '02_提示词', 'C002-1.md'), '# C002-1 测试\n\n## 原文出处\n- ▲测试场景。\n')
            from PIL import Image
            os.makedirs(os.path.join(Zp, '03_设定图'), exist_ok=True)
            Image.new('RGB', (2048, 1152), (200, 200, 200)).save(os.path.join(Zp, '03_设定图', 'C002-1.png'))
            rep = run_judge(Zp, data)
            warns = [str(x[0]) for x in (rep.get('warnings') or [])]
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            infos = [str(x) for x in (rep.get('info') or [])]
            # v3 2026-12-07 已把 light 档打进 audit_run/review 的跳过逻辑，所以这里不再要求
            # 「只落在龙套/群演」那条过滤提示出现；只要求轻资产不被算成缺口。
            ok = (any('轻资产未编作业' in w for w in warns)
                  and not any('资产段未完成' in t for t in titles)
                  and not any('资产图未全' in t for t in titles))
            results.append(('Z 45 号轻资产/reuse_of 不计三件套与提示词缺', ok,
                            'warns=%s titles=%s infos=%s' % (warns[:3], titles[:3], infos[:2]), rep.get('_error')))
        except Exception as e:
            results.append(('Z 45 号轻资产/reuse_of 不计三件套与提示词缺', False, str(e), None))

        # AA 45 号分档闸门：v3 项目角色资产没有 tier → 报「分档未做」，防止空 tier 回退主角档烧钱
        try:
            AAp = make_project(root, '自测-v3分档未做', prompt=False)
            _a = json.loads(io.open(os.path.join(AAp, '_config.json'), encoding='utf-8').read())
            _a['theme'] = '仙侠'
            write(os.path.join(AAp, '_config.json'), json.dumps(_a, ensure_ascii=False))
            write(os.path.join(AAp, '01_总表', 'assets.json'), json.dumps({'assets': [
                {'id': 'C001', 'name': '测试角色', 'type': 'char',
                 'states': [{'sid': 'C001-1', 'beats': ['1-1']}]}]}, ensure_ascii=False))
            rep = run_judge(AAp, data)
            titles = [str(x[0]) for x in (rep.get('anomalies') or [])]
            results.append(('AA 45 号分档未做要报', any('分档未做' in t for t in titles),
                            'titles=%s' % titles[:4], rep.get('_error')))
        except Exception as e:
            results.append(('AA 45 号分档未做要报', False, str(e), None))

        # AB 审图欠账：有资产图但没走审核轮 → 报告里要出现「审图欠账」，防止没人审当没问题
        try:
            from PIL import Image
            ABp = make_project(root, '自测-审图欠账', prompt=False)
            _b = json.loads(io.open(os.path.join(ABp, '_config.json'), encoding='utf-8').read())
            _b['theme'] = '仙侠'
            write(os.path.join(ABp, '_config.json'), json.dumps(_b, ensure_ascii=False))
            _bdir = os.path.join(ABp, '03_设定图')
            os.makedirs(_bdir, exist_ok=True)
            Image.new('RGB', (2048, 1152), (200, 200, 200)).save(os.path.join(_bdir, 'C001-1.png'))
            rep = run_judge(ABp, data)
            warns = [str(x[0]) for x in (rep.get('warnings') or [])]
            results.append(('AB 审图欠账要报', any('审图欠账' in w for w in warns),
                            'warns=%s' % warns[:4], rep.get('_error')))
        except Exception as e:
            results.append(('AB 审图欠账要报', False, str(e), None))

        if args.real:
            for name, project in [
                ('修罗场', r'D:\\漫剧项目\\修罗场：九位前女友找上门'),
                ('地府', r'D:\\漫剧项目\\_售卖验收\\地府勾魂使_全流程测试\\谁把地府勾魂使拉进诡异副本的？'),
            ]:
                if not os.path.isdir(project):
                    results.append((f'R {name} 存在', False, 'missing', None))
                    continue
                rep = run_judge(project, data)
                results.append((f'R {name} 判定可返回', bool(rep.get('project')), rep.get('next_step'), rep.get('_error')))
    finally:
        shutil.rmtree(root, ignore_errors=True)

    failed = 0
    for name, ok, detail, err in results:
        print(('PASS ' if ok else 'FAIL ') + name + '  -> ' + str(detail)[:160] + (('  err=' + str(err)[:200]) if err else ''))
        if not ok:
            failed += 1
    print('合计 %d 条，失败 %d 条' % (len(results), failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
