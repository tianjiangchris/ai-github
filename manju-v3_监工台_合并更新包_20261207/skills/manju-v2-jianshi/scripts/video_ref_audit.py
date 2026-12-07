# -*- coding: utf-8 -*-
"""视频节点参考边核对：groups 声明的 refs vs 画布节点实际 imageList/videoList。
只读、免费。发现缺失即报（这是 2026-12-01 漏检事故的补丁）。"""
import subprocess, json, sys, os, io, glob

sys.stdout.reconfigure(encoding='utf-8')


def main():
    P = sys.argv[sys.argv.index('--project') + 1] if '--project' in sys.argv else None
    if not P:
        print('usage: video_ref_audit.py --project <P> [--json]')
        return 2
    as_json = '--json' in sys.argv
    home = os.path.expanduser('~')
    lib_candidates = [
        os.environ.get('DSH_LIBTV_EXE') or '',
        os.path.join(home, '.libtv', 'libtv'),
        os.path.join(home, '.libtv', 'libtv.exe'),
        os.path.join(os.environ.get('USERPROFILE', ''), '.libtv', 'libtv.exe'),
    ]
    lib = next((path for path in lib_candidates if path and os.path.isfile(path)), '')
    cfg = json.load(io.open(os.path.join(P, '_config.json'), encoding='utf-8-sig'))
    proj = cfg.get('libtv_project')
    if not lib or not os.path.isfile(lib) or not proj:
        print(json.dumps({'checked': False}, ensure_ascii=False))
        return 0

    # 画布节点表：name<->id 双向（imageList 项常常只有 nodeId，没有 label）
    r = subprocess.run([lib, 'node', 'list', '-p', str(proj)], capture_output=True, text=True, encoding='utf-8', timeout=120)
    raw = r.stdout or ''
    s, e = raw.find('{'), raw.rfind('}')
    nodes = json.loads(raw[s:e + 1]).get('nodes') or []
    name2id, id2name = {}, {}
    for n in nodes:
        nm, nid = n.get('name'), n.get('id')
        if nm and nid:
            name2id[nm] = nid
            id2name[nid] = nm
    vids = {n.get('name'): n.get('id') for n in nodes if n.get('type') == 'video' and n.get('name')}

    findings = []
    checked = 0
    for gf in sorted(glob.glob(os.path.join(P, '_jobs', 'storyboard', 'EP*.groups.json'))):
        g = json.load(io.open(gf, encoding='utf-8-sig'))
        ep = g.get('ep')
        for grp in g.get('groups') or []:
            gid = grp.get('g')
            refs = [x for x in (grp.get('refs') or []) if x]
            cands = [nm for nm in vids if str(nm).startswith('EP%02d-%s' % (ep, gid)) and '尾' not in str(nm)]
            if not cands:
                findings.append({'ep': ep, 'g': gid, 'problem': '节点不存在', 'missing': refs})
                continue
            nm = cands[0]
            rr = subprocess.run([lib, 'node', nm, '-p', str(proj)], capture_output=True, text=True, encoding='utf-8', timeout=90)
            raw2 = rr.stdout or ''
            s2, e2 = raw2.find('{'), raw2.rfind('}')
            try:
                d = json.loads(raw2[s2:e2 + 1])
            except Exception:
                findings.append({'ep': ep, 'g': gid, 'problem': '节点读取失败', 'missing': []})
                continue
            checked += 1
            params = (d.get('data') or {}).get('params') or {}
            imgs = []
            for it in (params.get('imageList') or []):
                it = it or {}
                lab = it.get('label') or ''
                if not lab:
                    nid = it.get('nodeId') or ''
                    lab = id2name.get(nid) or ''
                imgs.append(str(lab))
            have = set()
            for lab in imgs:
                if not lab:
                    continue
                have.add(lab.split('·')[0].split('-')[0])
            miss = [r0 for r0 in refs if r0.split('-')[0] not in have]
            if miss:
                findings.append({'ep': ep, 'g': gid, 'node': nm, 'problem': '缺参考', 'missing': miss,
                                 'imgs': imgs})

    out = {'checked': True, 'project': P, 'groups_checked': checked, 'findings': findings}
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        print('视频参考边核对：%d 组，缺参考 %d 组' % (checked, len(findings)))
        for f in findings:
            print(' - EP%02d-%s %s 缺 %s' % (f['ep'], f['g'], f['problem'], f.get('missing')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
