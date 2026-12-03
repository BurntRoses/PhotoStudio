# PhotoStudio 桌面版

免安装可使用[浏览器工作台](https://burntroses.github.io/PhotoStudio/photo.html)。RAW、16 位 TIFF、自动对齐和三维重建使用桌面版。

## 安装包

- **[macOS（Apple 芯片）](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-macOS-arm64.dmg)**：打开 DMG，把 PhotoStudio 拖入「应用程序」。构建未做 Apple 公证。
- **[Windows（x64）](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-Windows-x64-Setup.exe)**：运行安装程序，从「开始」菜单打开。需要 Microsoft Edge WebView2 Runtime。

## macOS 首次打开

桌面构建未经过 Apple 公证，macOS 可能显示「无法验证开发者」或「已损坏，无法打开」。确认安装包来自官方 Release，并将 PhotoStudio 放入「应用程序」。先尝试打开，再到「系统设置 → 隐私与安全性」选择「仍要打开」（如可用）。

若没有该选项且已确认安装包来源可信，可打开「终端」执行：

```sh
xattr -dr com.apple.quarantine "/Applications/PhotoStudio.app"
```

此命令仅移除指定应用的下载隔离属性，不关闭全局安全保护。若仍提示损坏，重新下载官方安装包；不要绕过明确的恶意软件警告。[Apple 官方说明](https://support.apple.com/zh-cn/102445)。

## 三维重建

macOS 可用 `brew install colmap` 安装。Windows 从 [COLMAP Releases](https://github.com/colmap/colmap/releases) 安装，并把可执行文件所在目录加入 PATH 后重启 PhotoStudio。也可用环境变量 `PRL_COLMAP` 指定可执行文件。

选择「稠密点云与闭合网格」来拟合表面。遮挡部分为估算；只有通过闭合和覆盖检查才生成 PLY 网格，否则保留点云。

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
