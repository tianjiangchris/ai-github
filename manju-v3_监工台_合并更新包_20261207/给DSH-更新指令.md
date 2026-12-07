# 给 DSH Agent 的更新指令（复制下面整段）

> 用法：把 `manju-v3_监工台_合并更新包_20261207.zip` 放到桌面（或任意目录），把它拖进 DSH 对话框，再发下面这段。
> **不用我手工解压，不用问我要不要装。**

---

我把「manju-v3 + 监工台 合并更新包」给你了，路径是：

`<把这里换成实际路径，例如 C:\Users\你\Desktop\manju-v3_监工台_合并更新包_20261207.zip>`

zip 形态就行，**不用我手工解压**。请帮我一次装完，不要让我敲命令：

1. **解压**（用 Python zipfile，不要用 unzip）：

   ```bash
   python -I -B -X utf8 -c "import zipfile,sys,os; z=os.path.abspath(sys.argv[1]); d=os.path.dirname(z); zipfile.ZipFile(z).extractall(d); print(os.path.join(d, os.path.splitext(os.path.basename(z))[0]))" "<zip 路径>"
   ```

2. **跑合并安装器**。Windows 用 DSH runtime 的 `python.exe`（不确定就先 `load_workspace_dependencies`）。macOS 用 `python3`，不要调用 PowerShell：

   ```bash
   python3 -I -B -X utf8 install_all.py --yes
   ```

3. **成功后收尾**：看到 `[OK] 合并更新完成` 与 JSON 后——
   - `needsReload=true`：用 `plugin_manager` 把 `@local/dsh-manju-jianshi`、`@local/dsh-manju-monitor` 先禁用再启用；
   - `freshInstall` 非空：用 `plugin_manager install_bundle` 装上（先 monitor 再 jianshi），然后让我重启 DSH；
   - 最后只报 5 行：v3 装到哪、监工台版本、插件要不要重载、自测是否全过、失败就贴 `[!]` 行和 JSON。

**不要**把这个包当技能上传，**不要**动用户的漫剧项目文件（Windows 常见是 `D:\漫剧项目`，macOS 常见是 `~/漫剧项目`）。
