# 桌面构建与第三方许可

PhotoStudio 源码采用 MIT。第三方依赖及示例照片分别按各自许可分发。`scripts/build_desktop.py` 将本次环境的依赖版本、项目来源字段和安装包中的许可文件收集至应用资源 `third-party/`，同时保存实际 FFmpeg 的 `-L` 输出。该清单来自当前构建环境，不能替代逐项发布审计。

| 组件 | 许可与来源 |
|---|---|
| pywebview | BSD 3-Clause；<https://github.com/r0x0r/pywebview> |
| PyInstaller / bootloader | GPL 2.0+，附 bootloader 分发例外；<https://pyinstaller.org/en/stable/license.html> |
| rawpy / LibRaw | rawpy MIT；LibRaw 及内含组件按随附 `LICENSE.LibRaw`；<https://github.com/letmaik/rawpy> |
| OpenCV / wheel 内含组件 | Apache 2.0 及 wheel 随附第三方清单；<https://github.com/opencv/opencv-python> |
| imageio-ffmpeg | Python wrapper BSD 2-Clause；<https://github.com/imageio/imageio-ffmpeg> |
| FFmpeg 可执行文件 | 以实际构建 `-L` 为准；<https://ffmpeg.org/legal.html>，wheel 构建来源 <https://github.com/imageio/imageio-binaries> |
| Radix Themes 3.3.0、React/React DOM 19.3.1、Motion 14.7.1 | 前端处方采用的实际组件与动态运行时；MIT 及实际入包依赖许可，见 `apps/studio-web/ui/PROVENANCE.md` 和随前端发布的 `src/vendor/prescription-ui.LICENSES.txt` |
| 开放样片 | NASA Public domain、CC BY-SA 3.0 / 4.0；应用内与 `assets/examples/LICENSES.md` 展示逐张署名、来源与改动 |

以随包 `FFMPEG-BUILD.txt` 确认 FFmpeg 的实际构建和许可。公开发布含 FFmpeg 的二进制前，须随包提供适用的完整许可，以及与实际二进制和所链接库对应的完整源代码和构建配置，或采用许可证允许的其它合规方式。仅提供通用主页链接不足以满足源码义务。

当前产物是本地开发构建，未作为正式安装包发布。后续公开发行应固定依赖版本与构建环境、核对嵌套原生库和 FFmpeg 对应源码、补齐许可证文本、生成校验值，并完成平台签名、公证和设备验收。Windows WebView2 Runtime 按 Microsoft 的许可安装，应用不将其代码视为 MIT。

## 图像、重建与模型组件

| 组件 | 许可与分发记录 |
|---|---|
| Astropy | BSD-3-Clause；FITS I/O，https://github.com/astropy/astropy |
| LittleCMS / Pillow CMS | LittleCMS MIT、Pillow HPND 及随附清单；高位深 RGB ICC 转换 |
| Siril 1.4.4 | GPLv3；独立 CLI，https://siril.org/ ；发行需固定对应源码和构建说明 |
| COLMAP | BSD 及自身第三方清单；外部 CLI，https://github.com/colmap/colmap |
| Grounding DINO tiny | Apache-2.0，IDEA-Research 固定 Hugging Face revision，见 models.json |
| SAM 2.1 tiny | Apache-2.0，Meta 固定 Hugging Face revision，见 models.json |
| torch / torchvision / transformers / safetensors | 可选模型运行依赖，BSD/Apache-2.0 等各自许可；构建时收集实际 wheel 许可 |
| EDSR baseline | 布局改编自 Sanghyun Son 的 EDSR-PyTorch（MIT，2018）；固定来源、论文、官方可选权重 URL/大小/SHA 见 resolution-models.json；MIT 文本随 contracts 与桌面 third-party/ 保留；权重另行下载 |
| Restormer | 架构改编自 Syed Waqas Zamir 等作者 MIT 源码；以原生 reshape 替代 einops，保留方程与权重键；固定 commit、作者 v1.0 GoPro 权重 URL/大小/SHA 见 restoration-models.json。MIT 文本随 contracts 和桌面 third-party/ 保留，权重另行下载；未分发 RSBlur 微调权重 |
| Empa/devCam/Canopus/M42 样片 | CC BY 4.0，逐包作者、源文件/衍生哈希和修改记录见 sample-packs.json 与照片 LICENSES.md |

模型与样片资源不纳入项目代码 MIT 声明。可选模型完整依赖树由 `--model-runtime` 对应构建环境收集；实际原生二进制的嵌套许可和源码义务仍需逐项核对。
