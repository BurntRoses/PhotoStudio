"""Method-specific preparation shared by the API, engine and inspector."""
from __future__ import annotations

# Fixed-camera changes must not be mistaken for camera motion. Registration is
# optional there; spatial reconstruction and scene-linear workflows own geometry.
REVIEW_METHODS = frozenset({'focus', 'hdr_fusion', 'moon', 'median', 'average', 'denoise',
    'min', 'motion_trail', 'gradient_blend', 'timeslice', 'gradient_blend', 'timelapse', 'deflicker'})
DEFAULT_REGISTRATION = frozenset({'focus', 'hdr_fusion', 'moon', 'denoise'})
SINGLE_FRAME = frozenset({'develop', 'clahe', 'astro_stretch', 'channel_align', 'deblur', 'super_resolution'})
TEMPORAL_ORDER = frozenset({'timeslice', 'gradient_blend', 'timelapse', 'deflicker'})

# Input -> preparation -> algorithm -> inspection. Each mode has its own
# photographic acceptance decision, rather than a generic "ready" checklist.
_PROFILES = {
    'hdr_fusion': ('包围曝光，固定光圈和焦点', '8-bit sRGB', '多尺度曝光融合与运动区域保护', '检查鬼影掩膜、窗沿和移动主体'),
    'focus': ('覆盖主体前后焦面的序列', '8-bit sRGB', '细尺度焦点选择与多尺度融合', '对照原帧检查雌蕊等细纹理、遮挡边缘和低置信区域'),
    'moon': ('短曝光月面连拍，剔除过曝帧', '8-bit sRGB', '噪声校正筛帧、区域质量选择与局部位置修正', '检查筛帧排名、环形山、局部接缝与有效贡献'),
    'denoise': ('同曝光、同焦点的静态连拍', '8-bit sRGB', '参考姿态保护与噪声归一化融合', '检查参考姿态、移动枝叶和阴影细节'),
    'median': ('背景在半数以上时刻无遮挡', '8-bit sRGB', '时域背景估计与真实来源像素选择', '检查持续遮挡区域，按需补拍。'),
    'average': ('固定机位、同曝光的连续变化', '8-bit sRGB / linear-light accumulation', '流式线性光时间平均', '检查静态边缘和运动是否连续；保留有意的光线变化'),
    'max': ('连续固定机位星轨或车轨', '8-bit sRGB or float32 linear', '相机坐标亮值来源选择', '检查轨迹间断、热像素和亮部颜色；不对齐恒星'),
    'min': ('固定机位、曝光稳定的序列', '8-bit sRGB', '完整来源像素暗值选择', '检查暗航迹和冷像素，按需使用第二暗值'),
    'motion_trail': ('固定背景与跨帧移动主体', '8-bit sRGB / linear-light blend', '背景差分、可选参考外观筛选与轨迹叠加', '先确认几何和裁切，再检查逐帧掩膜；水纹、反射和外观相似主体需人工确认'),
    'gradient_blend': ('固定构图、按时间排列的光线变化', '8-bit sRGB / linear-light blend', '相邻时刻空间渐变', '检查过渡方向、重影和日夜亮度；通常不匹配曝光'),
    'timeslice': ('固定构图、按时间排列的序列', '8-bit sRGB', '时间分区与相邻切片羽化', '检查时间索引、切片边缘与跨边界运动主体'),
    'timelapse': ('拍摄间隔稳定的完整时间序列', '8-bit sRGB', '顺序编码 H.264 视频', '确认帧序、偶数输出边长、时长和首中末帧'),
    'deflicker': ('保留完整亮度变化的时间序列', '8-bit sRGB / linear-light correction', '稳定区域线性光测光、稳健趋势与受限曝光修正', '先检查测光框、曲线和补偿预览，再选择生成视频；保留日落趋势，弱测光帧不修正'),
    'panorama': ('相邻视角重叠充分、焦距固定', '8-bit sRGB', '重叠图与相机完整性验证、球面投影、图割接缝和多频带融合', '检查完整全景、有效区域和裁切建议，再确认裁切。'),
    'spin360': ('主体居中、按角度排序的一圈视角', '8-bit sRGB', '视角连续性检查与离线查看器', '检查漏拍、重复视角与首尾衔接。'),
    'colmap3d': ('静态主体、包含相机平移的重叠视角', '8-bit sRGB / external COLMAP', '特征匹配、相机位姿与稀疏重建', '检查注册率和重投影误差；保留各视角原始内参关系'),
    'frame_select': ('同主体但清晰度不同的连拍', '8-bit analysis; originals unchanged', '逐帧技术评分与筛帧', '选择全图、中央或自定主体区域评分。'),
    'photo_cull': ('同场景或多组原始照片', '8-bit analysis; originals unchanged', '技术评分与近重复分组', '检查分组和保留建议，表情与审美由用户决定'),
    'develop': ('单张 RAW、TIFF 或普通照片', 'float32 linear-sRGB', '曝光、色彩、曲线与局部调整', '先校正白平衡与高光，再检查原尺寸细节和色彩配置'),
    'clahe': ('单张有可用层次的照片', '8-bit sRGB', '亮度局部对比与暗部保护', '对照阴影噪声、天空块状过渡和增强混合比例'),
    'astro_stretch': ('已校准线性天文素材或显示照片', 'float32 linear or 8-bit display', '共享 RGB 端点归一化与亮度拉伸', '确认输入编码，检查黑场与亮星。'),
    'channel_align': ('单张含可匹配纹理的 RGB 分离图', '8-bit sRGB', '参考通道/稳定区域、原像素相位定位与ECC受限平移精修', '检查通道边缘、残留色边与有效区域，再确认裁切。'),
    'deblur': ('单张轻微模糊的照片', '8-bit sRGB', '有界亮度增强或指定 PSF 反卷积', '核对拖影方向与长度，检查边缘振铃。'),
    'super_resolution': ('已完成降噪、合成与影调的单张成片', 'float32 sRGB / 16-bit export', 'EDSR 2×/4× 与 Lanczos 混合', '确认所选倍率权重，100% 检查文字、面部和重复纹理'),
    'precision_average': ('同曝光 RAW 或明确线性的无 ICC 16 位 TIFF', '16-bit linear / float accumulation', '质量受控平移与有效像素稳健平均', '使用线性输入，确认配准参数。'),
    'astro_stack': ('同曝光星空或角色匹配的深空校准组', 'float32 linear / Siril calibration', '星点配准与地景分离，或 CFA 校准堆栈', '先确认天空范围或 light/dark/flat/bias 角色，再检查背景色偏'),
}


def geometry_settings(method, auto_align=None, auto_crop=None, size_match=True):
    supported = method in REVIEW_METHODS
    align = supported and (method in DEFAULT_REGISTRATION if auto_align is None else bool(auto_align))
    crop = align and (True if auto_crop is None else bool(auto_crop))
    return align, crop, bool(size_match) if supported or method == 'max' else False


def processing_plan(method, parameters=None):
    input_hint, precision, process, inspect = _PROFILES[method]
    params = parameters or {}
    if method=='focus':
        process='彩色噪声/共同结构评估 → 细层来源选择与金字塔融合'
        inspect='确认对齐与裁切后，检查细纹理和接缝。可指定局部来源帧与羽化范围。'
        if params.get('focus_stage')=='preview':process+=' → 保存来源与候选 → 等待确认'
    if method=='panorama':
        projection={'spherical':'球面','cylindrical':'圆柱','plane':'平面'}.get(params.get('pano_projection','spherical'),'球面')
        process='重叠组件补查 → 相机完整性验证 → '+projection+'投影 → 图割接缝与多频带融合'
    if method=='astro_stretch':
        process='确认线性/显示编码 → 可选背景与降噪 → 单调亮度asinh和高光曲线'
        inspect='检查亮星、背景与曲线；调整黑场时留意暗部细节。'
        if params.get('stretch_stage')=='preview':process+=' → 保存候选与曲线 → 等待确认'
    if method=='precision_average':
        process='16位线性解码 → 可选受限平移 → 共同RGB噪声自适应剔除或float64平均'
        inspect='对比候选与参考图，检查贡献图和建议裁切。'
        if params.get('precision_stage')=='preview':process+=' → 保存完整画幅，等待候选和裁切确认'
    supported = method in REVIEW_METHODS
    alignment = ('检查并确认同场景配准' if method in DEFAULT_REGISTRATION else
                 '固定机位默认不配准；有相机抖动时再检查' if supported else
                 '使用算法专属几何流程，保留原始素材')
    if method in {'timeslice','gradient_blend'}:
        process='明确帧序 → 双帧分段混合 → 原尺寸候选与精确来源计划'
        inspect='检查时间顺序、过渡位置与移动主体重影。'
        if params.get('temporal_stage')=='preview':process+=' → 等待候选确认'
    if method in {'timelapse','deflicker'}:
        process=('稳定区域测光与曝光补偿' if method=='deflicker' else '明确帧序')+' → 尺寸匹配与偶数边裁切'
        inspect='检查帧序和构图，选择帧率与统一裁切后生成视频。'
        process+=(' → 准备工作帧 → 等待视频确认' if params.get(method+'_stage')=='preview' else ' → 显式sRGB/BT.601有限范围H.264')
    if method == 'average' and params.get('average_colour') == 'srgb':
        precision, process = '8-bit sRGB', '流式传统 sRGB 像素平均'
    if method=='average':
        process='稳定区域测光 → 可选曝光匹配 → 条带时间平均与活动图'
        inspect='检查曝光曲线、运动拖影与活动图中的光线变化。'
        if params.get('average_stage')=='preview':process+=' → 等待候选确认'
    if method=='max' and params.get('trail_pipeline')=='linear':
        alignment='按固定机位合成轨迹，再确认裁切。'
        process='线性RGB来源选择 → 原始线性FITS → 共同RGB显示高光映射'
        inspect='检查来源帧、星色、热像素与轨迹间断。PNG/TIFF 用于显示，FITS 保存线性数据。'
        if params.get('trail_stage')=='preview':process+=' → 等待星轨确认'
    if method=='min':
        process='逐帧暗值秩选择 → 精确来源与秩差诊断'
        if params.get('dark_robust')=='isolated':process='原来源空间孤立检查 → 噪声阈值与时域秩差 → 局部第二暗值替换'
        inspect='检查暗部细线与替换区域，避免误删主体细节。'
        if params.get('dark_stage')=='preview':process+=' → 等待暗值确认'
    if method=='spin360':
        alignment='保留不同视角，确认时统一裁切。'
        process='检查主体与细节 → 准备工作帧 → 生成查看器'
        inspect='检查颜色、帧序、重复视角与首尾衔接，按需调整保留顺序和裁切。'
        if params.get('spin_stage')=='preview':process+=' → 等待视角确认'
    if method=='colmap3d':
        alignment='保留相机视差，按原片方向和目标尺寸准备视角。'
        process='检查相机信息与图像尺寸 → 准备视角 → 匹配特征与估计位姿'
        inspect='检查视角和细节后选片。焦距按 EXIF 初估，重建后核对注册率与重投影误差。'
        if params.get('colmap_dense')=='on':
            process+=' → 双目深度 → 纹理、左右与第三视角核对 → 多视角点云'
            inspect='核对注册视角、稀疏结构与多视角点云；在源视角中检查空洞、重影和游离点。'
        if params.get('colmap_stage')=='preview':process='准备视角与相机信息 → 等待确认'
    if method == 'hdr_fusion':
        process = ('参考曝光与彩色运动检查 → 保存准备像素，等待确认' if params.get('hdr_stage')=='preview'
                   else '按各帧曝光统一运动姿态 → Mertens 多尺度 SDR 融合')
        inspect = '检查参考帧、运动掩膜与主体边缘；高光缺失时更换参考帧并重试。'
    if method == 'denoise':
        process = '检查同曝光/噪声 → 参考姿态保护 → 分块加权降噪'
        inspect = '检查参考帧、细枝与文字。曝光不一致的帧会剔除，低贡献区域沿用参考帧。'
        if params.get('denoise_backend')=='nlm':
            process = '检查同曝光 → 选取邻近最多七帧 → 分块时空相似块 NLM'
            inspect = '检查细纹理、文字与运动边缘；强度越高，纹理越平滑。'
        if params.get('denoise_stage')=='preview':process += ' → 检查候选与诊断图，等待确认'
    if method == 'moon':
        if params.get('moon_local_align')=='off':process='噪声校正筛帧 → 复用全局几何 → 有效像素区域堆栈'
        inspect='检查筛帧排名、参考帧、局部最佳帧与有效贡献。'
        if params.get('moon_backend')=='pss':
            precision='8-bit display inputs / PSS 16-bit stack export'
            process='噪声前置筛帧 → 外部 PSS 全局与多对齐点堆栈 → 16位候选'
            inspect='PSS 会重新配准并可能裁边；检查候选构图与月面细节。'
        if params.get('moon_stage')=='preview':process+=' → 检查候选与筛帧，等待确认导出'
    if method in {'frame_select','photo_cull'}:
        alignment='保留原构图；评分前不配准或裁切'
        process='原像素局部 RGB 细节与噪声分析 → 可解释技术排名'
        if method=='photo_cull':process+=' → 组内两两相似分组，保留场景代表'
        if params.get('selection_stage')=='preview':process+=' → 手动选片 → 确认导出'
        inspect='按主体区域查看清晰度、噪声与细节评分，结合表情和构图选择保留照片。'
    if method == 'motion_trail':
        if params.get('motion_colour') == 'srgb':
            precision = '8-bit sRGB'
        if params.get('motion_stage') == 'preview':
            process = '逐帧运动掩膜与外观匹配预览；检查后确认合成'
        if params.get('motion_selection') == 'sam2':
            process = '本地 SAM2 双向连续主体分割 → 逐帧检查 → 线性光合成'
            inspect = '确认已准备裁切坐标和输入顺序；检查尺度变化、遮挡、相似主体漂移和尾流；CPU 需先安装 SAM2'
    if method == 'super_resolution' and params.get('sr_strength') == 0:
        process = 'Lanczos4 插值；跳过 torch 与权重'
    if method == 'super_resolution':
        if params.get('sr_stage') == 'prepare':
            process = '浮点输入与可选降噪 → 等待输入裁切确认 → 模型候选 → 确认导出'
        inspect = '检查输入噪声、低对比细纹与裁切，再导出候选。'
    if method == 'clahe':
        process='保边亮度基础层 → CLAHE与噪声门控 → 保色线性RGB增益'
        inspect='检查原尺寸阴影噪声、饱和颜色、渐变和处理区域。'
        if params.get('contrast_stage')=='preview':process+=' → 等待确认导出'
    if method == 'median':
        process = '原像素噪声检查 → 时域中位中心 → 共同RGB Tukey权重 → 背景候选与贡献诊断'
        if params.get('background_mode')=='medoid':process='最接近时间中位数的单帧来源像素 → 时间一致性诊断'
        if params.get('background_mode')=='median':process='传统逐通道时间中位数 → 时间一致性诊断'
        if params.get('background_stage')=='preview':process+=' → 等待确认导出'
        inspect = '确认对齐与裁切后，检查背景残留、时间差异和覆盖图。持续遮挡处需补拍或手动修正。'
    if method == 'deblur' and params.get('mode') == 'restormer':
        process = '离线 Restormer 近似分块注意力 → RGB 候选混合'
        if params.get('restoration_ensemble') == 'flip2':
            process = '离线 Restormer 双方向推理 → 还原方向并平均 → RGB 候选混合'
        inspect = '检查原尺寸颜色、文字、细纹理与分块接缝。'
        if params.get('restoration_stage') == 'preview':process += ' → 检查候选，等待确认'
        if params.get('strength') == 0:process = '原像素旁路；跳过 torch、权重与恢复'
    if method == 'astro_stack':
        process = 'Siril CFA 校准与堆栈' if params.get('astro_mode') == 'deep_sky' else '星点配准、地景分离与稳健堆栈'
        if params.get('astro_mode') == 'deep_sky':
            process='Siril CFA校准 → 两遍星点相似配准 → 实际接受/剔除名单'
            inspect = '核对配准亮场、参考帧与有效区域，选择保留亮场和裁切后堆叠。'
            if params.get('deep_sky_stage')=='preview':process+=' → 等待亮场确认'
            elif params.get('astro_denoise_strength',.65) > 0:
                process += ' → 线性背景修正 → 多尺度降噪 → 亮度拉伸'
    if method == 'astro_stretch' and params.get('astro_denoise_strength',0) > 0:
        process = '线性背景检查 → 多尺度降噪 → 共享 RGB 端点与亮度拉伸'
        inspect = '对照原始线性输入检查微弱星云、星点和背景；重复处理降噪 FITS 时将强度设为 0'
    return {'version': 1, 'review_supported': supported, 'working_precision': precision,
        'default_registration': method in DEFAULT_REGISTRATION,
        'steps': [input_hint, alignment,
                  '逐帧检查有效区域并单独确认裁切' if supported else '保留视角、位深与原始元数据',
                  process, inspect], 'inspection': inspect}
