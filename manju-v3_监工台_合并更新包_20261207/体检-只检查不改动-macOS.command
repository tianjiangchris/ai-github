#!/bin/bash
# 只检查，不写盘。
cd "$(dirname "$0")" || exit 1

find_py() {
  local base ver app rel cand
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
  read -n 1 -s -r -p "按任意键关闭"
  echo
  exit 1
}

"$PY" -I -B -X utf8 install_all.py --check "$@"
code=$?
echo
read -n 1 -s -r -p "按任意键关闭"
echo
exit "$code"
