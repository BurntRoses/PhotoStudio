# 本地开发、Mac 验收与常见问题

## 首次配置（推荐 Python 3.12）

```bash
git clone git@github.com:BurntRoses/PhotoStudio.git
cd PhotoStudio
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e './apps/engine[dev,raw]'
python scripts/doctor.py
./scripts/dev.sh
```

也可使用 HTTPS 地址 `https://github.com/BurntRoses/PhotoStudio.git` 克隆。macOS 用户可双击 `启动 PhotoStudio.command`，启动器会选择兼容 Python 并创建 `.venv`。首次安装依赖需要联网。

启动地址为 `http://127.0.0.1:8765`。工作目录默认 `~/Pictures/PhotoRecipeLab`，可通过 `export PRL_WORKSPACE=/你的/本地/目录` 设置。照片、缓存和完整日志保存在本机工作空间。

## 开发质量门槛

```bash
PYTHONPATH=apps/engine python -m pytest -q apps/engine/tests tests
python scripts/export_contracts.py --check
for file in apps/studio-web/src/*.js; do node --check "$file"; done
node --test tests/*.test.mjs
```

修改 `parameters.py` 后执行 `python scripts/export_contracts.py`，检查 Git diff，再运行 `--check`。浏览器脚本使用真实 HTTP 服务和隔离的 `PRL_WORKSPACE`，需要 Node.js 与 Playwright（通过 `NODE_PATH` 指向已有安装）；不向仓库写入照片或截图。

pytest 未指定 `PRL_WORKSPACE` 时自动创建并清理临时引擎工作区，临时样片目录默认不保留。显式指定的工作区由调用者管理。浏览器验收也应使用 `mktemp -d` 创建临时根目录，停止验收服务后删除整个临时根目录；仅提交简短的脱敏结果，不长期积累样片副本、截图、构建和完整日志。

```bash
node scripts/workbench_smoke.cjs http://127.0.0.1:8765 /仓库外/验收目录 /样片/01.tiff /样片/02.tiff
node scripts/workbench_controls_smoke.cjs http://127.0.0.1:8765 /仓库外/控件验收
node scripts/workbench_structure_smoke.cjs http://127.0.0.1:8765 /仓库外/结构验收 /生成素材/fixture.png
node scripts/workbench_media_smoke.cjs http://127.0.0.1:8765 /仓库外/媒体验收 /样片/01.tiff
node scripts/workbench_cancel_smoke.cjs http://127.0.0.1:8765 /仓库外/取消验收 /样片/01.NEF
node scripts/workbench_scale_smoke.cjs http://127.0.0.1:8765 /仓库外/规模验收 /样片/01.tiff
```

`workspace_smoke.cjs` 为新工作台验收的兼容入口。三个旧 `browser_*.py` 入口转发到当前 HTTP 验收脚本，需要传入 `--output-dir`，精度/视觉入口还需 `--input` 至少两张照片。历史离线 mock 可以从提交 `5419934` 重现。

## Safari 自动化验收

安装浏览器测试依赖，在 Safari「设置 → 开发者」启用「允许远程自动化」。保持引擎服务运行，在另一个终端启动 Apple 驱动：

```bash
python -m pip install -e './apps/engine[dev,raw,browser]'
/usr/bin/safaridriver --port 4444
```

使用同一张已确认线性 RGB uint16 TIFF 的三个不同文件副本，产物目录放在仓库之外：

```bash
PYTHONPATH=apps/engine python scripts/safari_smoke.py \
  --input "$HOME/Pictures/PhotoStudio-QA/identity/frame_01.tiff" \
          "$HOME/Pictures/PhotoStudio-QA/identity/frame_02.tiff" \
          "$HOME/Pictures/PhotoStudio-QA/identity/frame_03.tiff" \
  --tiff-linear --identity \
  --output-dir "$HOME/Pictures/PhotoStudio-QA/results/safari-tiff"
```

NEF 使用两个同图副本，省略 `--tiff-linear`；`--identity` 会比较独立 rawpy 解码与导出像素。脚本验证缩略图、参数、暗浅主题、处理、对比、下载哈希、uint16 回读，保存本机截图与 JSON。`--reopen` 扩展验证刷新后的指定历史结果重开；`--keyboard` 使用 Command+Enter 启动。窗口尺寸请求和实际 viewport 分别记录，若驱动未缩小窗口则 `narrow_tested=false`，不能算窄屏通过。

测试期间保持自动化窗口可用。若驱动报 `already paired with another WebDriver session` 或请求超时，先结束当前验收，保存 Safari 工作并重启浏览器，再重新运行。

Safari 可加 `--media` 验证视频播放、360° 和配准副本采用。视频验证需主动播放，不以预加载状态为准。

## RAW 现场验收

准备有来源和使用许可的 Nikon NEF 样片验证解码；完整序列合成使用同一机位、相近曝光的 5–12 张照片。原片与完整结果 JSON 保存在本机。

```bash
PYTHONPATH=apps/engine python scripts/mac_acceptance.py   --input-dir "$HOME/Pictures/NEF-test"   --strict --report "$HOME/Downloads/PhotoStudio_Mac_Acceptance.json"
```

脚本检查源文件哈希、16 位产物回读和输出校验清单。色彩、镜头校正和显示效果使用各自的参考基准验证，详见[验收矩阵](../quality/ACCEPTANCE_MATRIX.md)。

## 故障排查

| 表现 | 首先确认 |
|---|---|
| Python 包无法安装 | `.venv` 是否 ARM64、Python 是否 3.11–3.14、`rawpy`/OpenCV 是否有兼容 wheel |
| 浏览器打不开 | 服务是否绑定 127.0.0.1:8765、端口占用和启动日志 |
| RAW 解码失败 | rawpy 已安装、素材确是可解析 RAW、损坏/不支持机型与错误日志 |
| 16 位 TIFF 被拒绝 | 原图是否真实 uint16 RGB、是否携带 ICC、线性光语义是否经人工确认 |
| 内存/磁盘不足 | 原片总像素、缓存容量、临时目录可用磁盘、CPU profile 与输出尺寸 |
| COLMAP 报错 | CLI 是否安装、CPU 参数版本、重建实际注册率与重投影误差 |
| 结果看似异常 | 验证 EXIF 旋转、帧顺序、曝光、背景运动、是否曾二次配准或被隐式缩图 |

临时缓存通过 Studio 的缓存管理入口清理；处理任务结束后执行清理，保留上传素材和成品。
