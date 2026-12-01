"""Concise, product-style workflow catalog."""
from .operations import WORKFLOWS

DATA = {
    'super_resolution': dict(category='增强',title='EDSR 超分辨率放大',subtitle='学习型 2× / 4× 重建与插值对照',icon='deblur',tag='照片 · 放大',shots='1 张',tips=['先完成降噪、合成与影调，再放大成片。','默认 2×、模型混合 90%；放大倍率基于输入边长限制后的照片。','并排检查插值对照、文字和重复纹理，按需提高或降低模型混合比例。'],check=['已安装 torch 与对应倍率权重','输出最多 100 MP','模型重建细节需人工核对'],search='super resolution EDSR upscale detail'),
    'astro_stack':dict(category='天文',title='天文校准与星点堆栈',subtitle='银河配准、地景分离与深空校准',icon='astro',tag='银河 · 深空',shots='3 张以上',tips=['银河使用同曝光星空序列，选择天空范围。','深空导入亮场、暗场、平场和偏置场或暗平场。','检查相机、曝光、增益、温度和 Bayer 排列。'],check=['可靠星点不少于 12 个','校准组与亮场匹配','深空需要 Siril 1.4.4'],search='milky way deep sky calibration'),
    'develop': dict(category='增强', title='照片调整', subtitle='影调、色彩、曲线与局部调整', icon='exposure', tag='照片 · 精修', shots='1 张', tips=['选择一张 RAW、TIFF 或普通照片。','先调整曝光与白平衡，再检查高光和阴影。','使用曲线与蒙版微调局部层次。'], check=['照片可正常解码','核对输入色彩配置','保留所需亮部层次'], search='photo editing exposure'),
    'hdr_fusion': dict(category='曝光', title='包围曝光融合', subtitle='保留高光与暗部层次', icon='hdr', tag='风光 · 建筑', shots='3–5 张', tips=['机位固定，开启曝光包围。','光圈、对焦与 ISO 保持不变。','建议拍摄 −2 / 0 / +2 EV，避免画面内主体明显移动。'], check=['同一构图', '曝光存在差异', '至少一张保留高光与阴影细节'], search='exposure bracketing landscape'),
    'focus': dict(category='堆栈', title='焦点堆栈', subtitle='扩展景深，获得完整清晰面', icon='focus', tag='微距 · 产品', shots='8–30 张', tips=['三脚架固定机位，使用手动曝光。','从最近焦点逐步移动到最远焦点。','相邻焦平面保持轻微重叠，主体不要移动。'], check=['焦点覆盖完整主体', '构图一致', '光线稳定'], search='macro focus stacking'),
    'moon': dict(category='天文', title='月面帧筛选堆栈', subtitle='多帧筛选与配准，提升月面细节', icon='moon', tag='长焦 · 月亮', shots='20–200 张', tips=['使用长焦或望远镜，精准手动对焦。','短快门连续拍摄，避免月面高光过曝。','让月面始终处于相近大小与位置。'], check=['月面不过曝', '月亮大小相近', '至少 4 张清晰可用'], search='moon crater astrophotography'),
    'median': dict(category='时间', title='中位数背景恢复', subtitle='从人流序列中恢复稳定背景', icon='median', tag='街景 · 建筑', shots='5–20 张', tips=['固定机位与构图。','让遮挡主体的人或车在不同位置出现。','曝光尽量一致。'], check=['背景固定', '遮挡位置发生变化', '关键主体没有被长期遮挡'], search='empty city square architecture'),
    'average': dict(category='时间', title='时间平均合成', subtitle='模拟平滑的运动模糊', icon='average', tag='瀑布 · 海岸', shots='8–50 张', tips=['固定相机、曝光与焦点。','连续拍摄水流、云层或车流。','帧数越多，运动越平滑。'], check=['机位固定', '曝光近似一致', '画面内有持续运动主体'], search='silky waterfall long exposure'),
    'max': dict(category='时间', title='亮值轨迹合成', subtitle='保留最亮轨迹，适合星轨与车轨', icon='max', tag='夜景 · 星空', shots='20–200 张', tips=['三脚架固定机位，连续拍摄。','曝光固定，减少帧间空档。','星轨尽量避开严重光污染与月光干扰。'], check=['机位稳定', '每帧不过曝', '保留完整时间顺序'], search='star trails long exposure night sky'),
    'panorama': dict(category='几何', title='全景拼接', subtitle='自动匹配重叠视野并融合', icon='panorama', tag='风光 · 建筑', shots='3–12 张', tips=['锁定曝光、白平衡与焦距。','缓慢转动，相邻照片重叠 30%–50%。','尽量避免近物视差过强。'], check=['相邻画面重叠充足', '存在可匹配纹理', '无大面积运动主体'], search='panorama mountain landscape'),
    'timeslice': dict(category='时间', title='时间切片', subtitle='在一张图中组合多个时刻', icon='timeslice', tag='日落 · 城市', shots='6–30 张', tips=['固定机位覆盖不同时段。','保持同一焦距和构图。','每隔数分钟拍摄一张。'], check=['机位一致', '拍摄时间覆盖足够长', '按时间先后排序'], search='timeslice sunset city photo'),
    'timelapse': dict(category='时间', title='延时序列视频', subtitle='将时间变化压缩为视频', icon='timelapse', tag='云海 · 日落', shots='至少 24 张', tips=['固定机位并使用稳定的间隔拍摄。','尽量锁定曝光与白平衡。','拍摄张数越多，输出视频越长。'], check=['图像顺序正确', '尺寸一致', '拍摄间隔相对均匀'], search='timelapse clouds sky photography'),
    'spin360': dict(category='几何', title='360° 物体序列', subtitle='按角度浏览同一物体', icon='spin', tag='手作 · 商品', shots='24–72 张', tips=['主体居中，背景和光线保持一致。','水平绕物体一圈，按等角度拍摄。','按拍摄角度顺序导入。'], check=['覆盖完整一周', '角度均匀', '主体大小基本一致'], search='product photography turntable'),
    'denoise': dict(category='堆栈', title='鲁棒多帧降噪', subtitle='对齐后剔除异常值并平均', icon='denoise', tag='夜景 · 静态场景', shots='8–30 张', tips=['锁定机位、焦点和曝光。','连续拍摄同一静止主体。','尽量避免画面中出现大幅运动。'], check=['构图高度相似','至少 3 张','主体稳定且未过曝'], search='night photography multiple exposure noise reduction'),
    'frame_select': dict(category='分析', title='帧质量评估', subtitle='清晰度排序、筛帧与批量导出', icon='frame', tag='天文 · 连拍', shots='10–100 张', tips=['连续拍摄同一主体。','保持对焦和焦距稳定。','允许细微抖动，但应避免大幅构图变化。'], check=['序列包含不同清晰度帧','主体基本一致','至少 2 张'], search='lucky imaging lunar photo frames'),
    'min': dict(category='时间', title='暗值序列合成', subtitle='保留较暗像素，分析亮部扰动', icon='min', tag='序列 · 分析', shots='4–30 张', tips=['固定机位连续拍摄。','尽量保持曝光一致。','适用于亮部短暂干扰的统计合成。'], check=['相同画面','曝光稳定','动态亮部会影响结果'], search='long exposure photography fixed camera'),
    'motion_trail': dict(category='时间', title='运动轨迹分离', subtitle='背景中位数与运动差分', icon='motion', tag='运动 · 创意', shots='6–25 张', tips=['相机固定并锁定曝光。','让运动主体经过不同的位置。','主体与背景最好有明显颜色或明暗差异。'], check=['静态背景','前景发生位置变化','运动主体可见'], search='sequence photography moving person multiple exposure'),
    'gradient_blend': dict(category='时间', title='时间渐变融合', subtitle='沿画面方向平滑切换时刻', icon='gradient', tag='城市 · 日落', shots='6–20 张', tips=['固定机位记录光照变化。','连续时间节点均匀分布。','白平衡尽量固定。'], check=['画面基本一致','时序准确','时间跨度充分'], search='time blend photography sunset skyline'),
    'deflicker': dict(category='时间', title='延时去闪烁', subtitle='相邻帧亮度曲线平滑', icon='deflicker', tag='延时 · 日夜', shots='24 张以上', tips=['使用固定间隔拍摄。','避免快门和光圈的频繁突变。','画面中大面积主体尽量稳定。'], check=['完整时间序列','曝光变化相对连续','至少 4 帧'], search='timelapse photography night sunset'),
    'clahe': dict(category='增强', title='局部对比度增强', subtitle='亮度通道的自适应局部增强', icon='clahe', tag='风景 · 细节', shots='1 张', tips=['准备曝光正常的照片。','保留 RAW 原片用于更高质量后期。','高感噪声较多的照片建议降低增强强度。'], check=['图像可正常解码','避免严重过曝','高感照片注意噪声'], search='landscape enhanced local contrast photography'),
    'astro_stretch': dict(category='天文', title='天文非线性拉伸', subtitle='通过反双曲正弦映射显示暗部', icon='astro', tag='星空 · 天文', shots='1 张', tips=['准备已校正或基本正确的暗背景图像。','避免过曝与严重色偏。','深空拍摄建议先做天文专业校准。'], check=['输入图像非纯黑','尽量保留星点细节','建议先完成暗场与平场校准'], search='deep sky astrophotography nebula'),
    'channel_align': dict(category='天文', title='RGB 通道配准', subtitle='按平移估计修正颜色通道错位', icon='rgb', tag='天文 · 色差', shots='1 张', tips=['准备存在彩色边缘错位的天文照片。','图像中需有可识别星点纹理。','先完成基础去噪与正确曝光。'], check=['星点或纹理可匹配','错位幅度有限','只校正平移'], search='astrophotography color channel alignment stars'),
    'photo_cull': dict(category='分析', title='自动选片', subtitle='清晰度、曝光及近重复帧综合筛选', icon='cull', tag='人像 · 旅行 · 连拍', shots='2–500 张', tips=['导入同一场景或多组照片。','先查看评分与重复帧分组。','结合表情和构图确定保留照片。'], check=['至少 2 张可读照片','逐组比较表情和构图','按评分表核对最终保留照片'], search='portrait photography burst sequence'),
    'deblur': dict(category='增强', title='轻度模糊补偿', subtitle='保守增强、指定PSF或可选盲去模糊', icon='deblur', tag='街拍 · 手持', shots='1 张', tips=['优先选择轻微模糊的照片。','先尝试保守增强；Restormer 需单独安装模型并检查原尺寸候选。','仅在拖影方向明确时使用实验性运动反卷积。'], check=['无法找回严重失焦丢失的信息','模型可能改变细节与颜色，分块注意力是近似','与原片并排检查边缘伪影'], search='motion blur Restormer portrait street photography'),
    'precision_average': dict(category='增强', title='16 位线性光序列平均', subtitle='RAW / 线性 TIFF 合成与 16 位导出', icon='average', tag='RAW · TIFF 16bit', shots='2–200 张', tips=['尽量用三脚架拍摄，轻微手持偏移可选有质量门槛的平移配准。','RAW 将以相机白平衡、16 位线性数据解码。','TIFF 必须确认是未嵌 ICC 的线性 sRGB 数据。'], check=['只支持 RAW 或无 ICC 的 16 位线性 TIFF','按需开启平移配准，使用静态主体','输出为未标记 transfer 的线性 TIFF，另有显示用 JPEG'], search='RAW linear 16bit averaging photography'),
    'colmap3d': dict(category='三维', title='自动三维重建', subtitle='估计相机位姿并恢复稀疏点云', icon='3d', tag='雕塑 · 场景', shots='40–150 张', tips=['围绕静止主体在低、中、高多圈拍摄。','相邻照片保持约 70% 重叠。','尽量拍摄有纹理、不反光、不透明的表面。'], check=['视角包含相机平移', '重叠充分', '已安装 COLMAP'], search='photogrammetry stone sculpture'),
}


# Shared capabilities for the inspector: never register perspective-changing scenes
# or unrelated subjects as if they were the same camera viewpoint.
from .processing_policy import REVIEW_METHODS, DEFAULT_REGISTRATION, processing_plan
NO_SEQUENCE_ALIGNMENT = set(WORKFLOWS) - REVIEW_METHODS


def get_catalog():
    return [{
        'id': key, 'min': val['min'], 'label': val['label'],
        'supports_registration': key not in NO_SEQUENCE_ALIGNMENT and val['min'] > 1,
        'single_frame': val['min'] == 1,
        'default_registration': key in DEFAULT_REGISTRATION,
        'supports_size_matching': key in REVIEW_METHODS or key == 'max',
        'preparation': processing_plan(key),
        **DATA[key],
    } for key, val in WORKFLOWS.items()]

