# PhotoStudio 开放示例照片

这些是真实拍摄的独立照片，可随本项目下载和再分发。它们不属于代码的 MIT 许可。每个衍生 JPEG 和缩略图沿用下面的许可；完整来源、原图/衍生文件 SHA-256、尺寸和处理记录见 [manifest.json](manifest.json)。

| 文件（含同名 `-thumb.jpg`） | 作品与作者 | 来源与许可 |
|---|---|---|
| `portrait.jpg` | Samantha Cristoforetti，2013，Robert Markowitz / NASA | [Commons 来源](https://commons.wikimedia.org/wiki/File:Samantha_Cristoforetti_official_portrait.jpg) · Public domain / PD NASA |
| `lunar.jpg` | Buzz Aldrin on the Moon，1969，Neil A. Armstrong / NASA | [Commons 来源](https://commons.wikimedia.org/wiki/File:Aldrin_Apollo_11.jpg) · Public domain / PD NASA |
| `landscape.jpg` | Glacier Point at Sunset, Yosemite，David Iliff | [Commons 来源](https://commons.wikimedia.org/wiki/File:Glacier_Point_at_Sunset,_Yosemite_NP,_CA,_US_-_Diliff.jpg) · [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `city.jpg` | Kabukicho red gate at night, Shinjuku，Basile Morin | [Commons 来源](https://commons.wikimedia.org/wiki/File:Kabukicho_red_gate_and_colorful_neon_street_signs_at_night,_Shinjuku,_Tokyo,_Japan.jpg) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |

改动：按 EXIF 方向旋转；有 ICC 时转换至 sRGB；最长边缩至 2400px，保存 JPEG quality 90；缩略图另裁切至 640×420。未生成虚假包围曝光或连拍帧。这些样片可用于局部对比度、细节与前后比较；不作为 HDR、多帧降噪、焦点堆栈或三维重建的实拍序列。

再分发 CC BY-SA 素材时保留作者、来源、许可链接与改动说明；其衍生照片继续使用对应的 ShareAlike 许可。NASA 图片的版权状态与使用说明见 [NASA Images and Media](https://www.nasa.gov/nasa-brand-center/images-and-media/)。图片中人物的肖像、标识和机构名称不意味着对本项目或后续用途的背书。照片的开放版权不授予这些独立权利。

获取与检查命令：`python scripts/fetch_example_assets.py`。原图下载到系统临时目录，工作台运行时不请求第三方图片服务。当前 Pillow 编码器版本可能影响重新生成 JPEG 的字节，原图哈希和已提交分发文件的哈希分别记录。

## 序列样片缩略图

以下 JPEG 缩略图按原照片或真实计算结果裁切、缩小，沿用 CC BY 4.0。完整序列独立于源码，版本、原文件 SHA-256、顺序、角色、改动及许可见 [`sample-packs.json`](../../../../packages/contracts/sample-packs.json)。

| 文件 | 作者 | 来源和改动 |
|---|---|---|
| `devcam-shelf-thumb.jpg` | Adrian Haarbach | [devCam](https://zenodo.org/records/438196)，原尺寸 JPEG 焦点序列；预览缩小裁切 |
| `empa-museum-thumb.jpg` | Zolliker Peter; Sprow Iris | [Empa HDR](https://zenodo.org/records/7861544)，NEF 包围曝光；相机白平衡解码后缩小裁切 |
| `canopus-stars-thumb.jpg` | Fabrizio Melandri / IAU OAE | [The Culmination of Canopus](https://zenodo.org/records/7425676)，真实延时视频；H.264 解码帧缩小裁切 |
| `m42-calibration-thumb.jpg` | Sayan Biswas; Ankit Nandi; Aranya Rayed; Bidwattar Kar; Parama Dey; Angshurpita Ganguly; Prasenjit Paul; Nilesh Mazumder | [M42 数据](https://zenodo.org/records/21272870)，原尺寸 FITS 子集；Siril 1.4.4 校准、堆栈、显示拉伸后缩小裁切 |

视频提取帧保留视频尺寸，但存在有损压缩及拍摄间隔，不能替代 RAW 连续曝光的画质基准。M42 练习组是数据子集，完整数据使用源页面的原始归档。


## 新增序列（2026-10-24）

| 缩略图 | 作者 | 来源 / 许可 | 修改 |
|---|---|---|---|
| `mobile-orion-thumb.jpg` | Parmar, Shantanusinh | [MobilTelesco](https://zenodo.org/records/16993328) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 连续 50 张 DNG 的实际线性星轨结果，缩小裁切 |
| `eso-milkyway-thumb.jpg` | ESO | [Southern Milky Way band](https://www.eso.org/public/videos/skytimelapse/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 原视频第 90–164 帧，提取帧缩小裁切 |
| `eso-twilight-thumb.jpg` | ESO/S. Guisard (www.eso.org/~sguisard) | [Zodiacal light timelapse](https://www.eso.org/public/videos/zodiacallighttimelapse/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 第 135–349 帧隔帧提取，预览缩小裁切 |
| `devcam-balcony-thumb.jpg` | Adrian Haarbach | [devCam](https://zenodo.org/records/438196) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 19 张 JPEG 实际景深合成，缩小裁切 |
| `empa-sunset-thumb.jpg` | Zolliker Peter; Sprow Iris | [Empa HDR](https://zenodo.org/records/7861544) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 8 张 NEF 实际曝光融合，缩小裁切 |

ESO 授权依据：[copyright](https://www.eso.org/public/copyright/)。源视频包含有损压缩，提取帧沿用原尺寸。RAW 星轨另有独立 DNG 序列。日落示例选取原组 DSC_0133–0140，排除严重过曝的 DSC_0141；完整原组仍可从来源下载。各文件哈希、原始归档路径及顺序见版本化样片契约。

## 宣传片新增序列

| 缩略图 | 作者 | 来源 / 许可 | 修改 |
|---|---|---|---|
| `armazones-trails-thumb.jpg` | ESO/S. Brunier | [Armazones night sky](https://www.eso.org/public/videos/eso1018c/) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 1280×720 视频第 135–449 帧，连续 315 张 JPEG；实际星轨结果缩小裁切；原摄影间隔未公开 |
| `lily-focus-thumb.jpg` | hindesite | [Lily focus stacking](https://commons.wikimedia.org/wiki/File:Hindesite_-_Lily_-_Focus_Stacking_(by).ogv) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) | 仅提取原始焦点照片段，16 张；裁去边栏与编号，保留 960×580；缩略图取 PhotoStudio 实际合成 |
| `new-mexico-clouds-thumb.jpg` | John Fowler | [Cloud timelapse in New Mexico](https://commons.wikimedia.org/wiki/File:Cloud_timelapse_in_New_Mexico.webm) · [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | 10–55 秒每 15 个视频帧取一帧，72 张 1920×1080 JPEG；缩略图缩小裁切；原拍摄间隔 5 秒 |

三个序列均保留视频压缩来源记录。逐文件哈希、源视频哈希、提帧规则与体积见版本化样片契约。
