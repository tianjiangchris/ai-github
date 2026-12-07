# 可选：每 10 分钟自动巡检 + 每轮审一轮资产图

监工台本身是“点一下看一次”。要它自动巡查，需要在 DSH 里建一个定时任务；任务每轮做两件事：

1. 跑 `jianshi.py` 巡检（版本对齐 / 项目阶段 / 停点 / 失败作业 / 异常）；
2. **每轮对在制项目跑一轮资产图审核**（`asset_audit.py`，只审新图/改动的图，每轮上限 12 张）。

## 建任务

在 DSH 里对 Agent 说：

> 建一个每 10 分钟运行的定时任务，按 `<安装目录>\schedule-巡检任务.md` 里的提示词跑漫剧监工巡检 + 每轮资产图审核。

或者直接把下面整段作为 `schedule_create` 的 `prompt`，`rrule` 用：

```
FREQ=MINUTELY;INTERVAL=10
```

`target` 选 `this_session`（或一个专门的监工会话）。

## 提示词模板

把 `<DSH_HOME>`（默认 `C:\Users\<你>\.dsh`）、`<PYTHON>`、`<SKILL_DIR>`、`<项目根>` 替换成实际路径。

```
【wb 漫剧监工·自动巡检】

1. 先对齐版本：& "<PYTHON>" "<SKILL_DIR>\scripts\jianshi.py" --align；有漂移就 --resync，再判。
2. 巡检：& "<PYTHON>" "<SKILL_DIR>\scripts\jianshi.py"（自动挑在制项目）。
   硬边界：项目 watch=false → 只报「监工已暂停」；项目 user_stop → 只报「用户已手动停止」。
3. 自动处理上一轮遗留：只做免费动作；要花积分/删除/重出先报数等用户授权。
   每处理一条把动作追加到项目 _jobs/决策记录.md。
4. 资产图审核轮（用户令：每轮巡检都要审一轮）：
   对每个在制项目跑：
   & "<PYTHON>" "<SKILL_DIR>\scripts\asset_audit.py" --project "<项目路径>" --new --limit 12 --json-out "<临时目录>\audit-new.json"
   - returned=0 就跳过；
   - 有 items 就按 item 的 expected / job_prompt / prompt / table_row / ref_image 逐张 read_image 审，
     把 issues 与 checked_images 写成结果 JSON，再：
     & "<PYTHON>" "<SKILL_DIR>\scripts\asset_audit.py" --project "<项目路径>" --commit --input "<结果文件>"
   - 只审不生：不改图、不改提示词、不重出；重出等用户点名。每轮上限 12 张，remaining>0 下轮续。
5. 报告 8 行内：技能版本｜项目｜阶段｜下一步｜处理了什么｜审图 N 张（P0/P1/P2，剩余）｜P0/排队/剩余什么。
   无异常只回「无异常」。
```

## 审图口径

见 `<SKILL_DIR>\references\资产图审核轮.md`。关键三条，避免把既定版式判成错误：

- 03 角色 = 设定画报（多格 + 文字是要求）；
- 04/05 角色 = 五元素资产图（左 2 头肩 + 右 3 无头人台，多格是预期，不要求动作姿态）；
- 03/05 道具场景 = 单张。

## 注意

- 这个任务用 WorkBuddy 的会话数据做“在跑吗”的判断；wb 没开时只会报停摆/无活跃会话，不会自己出图。
- 第一次接管老项目可先跑一次 `asset_audit.py --init-state` 把已有人工审过的图标为已审，避免重复审。
- 定时任务只是“巡查 + 审图 + 记录”，不替 wb 推进流水线。
