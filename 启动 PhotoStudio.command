#!/bin/zsh
# PhotoStudio for macOS · local launcher
# Uses a separate supported Python environment; never changes an existing Python 3.15.
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

printf '\n  PhotoStudio · 启动中\n  ───────────────────────\n'

pause_exit() {
  printf '\n按回车关闭窗口… '
  read -r ignored || true
  exit 1
}

if [[ "$(uname -s)" != 'Darwin' ]]; then
  echo '此启动器适用于 macOS。'
  pause_exit
fi

# Accept prebuilt dependency-supported CPython versions, prioritizing 3.12.
find_compatible_python() {
  PYTHON=''
  local candidate
  for candidate in \
    /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.14 \
    /usr/local/bin/python3.12 /usr/local/bin/python3.13 /usr/local/bin/python3.14 \
    /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
    /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 \
    /Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14 \
    /opt/homebrew/bin/python3.11 /usr/local/bin/python3.11 \
    /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 \
    python3.12 python3.13 python3.14 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c \
      'import sys; raise SystemExit(not ((3, 11) <= sys.version_info[:2] <= (3, 14)))' >/dev/null 2>&1; then
      PYTHON="$(command -v "$candidate")"
      return 0
    fi
  done
  return 1
}

find_uv() {
  UV=''
  local candidate
  for candidate in /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" uv; do
    if command -v "$candidate" >/dev/null 2>&1; then
      UV="$(command -v "$candidate")"
      return 0
    fi
  done
  return 1
}

venv_is_supported() {
  [[ -x .venv/bin/python ]] && .venv/bin/python -c \
    'import sys; raise SystemExit(not ((3, 11) <= sys.version_info[:2] <= (3, 14)))' >/dev/null 2>&1
}

# A ready, supported virtual environment can run even when only Python 3.15 is system-installed.
if [[ -f .venv/pyvenv.cfg ]] && ! venv_is_supported; then
  echo '  · 检测到不兼容或损坏的项目运行环境，正在重建（不影响系统 Python）…'
  rm -rf -- .venv
fi

if ! venv_is_supported; then
  if find_compatible_python; then
    printf '  ✓ 检测到兼容 Python：%s\n' "$("$PYTHON" -c 'import sys; print(sys.version.split()[0])')"
    echo '  · 为本项目创建独立环境…'
    if ! "$PYTHON" -m venv .venv; then
      echo '创建环境失败。请确认该 Python 安装完整。'
      pause_exit
    fi
  else
    echo '  · 检测到系统没有本项目已验证兼容的 Python 3.11–3.14。'
    echo '  · 如果你已安装 Python 3.15，可以保留；无需卸载或降级。'
    echo '  · 可用 uv 单独下载 Python 3.12，专供 PhotoStudio 使用。'
    if ! find_uv; then
      printf '\n  是否安装 uv（Astral 官方环境管理工具）并自动配置运行环境？[Y/n] '
      read -r reply || true
      if [[ "${reply:-Y}" != [yY] && "${reply:-Y}" != '是' ]]; then
        echo '你可以自行安装 uv，随后重新双击启动器。'
        pause_exit
      fi
      if command -v brew >/dev/null 2>&1; then
        echo '  · 使用 Homebrew 安装 uv…'
        if ! brew install uv; then
          echo 'Homebrew 安装 uv 失败。请检查网络与上方错误。'
          pause_exit
        fi
      else
        echo '  · 从 https://astral.sh/uv/install.sh 下载官方安装脚本…'
        installer="$(mktemp "${TMPDIR:-/tmp}/photorecipelab-uv.XXXXXX")"
        if ! curl --fail --location --silent --show-error --max-time 90 \
          'https://astral.sh/uv/install.sh' -o "$installer"; then
          rm -f -- "$installer"
          echo '下载 uv 失败。请检查网络。'
          pause_exit
        fi
        if ! sh "$installer"; then
          rm -f -- "$installer"
          echo '安装 uv 失败。请检查上方错误。'
          pause_exit
        fi
        rm -f -- "$installer"
      fi
      if ! find_uv; then
        echo '已执行安装，但未找到 uv。请关闭终端重新双击。'
        pause_exit
      fi
    fi
    echo '  · 正在准备独立 Python 3.12（首次使用需联网）…'
    if ! "$UV" venv --python 3.12 .venv; then
      echo '自动下载或创建 Python 环境失败。请检查网络。'
      pause_exit
    fi
  fi
fi

printf '  ✓ 项目 Python：%s\n' "$(.venv/bin/python -c 'import sys; print(sys.version.split()[0])')"
if [[ "$(uname -m)" == 'arm64' ]]; then
  py_arch="$(.venv/bin/python -c 'import platform; print(platform.machine())')"
  if [[ "$py_arch" == 'arm64' ]]; then
    echo '  ✓ Apple Silicon 原生运行'
  else
    echo '  ⚠ 当前项目 Python 不是 ARM64 版本，可能以 Rosetta 运行。'
  fi
fi

if ! .venv/bin/python -c 'import fastapi, rawpy, cv2, PIL, imageio_ffmpeg, tifffile, imagecodecs' >/dev/null 2>&1; then
  echo '  · 正在安装图像处理组件（首次使用需联网）…'
  if .venv/bin/python -m pip --version >/dev/null 2>&1; then
    if ! .venv/bin/python -m pip install -e './apps/engine[raw]'; then
      echo '照片处理组件安装失败。请保留错误信息。'
      pause_exit
    fi
  else
    if ! find_uv; then
      echo '  · 项目环境没有 pip，将安装 uv…'
      if .venv/bin/python -m ensurepip --upgrade >/dev/null 2>&1; then
        .venv/bin/python -m pip install -e './apps/engine[raw]' || pause_exit
      else
        echo '缺少 pip 和 uv，无法安装依赖。'
        pause_exit
      fi
    else
      if ! "$UV" pip install --python .venv/bin/python -e './apps/engine[raw]'; then
        echo '照片处理组件安装失败。请保留错误信息。'
        pause_exit
      fi
    fi
  fi
fi

export PRL_WORKSPACE="$HOME/Pictures/PhotoRecipeLab"
export PYTHONPATH="$PWD/apps/engine${PYTHONPATH:+:$PYTHONPATH}"
if ! mkdir -p "$PRL_WORKSPACE"; then
  echo '无法创建照片保存目录。请检查「图片」目录权限。'
  pause_exit
fi
printf '  ✓ 照片保存在：%s\n' "$PRL_WORKSPACE"
echo '  · 启动本地网页…'
if ! .venv/bin/python -m photorecipelab.launch; then
  echo '启动失败。请保留上方错误信息。'
  pause_exit
fi
printf '\n程序已退出。按回车关闭窗口… '
read -r ignored || true
