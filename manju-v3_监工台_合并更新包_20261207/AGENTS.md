# 监工台更新包（给 DSH Agent 看的）

这个目录是 **监工台（dsh-manju-jianshi）分发包 1.3.6**，不是漫剧项目。macOS 不要跑下面的 PowerShell：在本目录执行 `python3 install_all.py --yes`，或双击 `安装更新-macOS.command`。已装过的机器用 `python3 ~/.dsh/skills/manju-v2-jianshi/scripts/update_self.py --package "<zip 或文件夹>"`。

## 当用户说「帮我更新这个技能 / 更新监工台 / 升级监工台」时

按下面做，**不要**按漫剧监工巡检流程跑，**不要**读漫剧项目：

1. 先看用户给的是 **zip** 还是文件夹（两种都认）：

   - **zip**：不要让用户手工解压。已装技能的机器直接跑自更新器，把 zip 路径传给 `-PackagePath`，它会解压到 `~/.dsh/update-packages/_staging`：

     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.dsh\skills\manju-v2-jianshi\scripts\update_self.ps1" -PackagePath "<zip 路径>"
     ```

     没有自更新器（1.1.1 及更早）就跑本包解压后的 `install.ps1 -ZipPath "<zip 路径>"`。

   - **文件夹**：直接用该目录；已装技能的机器优先跑自更新器：

     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.dsh\skills\manju-v2-jianshi\scripts\update_self.ps1" -PackagePath "<本包目录>"
     ```

     它会自己比版本、备份、调 `install.ps1`，打印 `---JIANSHI-UPDATE-JSON---{...}---END---`。

   - 没有自更新器（1.1.1 及更早）就直接跑本包安装器：

     ```powershell
     powershell -NoProfile -ExecutionPolicy Bypass -File "<本包目录>\install.ps1"
     ```

     同样打印 `---JIANSHI-INSTALL-JSON---{...}---END---`，把中间那段 JSON 当结果读。

2. 按 JSON 处理：

   - `needsReload: true` → 用 `plugin_manager` 的 `list_plugins` 找到 `@local/dsh-manju-jianshi` 和 `@local/dsh-manju-monitor`，`set_plugin` 先 `enabled=false` 再 `enabled=true`；重载不成就明确让用户重启 DSH。
   - `freshInstall` 非空（这台机器以前没装过）→ 把里面列出的目录用 `plugin_manager` 的 `install_bundle` 装一遍（先 `dsh-manju-monitor`，再 `dsh-manju-jianshi`），然后重启 DSH。
   - `ok: false` → 把 `warnings` / `logTail` 原样告诉用户，不要假装成功。
   - `already-latest` → 直说已是最新，不要重复替换。

3. 报告（5 行内）：旧版本 → 新版本、备份路径、技能是否已换、插件要不要重启；提醒用户**新开一个会话**再用。

4. 不要改任何漫剧项目文件，不要重出图。

## 如果没有 `plugin_manager` 工具

不要放弃：`install.ps1` 已经完成技能替换和插件文件替换（`plugins` 数组里有实际路径）。
告诉用户「插件文件已换，但需要重启 DSH 才生效」，并让用户重启 DSH；重启后侧边栏「监工台」应显示 1.3.2 的内容。
如果 `freshInstall` 非空，说明这台机器之前没装过插件，重启也不会出现入口，需要用户手动安装本地插件（把本目录 `plugins\*` 两个文件夹装进 profile）——这种情况把报错原样上报，不要编。

## 分发包怎么来的

- 技能：`~/.dsh/skills/manju-v2-jianshi`（1.3.2，manju-v3 判据，含 `scripts/update_self.ps1` 自更新器）
- 插件：`C:\Users\Administrator\Aurabot\qq-chats\dsh-manju-jianshi`（1.3.2）、`dsh-manju-monitor` 1.0.1
- 详细说明见同目录 `README.md` 和 `更新说明.md`
