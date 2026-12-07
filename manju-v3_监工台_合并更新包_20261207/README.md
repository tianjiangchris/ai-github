# 监工台合并包（dsh-manju-jianshi 1.3.6，含 macOS）

这是 **manju-v3 + DSH 侧边栏「监工台」+ 监工技能 manju-v2-jianshi** 的合并分发包。

- 适用：Windows 或 macOS，加上 DeepSeek Harness（DSH）。
- macOS：双击 `安装更新-macOS.command`，或在本目录执行 `python3 install_all.py --yes`。只检查不写盘用 `体检-只检查不改动-macOS.command`。
- Windows：仍可双击 `一键更新.bat`，或让安装器调用 `install.ps1`。
- 旧版装过没装过都行；装过的是**原地替换**，不用重装、不用改配置。
- 交付形态：**文件夹 + zip**（2026-12-04 用户授权打包）。给员工发用 `dsh-manju-jianshi-1.3.2.zip`，直接拖进 DSH 对话框，不用手工解压（安装器与自更新器都会解）；本地升级用解压后的文件夹也行。

## 包里有什么

| 目录 | 作用 |
|---|---|
| `skills\manju-v2-jianshi\` | 监工技能 1.3.2（manju-v3 判据，含自更新脚本 `scripts\update_self.ps1`） |
| `plugins\dsh-manju-jianshi\` | 侧边栏「监工台」插件 1.3.2 |
| `plugins\dsh-manju-monitor\` | 监工台依赖的产出物读取插件 1.0.1 |
| `install.ps1` | 本机替换器：备份 → 覆盖技能/插件 → 校验 → 输出结果 JSON |
| `一键更新.bat` | 给不想用命令行的人：双击就行 |
| `给DSH-更新指令.md` | 直接粘给 DSH Agent 的一段话 |
| `更新说明.md` | 这一版改了什么、升之前要知道什么 |
| `VERSION.txt` | 版本号 |
| `SHA256SUMS.txt` | 文件校验和（可选核对） |

## 更新（选一种）

### 方式 A：一句话（推荐，已装 1.1.2 及以后版本）

1. 把 `dsh-manju-jianshi-1.3.2.zip`（或解压后的同名文件夹）放到桌面，或放进 `%USERPROFILE%\.dsh\update-packages\`；zip 不用手工解压。
2. 在 DSH 对话框发：

   ```
   帮我更新这个技能
   ```

3. Agent 会跑技能里的 `scripts\update_self.ps1`：自己找版本最高的分发包 → 比版本 → 备份 → 调 `install.ps1` 替换。装完重启一次 DSH。
4. **新开一个会话**再用监工台。

> 老版本的技能还不认识这句话时，把 zip（或文件夹）路径粘给它，或照 `给DSH-更新指令.md` 里那段发。

### 方式 B：双击 `一键更新.bat`

1. 双击本目录的 `一键更新.bat`，等窗口跑完（约 5–15 秒）。
2. 窗口提示完成后，关闭 DSH 再打开（或让 DSH 重载监工台插件）。
3. 刷新 DSH 页面，左侧「监工台」还在，版本已是 1.3.2。

### 方式 C：命令行

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<本包目录>\install.ps1"
```

- 加 `-DryRun` 只看计划不写盘。
- 加 `-DshHome "<目录>"` 指定非默认的 `.dsh` 目录。
- 加 `-NoAgentsRule` 不改 `%USERPROFILE%\.dsh\AGENTS.md`。

## 更新具体做了什么

`install.ps1` 会：

1. 找到当前 profile 里 `@local/dsh-manju-jianshi`（和 `@local/dsh-manju-monitor`）实际链接的目录；
2. 把旧技能、旧插件备份到 `%USERPROFILE%\.dsh\_backups\jianshi-update\<时间>\`；
3. 用本包内容**原地替换**技能目录与插件目录（只增/覆盖/删旧版残留，保留你自己放的 `.bak` 文件）；
4. 在 `%USERPROFILE%\.dsh\AGENTS.md` 末尾维护一段「监工台更新」规则（带标记，幂等，可删）；
5. 建 `%USERPROFILE%\.dsh\update-packages\` 投放目录，以后新包放这里就能一句话更新；
6. 校验技能版本、插件文件、Python 脚本语法，把结果写进 `%USERPROFILE%\.dsh\plugin-data\dsh-manju-jianshi\last-update.json`。

**不会**动任何漫剧项目文件，**不会**重出图，**不会**改你的 profile 配置。

## 更新后为什么还要重启 DSH / 重载插件

技能文件是下次开新会话时读的；插件的 Host 代码（`index.js` / `mobile.js` / `thumb.js`）已经在内存里，必须重载才生效。两种办法：

- 让 DSH Agent 在 `plugin_manager` 里把 `@local/dsh-manju-jianshi`（entryId 一般是 `include:manju-jianshi`）和 `@local/dsh-manju-monitor`（`include:manju-monitor`）先禁用再启用；
- 或者直接重启 DSH（最稳）。

## 以后怎么更新

1. 拿到新的 `dsh-manju-jianshi-x.y.z` 文件夹；
2. 放到桌面，或放进 `%USERPROFILE%\.dsh\update-packages\`；
3. 在 DSH 对话框发：`帮我更新这个技能`。

技能里的 `scripts\update_self.ps1` 会自动找版本最高的分发包、比版本、备份、替换；已是新版本就直说，不会重复装。

## 没装过监工台的机器

`install.ps1` 会把插件先放到 `%USERPROFILE%\.dsh\extensions\dsh-manju-jianshi-1.3.2\plugins\`，并提示「新装待接」。这时让 DSH Agent 用 `plugin_manager` 的 `install_bundle` 装一下（先 `dsh-manju-monitor`，再 `dsh-manju-jianshi`），然后重启 DSH。`给DSH-更新指令.md` 里已经写了这一步。

## 验收（1 分钟）

1. 左侧栏有「监工台」；
2. 「扫描新项目」能列出 `D:\漫剧项目` 下的项目；
3. 选一个项目能出状态卡；
4. 看 `%USERPROFILE%\.dsh\skills\manju-v2-jianshi\VERSION`，第一行是 `1.3.2`；
5. 手机版（同一 WiFi 扫码）能开，浅色/深色主题都正常，配对弹窗是实底白框。

## 回滚

备份在 `%USERPROFILE%\.dsh\_backups\jianshi-update\<时间>\`：

```powershell
# 先关 DSH，再把备份覆盖回去
Copy-Item "<备份>\skills\manju-v2-jianshi" "$env:USERPROFILE\.dsh\skills\" -Recurse -Force
Copy-Item "<备份>\plugins\dsh-manju-jianshi" "<当前插件目录的上级>" -Recurse -Force
```

## 常见问题

- **DSH 说没有 `plugin_manager`**：把 `给DSH-更新指令.md` 后半段（「如果没有 plugin_manager」）给它；还不行就手动按 `install.ps1` 打印的路径覆盖文件，重启 DSH。
- **提示文件被占用 / 拒绝访问**：先关掉 DSH 再跑 `一键更新.bat`。
- **没有 WorkBuddy / libtv**：监工台照样能装、能扫项目；「纠正 wb」「出图」这类执行侧功能不可用。
- **项目根不是 `D:\漫剧项目`**：装完改 profile 的 `cordis.patch.yml`（参考 `config.example.yml`），不要改插件源码。
- **更新后侧边栏没变**：没重启/没重载插件；关掉 DSH 重开一次。
- **不想让安装器写 AGENTS.md**：跑 `install.ps1 -NoAgentsRule`，或手工删掉 `AGENTS.md` 里 `<!-- manju-jianshi-update:start -->` 到 `<!-- ...:end -->` 那段。

## 给管理员

- 开发机源码在 `C:\Users\Administrator\Aurabot\qq-chats\dsh-manju-jianshi`（profile 是 `link:` 指过去的）；本包是从源码与技能目录直接打的，不含 `.bak-*` / `.bug-*` / `.ok-*` / `__pycache__` 这些开发残留。
- 打包内容 = 当前技能 `~/.dsh/skills/manju-v2-jianshi`（1.3.2）+ 当前插件源码（1.3.2）+ 依赖 `dsh-manju-monitor` 1.0.1。
- 以后出新包：`_发布包\_build_jianshi_1.3.2.py` 改版本号后重跑，payload 与 SHA256SUMS 自动刷新。
