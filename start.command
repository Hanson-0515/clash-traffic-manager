#!/bin/bash
set -e
cd -- "$(dirname -- "$0")"
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
  printf '%s\n' '需要 Python 3.9 或更新版本。'
  read -r -p '按回车关闭'
  exit 1
fi
python3 -B scripts/server.py --open "$@" || {
  result=$?
  read -r -p '启动失败。按回车关闭'
  exit "$result"
}
