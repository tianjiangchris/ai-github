#!/bin/bash
# 监工台合并包 · macOS 入口。双击后安装 manju-v3 技能、voice-director 和监工台。
cd "$(dirname "$0")" || exit 1

find_py() {
  local base ver app rel cand
  # DeepSeek Harness 第一次用到 Python 后，解释器在这里。优先用它，避开 macOS 的 /usr/bin/python3 空壳。
  cand="$HOME/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python/bin/python3"
  if [ -x "$cand" ]; then
    echo "$cand"
    return 0
  fi
  for app in "/Applications/DeepSeek Harness.app" "$HOME/Applications/DeepSeek Harness.app"; do
    [ -d "$app" ] || continue
    for rel in \
      "Contents/Resources/runtime/python/bin/python3" \
      "Contents/Resources/runtime/bin/python3" \
      "Contents/Resources/runtime/dependencies/python/bin/python3"
    do
      cand="$app/$rel"
      if [ -x "$cand" ]; then
        echo "$cand"
        return 0
      fi
    done
  done
  base="$HOME/.workbuddy/binaries/python/versions"
  if [ -d "$base" ]; then
    ver=$(ls -1 "$base" 2>/dev/null | sort -V | tail -n 1)
    if [ -n "$ver" ] && [ -x "$base/$ver/bin/python3" ]; then
      echo "$base/$ver/bin/python3"
      return 0
    fi
  fi
  if command -v python3 >/dev/null 2>&1; then
    cand=$(command -v python3)
    case "$cand" in
      /usr/bin/python3)
        xcode-select -p >/dev/null 2>&1 || cand=""
        ;;
    esac
    if [ -n "$cand" ] && "$cand" -c "import sys; raise SystemExit(0 if sys.version_info>=(3,10) else 1)" >/dev/null 2>&1; then
      echo "$cand"
      return 0
    fi
  fi
  return 1
}

PY=$(find_py) || {
  echo "[X] 找不到能用的 python3。"
  echo "    请先安装并打开一次 DeepSeek Harness，或安装 Python 3.10+ 后再双击。"
  read -n 1 -s -r -p "按任意键关闭"
  echo
  exit 1
}

echo "[*] 使用 $PY"
"$PY" -I -B -X utf8 install_all.py --yes "$@"
code=$?
echo
if [ "$code" -eq 0 ]; then
  echo "[OK] 装完了。完全退出 DeepSeek Harness 再打开。"
  echo "    第一次安装还要在里面接上插件：先 @local/dsh-manju-monitor，再 @local/dsh-manju-jianshi。"
else
  echo "[X] 安装没完成，往上翻窗口里的报错。"
fi
read -n 1 -s -r -p "按任意键关闭"
echo
exit "$code"
