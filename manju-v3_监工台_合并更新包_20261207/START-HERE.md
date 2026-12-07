# START HERE · 给接手的 DSH Agent 看

用户刚把这个压缩包丢给你，说了一句「更新一下 / 装一下」。包里是**两样东西**，一次装完：

- **manju-v3**：漫剧制作流程 2026-12-07 版（45 号资产分级、46 号男性角色库、43/44 号面部模板、场景终稿 21:9、合图上下竖拼、卡审重出到过审、16 路分镜）
- **监工台**：`manju-v2-jianshi` 1.3.6 + 两个 DSH 插件（`dsh-manju-jianshi`、`dsh-manju-monitor`）。1.3.6 在 1.3.5 上补了 macOS 安装和运行，技能正文仍是 2026-12-07 这套判据。

你要做的事只有一件：跑合并安装器，把两边装到本机。**不要让我手工解压、不要问我要不要装、不要把这个包当技能上传。**

---

## 三步

### 1. 解压（用 Python，不要用 unzip）

```bash
python -I -B -X utf8 -c "import zipfile,sys,os; z=os.path.abspath(sys.argv[1]); d=os.path.dirname(z); zipfile.ZipFile(z).extractall(d); print(os.path.join(d, os.path.splitext(os.path.basename(z))[0]))" "<这个 zip 的完整路径>"
```

它会打印解压后的目录（根上有 `install_all.py`）。

### 2. 跑合并安装器

Windows 优先用 DSH 自带的 python（不确定路径就先调 `load_workspace_dependencies`，或用
`%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`）。
macOS 用 `python3`，或双击 `安装更新-macOS.command`。DSH 的 python 在 macOS 上一般是
`~/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python/bin/python3`。

```bash
python3 -I -B -X utf8 install_all.py --yes
```

它会依次：备份旧 v3 → 装 `~/.workbuddy/skills/manju-v3`（有 `voice-director` 一并装）→ 装监工台技能与插件（Windows 调 `install.ps1`，macOS / Linux 调 `install_jianshi.py`，不调用 PowerShell）→ 跑自测。

### 3. 看结果、收尾

**成功的标志**（exit code 0）是这一行：

```
[OK] 合并更新完成：manju-v3(2026-12-07) + 监工台 1.3.6（合并包，含 macOS）
```

再看最后一行 JSON：

- `selftests` 里 v3 lint / v3 门禁自测 / v3 分档回归 / 监工 selftest / 监工 --align 全为 `rc: 0`
- `jianshi.needsReload=true`：用 `plugin_manager` 的 `list_plugins` 找到 `@local/dsh-manju-jianshi` 和 `@local/dsh-manju-monitor`，`set_plugin` 先 `enabled=false` 再 `enabled=true`
- `jianshi.freshInstall` 非空：这台机器以前没装过插件，用 `plugin_manager` 的 `install_bundle` 把列出的目录装上（先 monitor 再 jianshi），然后让我重启 DSH
- `jianshi.fallback=true`：插件没装上，只有技能装了；把 JSON 原样告诉我，别自己改包

最后**只报 5 行**：v3 装到哪、监工台版本、插件要不要重载、自测是否全过、失败就贴 `[!]` 行与 JSON。

---

## 常见失败

| 现象 | 处理 |
|---|---|
| 找不到 DSH 目录 | 让我先打开/登录一次 DSH，再重跑 |
| `python` 不在 PATH | 用 DSH runtime 的 python.exe（路径见上），或先 `load_workspace_dependencies` |
| `install.ps1` 被策略拦 | 手工跑 `powershell -NoProfile -ExecutionPolicy Bypass -File "install.ps1"`；本目录 `.bat` 已带 Bypass |
| 只想体检 | `python -I -B -X utf8 install_all.py --check` |
| 包解压不完整 | 重新解压整个 zip，别只拿里面的单个文件夹 |

## 回滚

旧版已自动备份成 zip：

- `~/.workbuddy/_skill_backups/manju-v3-*.zip`
- `~/.workbuddy/_skill_backups/voice-director-*.zip`
- `~/.dsh/_skill_backups/manju-v2-jianshi-*.zip`

要回滚就把对应 zip 解压回原目录（先备份当前版本）。

## 不要做

- 不要 `unzip`（中文路径/编码会坏）
- 不要手工改 `payload` 里的文件
- 不要因为自测里某条失败就删技能重来；先把 `[!]` 和 JSON 给我
- 不要动 `D:\漫剧项目` 下的任何项目文件
