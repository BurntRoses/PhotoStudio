# PhotoStudio 桌面版

桌面版包含完整的本机处理引擎。临时修一张照片可以用 GitHub Release 中的免安装浏览器版；多帧合成、RAW、16 位 TIFF 和三维处理用桌面工作台。部分处理依赖另装的 COLMAP、Siril 或模型。

## 安装包

- **macOS（Apple 芯片）**：打开 `PhotoStudio-macOS-arm64.dmg`，将 `PhotoStudio.app` 拖到「应用程序」，再从那里打开。开发构建未做 Apple 公证，不作为正式签名版本发布。
- **Windows（x64）**：运行 `PhotoStudio-Windows-x64-Setup.exe`，完成后从「开始」菜单打开。需要 Microsoft Edge WebView2 Runtime。

## 从源码运行

下载并解压项目源码，安装 Python 3.12，在源码目录打开终端。macOS：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e './apps/engine[desktop,raw]'
open '启动桌面版.command'
```

Windows PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "./apps/engine[desktop,raw]"
.\.venv\Scripts\python.exe -m photorecipelab.desktop
```

默认素材与成片目录为 `~/Pictures/PhotoRecipeLab`，可用 `PRL_WORKSPACE` 修改。

## 构建与检查

```bash
python -m pip install -e './apps/engine[dev,desktop,raw,package]'
python scripts/build_desktop.py --output build/desktop
python scripts/build_installer.py --build build/desktop --output dist
```

在目标系统构建；Windows 需 Inno Setup 6。GitHub 的 `desktop-development` 工作流可自行触发，生成和检查安装包。分发前核对平台签名和[第三方许可](DESKTOP_THIRD_PARTY.md)。
