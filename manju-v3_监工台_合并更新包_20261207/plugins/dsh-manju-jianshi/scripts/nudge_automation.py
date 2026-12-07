# -*- coding: utf-8 -*-
"""把一条监工纠偏指令写进 wb 的 automations 表（一次性、固定 id，重复写会覆盖同一条）。

wb 的调度器只在启动时加载任务，所以写库后要重启 wb 才会执行。
用法：
  python nudge_automation.py --project <剧目录> --prompt-file <指令文件> [--delay 120]
"""
import argparse, json, os, sqlite3, sys, time, uuid

HOME = os.path.expanduser('~')
DB = os.environ.get('MANJU_WB_DB') or os.path.join(HOME, '.workbuddy', 'workbuddy.db')
OWNER = os.environ.get('MANJU_WB_OWNER', '')
NUDGE_ID = 'manju-jianshi-nudge'


def detect_owner(cur):
    for sql in (
        'select owner_user_id from automations where owner_user_id is not null and owner_user_id != "" limit 1',
        'select user_id from sessions where user_id is not null and user_id != "" limit 1',
    ):
        try:
            row = cur.execute(sql).fetchone()
            if row and row[0]:
                return str(row[0])
        except Exception:
            continue
    return OWNER


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', required=True)
    ap.add_argument('--prompt-file', required=True)
    ap.add_argument('--delay', type=int, default=120, help='next_run_at = now + delay 秒')
    a = ap.parse_args()
    prompt = open(a.prompt_file, encoding='utf-8').read()
    now = int(time.time() * 1000)
    next_run = now + a.delay * 1000
    cwds = json.dumps([a.project.replace('\\', '/')], ensure_ascii=False)
    con = sqlite3.connect(DB, timeout=15)
    cur = con.cursor()
    owner = detect_owner(cur)
    row = cur.execute('select id from automations where id=?', (NUDGE_ID,)).fetchone()
    if row:
        cur.execute('''update automations set prompt=?, status='ACTIVE', next_run_at=?, cwds=?,
                       last_run_at=NULL, updated_at=?, deleted_at=NULL where id=?''',
                    (prompt, next_run, cwds, now, NUDGE_ID))
        action = 'updated'
    else:
        cur.execute('''insert into automations (id,name,prompt,status,schedule_type,next_run_at,cwds,rrule,
                       model_id,model_is_thinking,skills_json,push_to_wechat,push_to_wecom_bot,
                       owner_user_id,owner_status,permission_mode,created_at,updated_at,workspace_scope)
                       values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (NUDGE_ID, '监工纠偏·manju-v2', prompt, 'ACTIVE', 'recurring', next_run, cwds,
                     'FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=1;BYHOUR=0;BYMINUTE=0', 'custom-local:deepseek-flash', 0, '["manju-v2"]',
                     0, 0, owner, 'confirmed', 'fullAccess', now, now, 'task'))
        action = 'inserted'
    con.commit()
    print(json.dumps({'ok': True, 'action': action, 'id': NUDGE_ID,
                      'next_run_at': next_run, 'project': a.project}, ensure_ascii=False))


if __name__ == '__main__':
    main()
