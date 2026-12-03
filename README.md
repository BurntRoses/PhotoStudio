# <img src="apps/studio-web/assets/icon-64.png" width="32" height="32" alt=""> PhotoStudio

**让同一场景的多张原片，共同完成一张作品。**

PhotoStudio 是一款本地摄影处理工作台，面向多张照片的对齐、堆栈、曝光融合、全景拼接和多视角重建。每一步都可以审阅结果、确认裁切范围、比较原片与成片，最终导出独立文件，保留原始素材。

## 下载与运行

**[在线 Intro](https://burntroses.github.io/PhotoStudio/)** · **[浏览器工作台](https://burntroses.github.io/PhotoStudio/photo.html)** · **[下载桌面版](https://github.com/BurntRoses/PhotoStudio/releases/latest)** · [English](README.en.md)

[macOS · Apple 芯片](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-macOS-arm64.dmg) · [Windows · x64](https://github.com/BurntRoses/PhotoStudio/releases/latest/download/PhotoStudio-Windows-x64-Setup.exe) · [离线 HTML](https://burntroses.github.io/PhotoStudio/PhotoStudio-Browser.html) · [安装指南](docs/operations/DESKTOP.md)

| 版本 | 适用场景 |
| --- | --- |
| 浏览器版 | 单张照片调整、平均堆栈、星轨、原片对比与原尺寸导出；提供离线 HTML。 |
| 桌面版 | RAW、16 位 TIFF、自动对齐、焦点堆栈、全景与三维重建；三维重建依赖 COLMAP，安装见桌面指南。 |

## 特色功能

- **多原片合成**：根据拍摄目的选择焦点堆栈、包围曝光融合、平均堆栈或星轨等处理方式。
- **可审阅处理流程**：逐步确认对齐、共同裁切与合成结果，避免在导出后才发现边缘或主体错位。
- **原片与成片对照**：通过分屏比较检查细节和处理效果，导出新文件而不覆盖原始照片。
- **多视角重建**：从不同视角的照片生成三维结果；闭合网格仅在通过覆盖和闭合检查时输出，否则保留点云。

## 操作示例

![PhotoStudio 桌面版的分屏对比：上方是戒指原片，下方是六张照片堆栈后的成品](docs/images/focus-stack.webp)

**试一下图中的戒指。** 导入[六张对焦位置不同的照片](https://github.com/cmcguinness/focusstack/tree/4159421da9503b6a75de1cc4003e6b9ebd3e5ee8/Input)，选择「焦点堆栈」。确认对齐和共同裁切范围，再合成。拖动对比分界线，看看前排宝石和后方戒圈的细节。

## 典型拍摄场景

- **微距和产品照**：把不同焦点的照片叠起来，让花蕊、珠宝或小物件从前到后都看得清。
- **日出和逆光风光**：融合包围曝光，同时保留亮天空和暗前景的细节。
- **星空和月面**：把固定机位的夜空连拍叠成星轨，或堆栈多张月面照片来降低噪点。
- **大场景和多角度拍摄**：拼接全景、制作 360° 序列，或从多视角照片重建三维模型。

[开发文档](docs/README.md) · [MIT 许可](LICENSE) · [第三方许可](docs/operations/DESKTOP_THIRD_PARTY.md)

戒指样片：Charles McGuinness（[Apache-2.0](apps/studio-web/intro/LICENSES/focusstack-Apache-2.0.txt)），经缩放、对齐、裁切和堆栈。

## macOS 首次打开

桌面版目前未经过 Apple 公证，首次打开时可能遇到「无法验证开发者」或「已损坏，无法打开」等安全提示。请先确认安装包来自本项目官方 Release。PhotoStudio 的源码公开，摄影处理在本机完成。

将应用拖入「应用程序」后，尝试打开一次，在「系统设置 → 隐私与安全性」中选择「仍要打开」（如该选项可用）。如果没有此选项且已确认下载来源可信，可在终端执行：

```sh
xattr -dr com.apple.quarantine "/Applications/PhotoStudio.app"
```

该命令仅移除指定应用的下载隔离属性，不关闭全局安全保护。若仍提示损坏，请重新下载；明确检测到恶意软件时不要绕过提示。[Apple 官方说明](https://support.apple.com/zh-cn/102445)。
