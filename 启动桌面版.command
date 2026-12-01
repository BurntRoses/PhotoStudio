#!/bin/zsh
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import webview, uvicorn, rawpy' 2>/dev/null; then
  print "请先按 README 安装桌面版依赖，然后重新打开。"
  read -k 1
  exit 1
fi
export PYTHONPATH="$PWD/apps/engine${PYTHONPATH:+:$PYTHONPATH}"
exec .venv/bin/python -m photorecipelab.desktop "$@"
