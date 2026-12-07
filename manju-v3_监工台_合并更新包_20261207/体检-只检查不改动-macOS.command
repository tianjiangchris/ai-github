#!/bin/bash
# 只检查，不写盘。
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
  echo "[X] 找不到 python3。"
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
