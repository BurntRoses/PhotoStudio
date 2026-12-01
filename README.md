# <img src="apps/studio-web/assets/icon-64.png" width="32" height="32" alt=""> PhotoStudio

PhotoStudio 是一款本地摄影工作台，适合把同一场景的多张原片合成一张。对齐、裁切和合成都可以逐步确认，导出时保留原片。

## 下载与运行

**[在线 Intro](https://burntroses.github.io/PhotoStudio/)** · **[浏览器工作台](https://burntroses.github.io/PhotoStudio/photo.html)** · **[下载桌面版](https://github.com/BurntRoses/PhotoStudio/releases/latest)** · [English](README.en.md)

[macOS · Apple 芯片](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-macOS-arm64.dmg) · [Windows · x64](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-Windows-x64-Setup.exe) · [离线 HTML](https://burntroses.github.io/PhotoStudio/PhotoStudio-Browser.html) · [安装指南](docs/operations/DESKTOP.md)

浏览器版可调照片、做平均堆栈和星轨，并按原尺寸导出。桌面版支持自动对齐、焦点堆栈、全景与三维重建。

## 操作示例

![PhotoStudio 桌面版的分屏对比：上方是戒指原片，下方是六张照片堆栈后的成品](docs/images/focus-stack.webp)

**试一下图中的戒指。** 导入[六张对焦位置不同的照片](https://github.com/cmcguinness/focusstack/tree/4159421da9503b6a75de1cc4003e6b9ebd3e5ee8/Input)，选择「焦点堆栈」。确认对齐和共同裁切范围，再合成。拖动对比分界线，看看前排宝石和后方戒圈的细节。

## 适合哪些照片？

- **微距和产品照**：把不同焦点的照片叠起来，让花蕊、珠宝或小物件从前到后都看得清。
- **日出和逆光风光**：融合包围曝光，同时保留亮天空和暗前景的细节。
- **星空和月面**：把固定机位的夜空连拍叠成星轨，或堆栈多张月面照片来降低噪点。
- **大场景和多角度拍摄**：拼接全景、制作 360° 序列，或从多视角照片重建三维模型。

[开发文档](docs/README.md) · [MIT 许可](LICENSE) · [第三方许可](docs/operations/DESKTOP_THIRD_PARTY.md)

戒指样片：Charles McGuinness（[Apache-2.0](apps/studio-web/intro/LICENSES/focusstack-Apache-2.0.txt)），经缩放、对齐、裁切和堆栈。
