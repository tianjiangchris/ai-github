#!/bin/bash
# 监工台合并包 · macOS 入口。双击后安装 manju-v3 技能、voice-director 和监工台。
cd "$(dirname "$0")" || exit 1

find_py() {
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return 0
  fi
  local base ver
  for base in "$HOME/.workbuddy/binaries/python/versions" "$HOME/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python"; do
    [ -d "$base" ] || continue
    if [ -x "$base/bin/python3" ]; then
      echo "$base/bin/python3"
      return 0
    fi
    ver=$(ls -1 "$base" 2>/dev/null | sort -V | tail -n 1)
    if [ -n "$ver" ] && [ -x "$base/$ver/bin/python3" ]; then
      echo "$base/$ver/bin/python3"
      return 0
    fi
  done
  return 1
}

PY=$(find_py) || {
  echo "[X] 找不到 python3。先安装 Python 3.10+ 再双击。"
  read -n 1 -s -r -p "按任意键关闭"
  echo
  exit 1
}

echo "[*] 使用 $PY"
"$PY" -I -B -X utf8 install_all.py --yes "$@"
code=$?
echo
if [ "$code" -eq 0 ]; then
  echo "[OK] 装完了。重启 DSH，或让 DSH 把监工台插件禁用再启用。"
else
  echo "[X] 安装没完成，往上翻窗口里的报错。"
fi
read -n 1 -s -r -p "按任意键关闭"
echo
exit "$code"
