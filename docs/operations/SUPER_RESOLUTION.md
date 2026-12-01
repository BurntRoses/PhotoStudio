# 超分辨率处理

`super_resolution` 对单张成片执行 EDSR baseline 2× / 4× 推理，适合已对焦、已降噪照片的放大。默认 2×、模型混合比例 0.90，保留 Lanczos 对照供检查；0.90 是对高反差边缘振铃更稳妥的默认值，1.0 可使用完整模型结果。网络采用 L1 重建目标，无 GAN；来源、论文、官方权重地址、大小和完整 SHA-256 见 `packages/contracts/resolution-models.json`，MIT 文本随源码与桌面资源保留。

`--ensemble x8` 对八个翻转或转置方向的结果逐块求平均。默认 `single`，避免八次推理的耗时。

默认关闭输入降噪。`--denoise 2 --denoise-method bilateral` 使用 RGB 双边滤波，`nlm16` 使用 16 位 RGB 非局部均值。先用 `--stage prepare` 检查原尺寸前后对照，再决定放大范围。

## 安装与执行

在项目根目录的虚拟环境中执行。安装和处理使用相同的 `PRL_WORKSPACE`，权重位于其 `private/resolution-models/`；开发环境可用 `PRL_SR_MODEL_ROOT` 指定已安装权重目录。两个模型合计约 11 MiB，分别按需下载，不随应用打包。

```bash
python -m pip install -e './apps/engine[resolution,raw]'
python scripts/super_resolution.py install --scale 2
python scripts/super_resolution.py install --scale 4
python scripts/super_resolution.py models
python scripts/super_resolution.py run photo.tiff --output /tmp/photo-sr --scale 2 --max-edge 0
python scripts/super_resolution.py run photo.tiff --output /tmp/photo-sr-review --scale 2 --max-edge 0 --ensemble x8 --stage preview
```

`--output` 要求新建或空目录，原片只读。`--max-edge` 限制**放大前**的输入，默认 3200；0 保留原尺寸。`--tile 128` 降低内存；192 为默认，256 增大计算块。`--backend auto` 优先 CUDA / Apple GPU，再用 CPU；执行模型时，显式指定不支持的设备会报错。`--strength 0.75` 混入 25% Lanczos；0 完全跳过 torch、权重和模型计算，仅生成插值对照，报告明确标为插值并使用 OpenCV CPU。无 ICC 的线性 TIFF（如线性平均输出）使用 `--input-encoding linear`；嵌入 ICC 优先，RAW 使用相机白平衡及 16 位线性解码。未校准/拉伸的 FITS 会拒绝处理。

输出 `super_resolution.tiff`（16 位、sRGB ICC）、`super_resolution.png`、同尺寸 `interpolation.png`、4 倍增益 `model_difference.png`、`resolution_report.json` 与工作流清单。报告记录原尺寸/实际输入/输出尺寸、原片哈希、解码、权重、后端、分块、耗时、截断比例和相对插值变化。16 位容器保留计算精度，原始 8 位照片仍标记为 8 位来源。

## API 与分步处理

已有 `/api/run` 队列接受：

```json
{
  "method": "super_resolution",
  "batch_id": "已导入的单张照片批次",
  "max_edge": 0,
  "parameters": {
    "sr_scale": "2",
    "sr_strength": 0.9,
    "sr_tile": "192",
    "sr_backend": "auto",
    "sr_input_encoding": "srgb"
  }
}
```

`GET /api/resolution/models` 查询运行时与逐模型完整校验状态；处理时不下载、不静默回退。`POST /api/algorithm-examples/super_resolution/import` 导入已安装的真实百合单帧配方，然后按通常的检查、运行、取作业结果流程执行。

参数`sr_stage=preview`可先检查同尺寸候选、插值和差异图；`sr_ensemble=x8`启用方向集成。预览保留`resolution_pixels/`内未混合、未截断的float32候选及文件SHA收据，比直接渲染多约24字节/输出像素存储。运行前检查磁盘预算。随后调用：

```text
POST /api/jobs/{预览job_id}/resolution-export
{}
```

空对象确认相同TIFF/PNG字节；也可传`{"strength":0.75,"rect":[8,12,1500,1000]}`，从冻结浮点重新混合并整数裁切。坐标基于**放大后的完整输出**，每值必须是整数，区域必须在画面内；原始解码、配准和模型均不重算，输出仍为16位sRGB TIFF。返回排队子任务，按普通job查询/下载/取消/重试。零强度预览只存插值，不能确认提高模型强度；需重新运行模型。主页面尚无专属确认按钮，API与引擎函数可执行这些步骤。

多帧照片先沿已有确认 API 完成“配准预览→确认→裁切预览→确认→合成”，再将成片作为单张输入放大。超分辨率阶段不改变几何。可通过引擎/CLI 接续；页面仅同步必要目录、图标及参数翻译，未开展新页面或确认控件设计。

模型执行前可在`/api/run`传`sr_stage=prepare`、`sr_denoise=2`、`sr_denoise_method=bilateral`。准备阶段没有torch/权重依赖，输出`resolution_input_preparation`收据及原尺寸检查图，尚未生成放大成片。检查后调用：

```text
POST /api/jobs/{输入准备job}/resolution-infer
{"rect":[100,80,640,480],"parameters":{"sr_scale":"2","sr_backend":"auto"}}
```

此处`rect`为**放大前已准备输入**的整数像素坐标；不传表示完整输入。只允许覆写倍率、模型混合、分块、后端和集成，已检查的降噪/编码不能在确认时更改。队列保留ROI四周真实40px上下文，推理后舍去上下文，减少实际模型区域且避免裁切边缘伪影。输出为普通SR候选，再调用其`resolution-export`完成第二次确认；后一个端点的裁切仍使用**放大后**坐标。两个步骤均可从持久化任务重载和重试，不重新解码原片或重复前置滤波。完整输入的解码/准备/I/O仍有成本，ROI不改变100MP模型输出与内存上限。

浮点颜色贯穿解码、sRGB 模型输入与导出。分块包含 40 个输入像素的真实上下文，边缘向内移动窗口，裁去上下文，仅写核心；不靠羽化掩盖接缝。固定窗口尺寸避免原生卷积为不同尺寸累积工作区。CPU 的 3×3 卷积再以 128 行条带执行，限制 4× 尾层的临时矩阵，同时保留卷积实际边界。每块检查取消；输出最多 100 MP，并在推理前检查预计内存。单次原生解码、卷积或写入期间，取消在下一个检查点生效。

## 验证（2026-10-29）

M4 / 24 GB / macOS 26.6.2 / Python 3.12.15 / torch 2.9.0。真实百合（CC BY 3.0）与 Empa 博物馆 NEF（CC BY 4.0）；来源和逐文件哈希沿用固定样片包。两个官方权重均已实际下载、校验并执行。

`scripts/benchmark_resolution_quality.py` 对两张照片取原生裁切，以浮点、抗混叠 bicubic 降采样，比较重建与参考。PSNR 使用 RGB、0–1 峰值，排除 4×倍率像素边界。这是已知退化基准，不能代替真实相机低/高分辨率配对。

| 参考 / 倍率 | Bicubic PSNR | Lanczos PSNR | EDSR PSNR | 相对 Lanczos |
|---|---:|---:|---:|---:|
| 百合 / 2× | 46.642 | 47.535 | 48.843 | +1.308 dB |
| 百合 / 4× | 42.460 | 43.108 | 45.136 | +2.027 dB |
| 博物馆 NEF / 2× | 43.896 | 44.297 | 45.339 | +1.042 dB |
| 博物馆 NEF / 4× | 38.753 | 38.911 | 39.684 | +0.773 dB |

CPU 与 MPS 的 PSNR 一致到约 0.00001 dB。已目视检查：雌蕊及雕刻纹理更接近参考；4× 仍丢失部分细纹。直接实拍放大亦已执行，包括 NEF→3200×2148 的 TIFF 导出，以及百合 API 导入/检查/4× 推理/全部输出下载，原片哈希未变。

CPU 专项对同一 480×290 输入、2× / core192、4 线程在独立进程比较：可变上下文峰值 2053.5 MiB，固定上下文 1301.7 MiB（−36.6%）；耗时 1.287→2.546s。固定上下文 core128 为 863.1 MiB / 2.812s。以多算边缘上下文换取较低、稳定的工作区；耗时不是多轮统计。进程 RSS 不等同于所有 GPU 驱动分配。

进一步发现 4× 尾层仍占用较大 CPU 卷积临时空间，加入条带卷积后，同一完整四组基准峰值从 5271.0 降到 1940.2 MiB（−63.2%），CPU PSNR 保持一致；对应 MPS 基准进程峰值 1129.0 MiB。CPU 条带与标准整图卷积、分块之间均有数值等价回归。

整图/分块等价、非整块尺寸、输入不变、高位深 ICC、损坏权重、取消、内存/像素上限与 API 契约通过。初次实现 395 Python/API 通过；下述增量后 396 passed / 23.51s，Node 32 passed；doctor READY、参数导出、app.js 语法、pip check 通过。CUDA、Windows 与原尺寸 24/45MP 压力本轮 NOT TESTED。

## 默认画质与零强度优化

2026-10-29 继续比较浮点输出，默认改为 90% 模型与 10% Lanczos 混合。上述四组参考的 RGB PSNR 依次为 **48.810、45.144、45.315、39.676 dB**；相对全量模型变化 −0.033～+0.008 dB，仍比 Lanczos 高 0.765～2.036 dB。脚本同时记录 0.70 / 0.80 / 0.85 / 0.90 / 1.00 的扫描，避免从 8 位预览推断最终高位深精度。

补充受控阶跃：144×96 浮点输入、两侧值 0.2/0.8，排除外边界，检查跨边缘 24 个输入像素宽的区域。2× 振铃 RMS 从 0.015327 降至 0.012926（−15.7%），4× 从 0.025553 降至 0.022307（−12.7%）；4× 最大过冲 0.203115→0.176920。混合只能减轻振铃，不能消除。此阶跃是数值边缘实验，独立于实拍素材与画质基准。

原生百合 960×580→1920×1160，在独立进程比较完整处理（含导出）：零强度 0.358s / 254.7 MiB，默认模型 2.362s / 449.9 MiB、MPS 推理 1.565s。零强度不再先执行模型再丢弃结果；回归在 torch 和权重不可用时验证输出与 Lanczos 一致。单次耗时不作为多轮性能统计，RSS 不包含全部驱动分配。

细字、面部与重复纹理需人工核对；模型细节不是新的实测像素。输出为 SDR sRGB，输入越界值与模型振铃会截断并记录比例。严重失焦应先更换清晰来源。多帧超分辨率需要直接利用原采样相位，当前不把“先配准插值、再放大”称为多帧重建。
