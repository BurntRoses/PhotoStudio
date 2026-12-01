"""Canonical algorithm parameter contract for the Python engine and Studio UI.

Only this module defines parameter bounds/defaults.  Avoid maintaining a second
manual list in JavaScript, or silently coercing unknown settings.
"""
from __future__ import annotations

import math

# Simple JSON-serializable descriptors; type=number|select.
# For each key: label is user-facing; bounds are validated server-side.
PARAMETERS: dict[str, list[dict]] = {
    'super_resolution': [
        {'key':'sr_stage','label':'超分辨率处理阶段','type':'select','default':'render','choices':[
            {'value':'prepare','label':'先检查输入降噪和裁切'}, {'value':'preview','label':'先检查候选与插值对照'}, {'value':'render','label':'直接放大并导出'}],
         'help':'对比模型与插值候选，调整混合比例和裁切后导出。强度为 0 时使用插值。'},
        {'key':'sr_scale','label':'放大倍率','type':'select','default':'2','choices':[{'value':'2','label':'2× · 优先保留自然细节'}, {'value':'4','label':'4× · 需更仔细检查细节'}]},
        {'key':'sr_strength','label':'模型细节混合比例','type':'number','default':.9,'min':0.,'max':1.,'step':.05},
        {'key':'sr_denoise','label':'输入降噪尺度（8位码值）','type':'number','default':0.,'min':0.,'max':25.,'step':.5,
         'help':'先降低输入噪声，再放大。0 保留输入；提高数值会平滑低对比细纹。确认输入后锁定此设置。'},
        {'key':'sr_denoise_method','label':'输入降噪方式','type':'select','default':'bilateral','choices':[
            {'value':'bilateral','label':'浮点双边 · 较快'}, {'value':'nlm16','label':'16位非局部均值 · 较慢'}],
         'help':'双边滤波使用局部颜色距离；16位RGB NLM使用更大区域的相似补丁和L1距离。两者有不同的纹理损失，尺度0均旁路。'},
        {'key':'sr_ensemble','label':'方向集成','type':'select','default':'single','choices':[
            {'value':'single','label':'单次 · 优先速度'}, {'value':'x8','label':'八方向 · 小幅改善，约八倍推理'}],
         'help':'合并八种翻转、转置方向的推理结果，约需八倍推理时间。强度为 0 时跳过。'},
        {'key':'sr_tile','label':'计算分块尺寸','type':'select','default':'192','choices':[{'value':'128','label':'128 · 低内存'}, {'value':'192','label':'192 · 均衡'}, {'value':'256','label':'256 · 较快'}]},
        {'key':'sr_backend','label':'超分辨率计算后端','type':'select','default':'auto','choices':[{'value':'auto','label':'自动 · 优先 GPU'}, {'value':'cpu','label':'CPU'}, {'value':'mps','label':'Apple GPU'}, {'value':'cuda','label':'NVIDIA CUDA'}]},
        {'key':'sr_input_encoding','label':'无 ICC 的 TIFF 输入编码','type':'select','default':'srgb','choices':[{'value':'srgb','label':'sRGB · 普通照片'}, {'value':'linear','label':'已确认线性 sRGB'}]},
    ],
    'precision_average': [
        {'key':'precision_stage','label':'16位处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查完整16位候选与贡献'},{'value':'render','label':'直接合成并导出'}],
         'help':'检查 16 位候选、参考图、贡献图与建议裁切，再确认导出。'},
        {'key':'tiff_linear','label':'确认 TIFF 是无 ICC 的线性 sRGB','type':'select','default':'off','choices':[{'value':'off','label':'不确认 · 只处理 RAW'}, {'value':'on','label':'确认 · 处理线性 16 位 TIFF'}]},
        {'key':'precision_align','label':'16 位几何配准（实验性）','type':'select','default':'off','choices':[{'value':'off','label':'关闭 · 固定三脚架序列'}, {'value':'translation','label':'开启 · 有质量门槛的平移配准'}]},
        {'key':'precision_reject','label':'16 位序列离群帧剔除','type':'select','default':'off','choices':[{'value':'off','label':'关闭 · 浮点均值'}, {'value':'mad','label':'开启 · 稳健时域估计（≥5帧）'}]},
        {'key':'precision_clip_sigma','label':'高位深异常帧阈值（σ）','type':'number','default':3.,'min':1.5,'max':6.,'step':.5},
        {'key':'precision_crop','label':'16 位配准公共区域裁剪','type':'select','default':'on','choices':[{'value':'on','label':'自动裁剪无效边缘'}, {'value':'off','label':'不裁剪，单帧有效像素计权'}]},
    ],
    'hdr_fusion': [
        {'key':'hdr_stage','label':'曝光融合阶段','type':'select','default':'fuse','choices':[
            {'value':'preview','label':'先检查参考帧与运动保护'}, {'value':'fuse','label':'确认并融合曝光'}],
         'help':'检查参考帧与运动保护后，再开始曝光融合。'},
        {'key':'hdr_reference_frame','label':'曝光参考帧（-1自动，从0开始）','type':'number','default':-1,'min':-1,'max':119,'step':1,
         'help':'移动主体采用此帧姿态；请选择主体清楚且高光未丢失的一帧。序号沿用准备和裁切后的输入顺序。'},
        {'key':'ghost_threshold','label':'运动区域敏感度','type':'number','default':.10,'min':.05,'max':.4,'step':.01}],
    'moon': [
        {'key':'moon_backend','label':'月面堆栈后端','type':'select','default':'native','choices':[
            {'value':'native','label':'内置 · 噪声感知局部堆栈'},{'value':'pss','label':'PSS · 外部多对齐点堆栈'}],
         'help':'PSS 需独立安装并设置 PRL_PSS，自行执行几何和裁边，输出16位候选；内置提供区域来源与有效候选数。两者均先检查预览再确认。'},
        {'key':'moon_stage','label':'月面堆栈阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查筛帧与局部堆栈'},{'value':'render','label':'堆栈并输出'}],
         'help':'确认对齐与裁切后，检查月面候选、筛帧与有效贡献，再导出。'},
        {'key':'moon_reference_frame','label':'月面参考帧（-1自动，从0开始）','type':'number','default':-1,'min':-1,'max':199,'step':1,
         'help':'自动按噪声校正细节评分选参考，也可手选可靠帧。几何参考与月面目标独立；序号沿用准备后顺序。'},
        {'key':'moon_local_align','label':'月面局部平移修正','type':'select','default':'on','choices':[
            {'value':'on','label':'检查相关性后局部修正'},{'value':'off','label':'仅使用已确认的全局几何'}],
         'help':'按邻近像素修正局部位置，纹理或匹配不足时跳过。关闭可比较插值对细节的影响。'},
        {'key': 'moon_fraction', 'label': '主要保留帧比例', 'type': 'number', 'default': 0.5, 'min': .15, 'max': 1.0, 'step': .05,
         'help':'内置限制互补细节全局候选池；PSS 控制每个对齐点的堆栈百分比，前置筛帧仍保留全部合格输入。'},
        {'key':'pss_noise','label':'PSS 噪声平滑级别','type':'number','default':7,'min':0,'max':11,'step':1,
         'help':'PSS 在质量排名前平滑亮度，较高值适合噪声较大的输入，但会弱化细纹理的评分。'},
        {'key':'pss_ap_box','label':'PSS 对齐点区域边长','type':'number','default':96,'min':20,'max':140,'step':1,
         'help':'较小区域跟踪局部扰动；弱纹理时采用较大区域。PSS 使用自身参考与局部配准，不能关闭为仅复用前置几何。'},
        {'key': 'moon_tile', 'label': '局部对齐区域（像素）', 'type': 'number', 'default': 96, 'min': 48, 'max': 256, 'step': 16},
        {'key': 'moon_local_keep', 'label': '局部最多保留帧比例', 'type': 'number', 'default': .7, 'min': .25, 'max': 1, 'step': .05,
         'help':'这是数量上限；细节响应低于区域最佳帧 20% 的候选不参与，避免用模糊帧填满名额。弱纹理区仅做全局对齐后的有效像素平均。'},
    ],
    'focus': [{'key': 'focus_smooth', 'label': '清晰度响应平滑', 'type': 'number', 'default': 3.0, 'min': 1.0, 'max': 8.0, 'step': .5},
        {'key':'focus_stage','label':'焦点融合阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查候选及局部来源'},{'value':'render','label':'直接导出焦点合成'}],
         'help':'确认对齐与裁切后，检查候选和来源帧。可指定局部来源与羽化范围，再导出。'}],
    'panorama': [
        {'key':'pano_projection','label':'全景投影','type':'select','default':'spherical','choices':[
            {'value':'spherical','label':'球面 · 宽视角及多排'},
            {'value':'cylindrical','label':'圆柱 · 横向风景'},
            {'value':'plane','label':'平面 · 保持建筑直线'}],
         'help':'球面适合宽视角，圆柱保持竖直线，平面保持直线但宽视角边缘会拉伸；跨越平面地平线时需改选圆柱或球面。先检查完整投影，再单独确认有效裁切。'},
        {'key': 'pano_confidence', 'label': '拼接置信度阈值', 'type': 'number', 'default': 1.0, 'min': .1, 'max': 2.0, 'step': .1},
        {'key': 'pano_min_matches', 'label': '最低内点匹配数', 'type': 'number', 'default': 12, 'min': 8, 'max': 80, 'step': 1},
        {'key': 'pano_trim', 'label': '全景有效区域裁切', 'type': 'select', 'default': 'off', 'choices':[
            {'value':'off','label':'不裁剪（保留完整画面）'}, {'value':'on','label':'尝试保守裁剪'}]},
    ],
    'average': [
        {'key':'average_colour','label':'时间平均色彩空间','type':'select','default':'linear','choices':[
            {'value':'linear','label':'近似 sRGB 线性光'},{'value':'srgb','label':'传统 sRGB 像素混合'}]},{'key':'exposure_match','label':'序列曝光匹配','type':'select','default':'off','choices':[
        {'value':'off','label':'关闭 · 保留光线变化'}, {'value':'relative','label':'开启 · 稳健中间调匹配'}]},
        *[{'key':'meter_'+side,'label':'稳定测光区域'+label,'type':'number','default':default,'min':0.,'max':1.,'step':.01,
            'help':'使用已确认配准/裁切后的坐标，选择不随运动改变的区域。按所选色彩空间测量并补偿；过暗/剪裁帧跳过。',
            'depends_on':{'key':'exposure_match','value':'relative','reason':'开启曝光匹配后选择稳定区域。'}}
            for side,label,default in [('left','左',0.),('top','上',0.),('right','右',1.),('bottom','下',1.)]],
        {'key':'average_stage','label':'时间平均处理阶段','type':'select','default':'render',
         'help':'确认对齐与裁切后，检查平均效果、活动图和曝光曲线，再导出。','choices':[
            {'value':'preview','label':'先检查平均、活动图和曝光曲线'},{'value':'render','label':'直接导出平均结果'}]}],
    'max': [
        {'key':'startrail_pixel_mode','label':'亮值合成规则','type':'select','default':'luminance','choices':[
            {'value':'luminance','label':'整像素亮度（保留自然颜色）'}, {'value':'channel','label':'传统 RGB 通道最大值'}]},
        {'key':'hot_pixel_filter','label':'固定热像素过滤','type':'select','default':'off','choices':[
            {'value':'off','label':'关闭'}, {'value':'on','label':'开启 · 保守识别'}]},
        {'key':'hot_pixel_threshold','label':'热像素强度阈值','type':'number','default':100,'min':50,'max':200,'step':10},
    ],
    'spin360': [
        {'key':'spin_order','label':'视角顺序','type':'select','default':'natural','choices':[
            {'value':'natural','label':'自然文件名顺序（1、2、10）'}, {'value':'import','label':'导入原始顺序'}]},
        {'key':'duplicate_threshold','label':'重复视角敏感度','type':'number','default':.018,'min':.003,'max':.08,'step':.001},
        {'key':'spin_autoplay','label':'自动播放','type':'select','default':'off','choices':[
            {'value':'off','label':'关闭（默认）'}, {'value':'on','label':'打开'}]},
        {'key':'spin_speed','label':'播放帧率（fps）','type':'number','default':12,'min':1,'max':30,'step':1},
        {'key':'spin_reverse','label':'播放方向','type':'select','default':'off','choices':[
            {'value':'off','label':'按导入角度正向'}, {'value':'on','label':'反向'}]},
        {'key':'spin_format','label':'转台工作帧格式','type':'select','default':'png','choices':[
            {'value':'png','label':'PNG · 保留工作像素'},{'value':'jpeg','label':'JPEG · 较小展示文件'}],
         'help':'PNG 无损保存工作帧；JPEG 文件较小。检查阶段使用 PNG，确认后按所选格式导出。'},
        *[{'key':'spin_'+key,'label':'转台主体检查区域'+label,'type':'number','default':default,'min':0,'max':1,'step':.01,
            'help':'设置主体检查区域，用于比较颜色、细节与亮度。'}
            for key,label,default in [('left','左',.2),('top','上',.2),('right','右',.8),('bottom','下',.8)]],
        {'key':'spin_stage','label':'转台处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查候选视角与主体区域'},{'value':'render','label':'直接导出转台查看器'}],
         'help':'检查视角后选择保留帧与顺序，并统一裁切。'},
    ],
    'colmap3d': [
        {'key':'colmap_stage','label':'三维处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查视角与相机信息'},{'value':'render','label':'直接启动重建'}],
         'help':'先准备视角并检查相机信息，手动选片后启动 COLMAP 重建。'},
        {'key':'colmap_input_format','label':'三维准备图像格式','type':'select','default':'source','choices':[
            {'value':'source','label':'优先复用原JPEG，其余PNG（推荐）'},
            {'value':'png','label':'PNG · 保留工作像素'},{'value':'jpeg','label':'JPEG · 较小中间文件'}],
         'help':'原 JPEG 在方向、尺寸和色彩配置均适用时直接使用，其余转为 PNG。重编码仅保留相机型号与焦距信息。'},
        {'key':'matcher','label':'COLMAP 特征匹配','type':'select','default':'exhaustive','choices':[
            {'value':'exhaustive','label':'全局匹配（物体环拍推荐）'},
            {'value':'sequential','label':'按拍摄顺序匹配'}]},
        {'key':'minimum_registration','label':'最低相机注册率','type':'number','default':.4,'min':.2,'max':.95,'step':.05},
        {'key':'colmap_image_edge','label':'特征提取图像最大边长','type':'number','default':2400,'min':800,'max':4000,'step':100},
        {'key':'colmap_camera_mode','label':'相机内参共享','type':'select','default':'auto','choices':[
            {'value':'auto','label':'自动判断相机和焦距（推荐）'},
            {'value':'shared','label':'同一镜头/焦距，共享内参'},
            {'value':'independent','label':'每张独立估计（混合相机）'}]},
        {'key':'colmap_dense','label':'CPU 稠密点云预览','type':'select','default':'off','choices':[
            {'value':'off','label':'仅稀疏重建'},{'value':'on','label':'追加多视角稠密预览'}],
         'help':'从已解相机计算双目深度，核对左右匹配和第三视角后输出彩色点云。稀疏模型同时保留。'},
        {'key':'colmap_dense_edge','label':'稠密预览边长','type':'number','default':960,'min':480,'max':1600,'step':80,
         'depends_on':{'key':'colmap_dense','value':'on','reason':'开启稠密预览后可调整。'},
         'help':'稠密匹配使用的图像最大边长。较大尺寸保留更多细节，并增加CPU时间和内存用量。'},
    ],
    'denoise': [
        {'key':'denoise_backend','label':'连拍降噪方法','type':'select','default':'reference','choices':[
            {'value':'reference','label':'参考融合 · 保留细节，较快'},{'value':'nlm','label':'时空 NLM · 平滑噪声，较慢'}],
         'help':'参考融合可保留完整参考画幅，配准空边不参与平均；NLM 最多使用邻近七帧，须先裁去公共无效边缘，并检查细纹理和运动边缘。'},
        {'key':'nlm_strength','label':'NLM 空间降噪强度','type':'number','default':10.,'min':3.,'max':20.,'step':1.,
         'help':'控制 OpenCV Lab 的亮度与色度降噪强度。提高可降低噪声，也会平滑纹理。',
         'depends_on':{'key':'denoise_backend','value':'nlm','reason':'选择时空 NLM 后可调整。'}},
        {'key':'denoise_stage','label':'连拍降噪阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查细节与诊断图'},{'value':'render','label':'降噪并输出'}],
         'help':'对比参考帧、降噪候选与诊断图，再导出。'},
        {'key':'denoise_reference_frame','label':'降噪参考帧（-1中间，从0开始）','type':'number','default':-1,'min':-1,'max':119,'step':1,
         'help':'按输入顺序选择清晰且无遮挡的参考帧。低贡献区域沿用该帧。'},
        {'key':'trim_fraction','label':'运动不一致抑制强度','type':'number','default':.15,'min':0,'max':.3,'step':.05,
         'help':'提高对不同于参考姿态的候选降权速度；不对成片做空间模糊，静态一致区域继续平均。',
         'depends_on':{'key':'denoise_backend','value':'reference','reason':'选择参考融合后可调整。'}},
        {'key':'clip_sigma','label':'离群阈值（σ）','type':'number','default':2.8,'min':1.5,'max':4,'step':.1,
         'depends_on':{'key':'denoise_backend','value':'reference','reason':'选择参考融合后可调整。'}},
    ],
    'frame_select': [
        {'key':'retain','label':'保留帧比例','type':'number','default':.5,'min':.1,'max':1,'step':.05},
        {'key':'quality_region','label':'清晰度评估区域','type':'select','default':'center','choices':[
            {'value':'center','label':'中心主体优先'}, {'value':'full','label':'全图纹理'},{'value':'custom','label':'自定义主体区域'}]},
    ],
    'photo_cull': [
        {'key':'retain','label':'推荐保留比例','type':'number','default':.5,'min':.1,'max':1,'step':.05},
        {'key':'similarity_sensitivity','label':'相似帧灵敏度','type':'number','default':8,'min':1,'max':16,'step':1},
        {'key':'quality_region','label':'清晰度评估区域','type':'select','default':'full','choices':[
            {'value':'center','label':'中心主体优先'},{'value':'full','label':'全图纹理'},{'value':'custom','label':'自定义主体区域'}]},
    ],
    'median': [
        {'key':'background_threshold','label':'稳定背景差异阈值','type':'number','default':24,'min':5,'max':100,'step':1,
         'help':'相对时间中位数的诊断阈值与固定权重窗口上限。噪声自适应可按原像素实测尺度放宽上限；提高可能混入更多运动。'},
        {'key':'background_noise','label':'背景噪声处理','type':'select','default':'adaptive','choices':[
            {'value':'adaptive','label':'原像素噪声自适应'}, {'value':'fixed','label':'固定差异窗口（旧方式）'}],
         'help':'只影响稳健模式。以有界原像素差分MAD测量噪声，避免强噪声被固定窗口过度剔除；纹理、压缩或相关噪声可能影响估计，请检查残影与贡献图。'},
        {'key':'background_mode','label':'背景像素规则','type':'select','default':'robust','choices':[
            {'value':'robust','label':'稳健加权背景（推荐）'},
            {'value':'medoid','label':'真实来源像素'},
            {'value':'median','label':'传统逐通道中位数'}],
         'help':'稳健权重共同作用于 RGB 以降低噪声；来源像素模式保留单帧颜色。持续遮挡区域需要补拍或手动修正。'},
        {'key':'background_stage','label':'背景处理阶段','type':'select','default':'render','choices':[
          {'value':'preview','label':'先检查背景候选与贡献'},{'value':'render','label':'直接导出背景'}],
         'help':'确认对齐与裁切后，检查背景候选与时域诊断，再导出。'},
    ],
    'motion_trail': [
        {'key':'motion_stage','label':'运动处理阶段','type':'select','default':'composite','choices':[
            {'value':'preview','label':'先检查逐帧掩膜'}, {'value':'composite','label':'确认并合成轨迹'}],
         'help':'预览阶段只生成背景、掩膜和逐帧联系表，不生成合成照片；检查后以相同素材和参数选择确认合成。'},
        {'key':'motion_selection','label':'运动主体筛选','type':'select','default':'all','choices':[
            {'value':'all','label':'全部运动区域'}, {'value':'reference','label':'参考外观筛选（需逐帧检查）'},
            {'value':'sam2','label':'SAM2 连续主体分割（需安装模型）'}],
         'help':'参考外观适合相近大小和姿态；SAM2 从参考帧双向分割连续主体，支持尺度和姿态变化。请逐帧检查漂移、遮挡和尾流。'},
        {'key':'subject_frame','label':'主体参考帧（从0开始）','type':'number','default':0,'min':0,'max':119,'step':1,
         'help':'在已准备并裁切的帧中选择清楚、无遮挡的一帧；序号沿用输入顺序。'},
        *[{'key':'subject_'+side,'label':'主体参考框'+label,'type':'number','default':default,
           'min':0,'max':1,'step':.001,'help':'框紧参考帧中的主体，排除尾流、倒影和背景；使用准备和裁切后画面的相对边界。'}
          for side,label,default in [('left','左边界',.25),('top','上边界',.25),('right','右边界',.75),('bottom','下边界',.75)]],
        {'key':'subject_confidence','label':'主体外观匹配阈值','type':'number','default':.8,'min':.5,'max':.99,'step':.01,
         'help':'提高可减少误匹配，但会跳过姿态或大小变化的主体；在逐帧预览中检查分数与遗漏。'},
        {'key':'motion_colour','label':'轨迹混合色彩空间','type':'select','default':'linear','choices':[
            {'value':'linear','label':'近似 sRGB 线性光'}, {'value':'srgb','label':'传统 sRGB 像素混合'}],
         'help':'线性光混合可减轻半透明叠加的暗边；输入按 8 位 sRGB 解码。'},
        {'key':'threshold','label':'运动差异阈值','type':'number','default':24,'min':5,'max':100,'step':1},
        {'key':'trail_opacity','label':'轨迹叠加不透明度','type':'number','default':.85,'min':.1,'max':1,'step':.05},
        {'key':'minimum_motion_area','label':'最小运动区域（像素）','type':'number','default':12,'min':0,'max':5000,'step':1},
        *[{'key':'motion_'+side,'label':'检测范围'+label,'type':'number','default':default,
           'min':0,'max':1,'step':.01,'help':'以准备和裁切后的画面为准，0–1 表示边界相对位置；范围外保留背景。'}
          for side,label,default in [('left','左边界',0),('top','上边界',0),('right','右边界',1),('bottom','下边界',1)]],
        {'key':'trail_decay','label':'较早帧可见度','type':'number','default':.65,'min':0,'max':1,'step':.05},
    ],
    'gradient_blend': [
        {'key':'gradient_direction','label':'时间渐变方向','type':'select','default':'horizontal','choices':[
            {'value':'horizontal','label':'横向时间过渡'},{'value':'vertical','label':'纵向时间过渡'}]},
        {'key':'gradient_easing','label':'过渡曲线','type':'select','default':'smooth','choices':[
            {'value':'smooth','label':'平滑过渡（推荐）'},{'value':'linear','label':'线性过渡'}]},
        {'key':'gradient_colour','label':'混合色彩空间','type':'select','default':'linear','choices':[
            {'value':'linear','label':'近似 sRGB 线性光'},{'value':'srgb','label':'传统 sRGB 像素混合'}]},
        {'key':'gradient_exposure','label':'相对曝光匹配','type':'select','default':'off','choices':[
            {'value':'off','label':'关闭（保留自然变化）'},{'value':'relative','label':'启用（可能改变日夜差异）'}]},
    ],
    'timeslice': [
        {'key':'direction','label':'时间切片方向','type':'select','default':'vertical','choices':[
            {'value':'vertical','label':'竖向切片'}, {'value':'horizontal','label':'横向切片'}]},
        {'key':'feather','label':'切片边界羽化比例','type':'number','default':0.,'min':0.,'max':.5,'step':.05},
        {'key':'sequence_order','label':'帧顺序','type':'select','default':'import','choices':[
            {'value':'import','label':'导入顺序'}, {'value':'natural','label':'自然文件名'},
            {'value':'exif','label':'EXIF 拍摄时间（必须完整）'}]},
    ],
    'timelapse': [
        {'key':'timelapse_stage','label':'延时处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'检查工作帧、顺序与构图'},{'value':'render','label':'直接生成延时视频'}],
         'help':'检查工作帧后，选择顺序、帧率与统一裁切，再编码视频。'},
        {'key':'sequence_order','label':'帧顺序','type':'select','default':'import','choices':[
        {'value':'import','label':'导入顺序'}, {'value':'natural','label':'自然文件名'},
        {'value':'exif','label':'EXIF 拍摄时间（必须完整）'}]}],
    'deflicker': [
        {'key':'deflicker_stage','label':'去闪烁处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'检查补偿帧与曲线'},{'value':'render','label':'生成去闪烁视频'}],
         'help':'检查测光区域、补偿曲线和工作帧，再选择顺序、帧率与统一裁切。'},
        {'key':'deflicker_colour','label':'去闪烁曝光空间','type':'select','default':'linear','choices':[
            {'value':'linear','label':'近似 sRGB 线性光'},{'value':'srgb','label':'传统 sRGB 像素补偿'}],
         'help':'默认在线性光中测量和补偿相对曝光，避免直接放大 sRGB 造成过强修正和色偏；传统模式用于复现旧结果。'},
        *[{'key':'meter_'+side,'label':'测光区域'+label,'type':'number','default':default,'min':0.,'max':1.,'step':.01,
           'help':'相对于已确认配准与裁切后的工作画面，选择稳定背景，避开太阳、移动主体和已截断的暗部或高光。'}
          for side,label,default in [('left','左边界',.2),('top','上边界',.2),('right','右边界',.8),('bottom','下边界',.8)]],
        {'key':'strength','label':'去闪烁强度','type':'number','default':.85,'min':0,'max':1,'step':.05},
        {'key':'smoothing_window','label':'局部曲线窗口（奇数）','type':'number','default':7,'min':3,'max':41,'step':2},
        {'key':'max_correction_ev','label':'单帧最大补偿（线性模式 EV）','type':'number','default':.5,'min':.1,'max':1.,'step':.1},
        {'key':'sequence_order','label':'帧顺序','type':'select','default':'import','choices':[
            {'value':'import','label':'导入顺序'}, {'value':'natural','label':'自然文件名'},
            {'value':'exif','label':'EXIF 拍摄时间（必须完整）'}]},
    ],
    'min': [
        {'key':'dark_pixel_mode','label':'暗值像素选择','type':'select','default':'source','choices':[
            {'value':'source','label':'整像素择暗 · 保留原始颜色（推荐）'},
            {'value':'channel','label':'传统逐通道最小值 · 可能产生假色'}]},
        {'key':'dark_robust','label':'孤立暗点处理','type':'select','default':'off','choices':[
            {'value':'off','label':'关闭 · 严格最暗像素'},
            {'value':'second','label':'使用第二暗值 · 至少 3 张'},
            {'value':'isolated','label':'仅替换空间孤立暗点 · 整像素模式'}]},
        {'key':'dark_threshold','label':'孤立暗点最小差异','type':'number','default':20,'min':4,'max':80,'step':1,
         'help':'替换局部孤立、且与第二暗值差异足够大的像素；阈值至少为估计噪声的 6 倍。检查细小暗部，防止误删。',
         'depends_on':{'key':'dark_robust','value':'isolated','reason':'选择空间孤立暗点检查后启用。'}},
        {'key':'dark_stage','label':'暗值处理阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查暗值候选、来源与替换'},{'value':'render','label':'直接导出暗值结果'}],
         'help':'确认对齐与裁切后，检查暗值候选、来源图与替换区域，再导出。'},
    ],
    'clahe': [
        {'key':'clip','label':'局部对比度限制','type':'number','default':2,'min':1,'max':5,'step':.25},
        {'key':'tile_grid','label':'局部网格数','type':'number','default':8,'min':4,'max':16,'step':1},
        {'key':'contrast_mix','label':'增强混合比例','type':'number','default':.75,'min':0,'max':1,'step':.05},
        {'key':'shadow_protect','label':'暗部噪声保护','type':'number','default':.6,'min':0,'max':1,'step':.05},
        {'key':'contrast_stage','label':'局部对比处理阶段','type':'select','default':'render','choices':[
          {'value':'preview','label':'先检查局部对比候选与区域'},{'value':'render','label':'直接导出局部对比图'}],
         'help':'按原尺寸检查噪声、色彩、处理区域与渐变，再导出。'},
    ],
    'astro_stretch': [
        {'key':'stretch_stage','label':'天文拉伸阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查拉伸候选与曲线'},{'value':'render','label':'直接导出拉伸结果'}],
         'help':'检查原尺寸候选、曲线与亮度增益后导出。线性输入另存拉伸前 FITS，便于重新调整。'},
        {'key':'stretch_normalization','label':'线性素材显示范围','type':'select','default':'percentile','choices':[
            {'value':'percentile','label':'共享 RGB 分位端点'}, {'value':'off','label':'保持原始归一化范围'}]},
        {'key':'stretch_encoding','label':'TIFF 输入编码','type':'select','default':'srgb','choices':[
            {'value':'srgb','label':'sRGB（含 ICC 优先按配置解释）'}, {'value':'linear','label':'已确认线性 sRGB（无 ICC）'}]},
        {'key':'strength','label':'非线性拉伸强度','type':'number','default':8,'min':1,'max':40,'step':.5},
        {'key':'black_point','label':'黑场起点（0–1）','type':'number','default':0.,'min':0.,'max':.2,'step':.005},
        {'key':'highlight_protect','label':'亮星保护','type':'number','default':.7,'min':0,'max':1,'step':.05},
    ],
    'channel_align': [
        {'key':'max_shift','label':'RGB 最大位移（像素）','type':'number','default':15,'min':1,'max':40,'step':1},
        {'key':'channel_reference','label':'参考通道','type':'select','default':'green','choices':[
            {'value':'green','label':'绿色'}, {'value':'blue','label':'蓝色'}, {'value':'red','label':'红色'}],
         'help':'参考通道保持原位置与像素；选择具有清晰共同纹理的通道。'},
        {'key':'channel_feature','label':'通道匹配特征','type':'select','default':'edges','choices':[
            {'value':'edges','label':'共同边缘 · 适应颜色响应差异'}, {'value':'highpass','label':'有符号高通 · 同类亮暗结构'}],
         'help':'相位相关粗定位后用ECC精修；共同边缘可匹配跨通道亮暗反转，不能校正旋转或径向色差。'},
        *[{'key':'channel_'+key,'label':'配准区域'+label,'type':'number','default':value,'min':0,'max':1,'step':.01,
           'help':'相对图像宽高指定稳定共同纹理；至少64×64像素。只限制估计范围，最终通道各重采样一次。'}
          for key,label,value in [('left','左边界',0.),('top','上边界',0.),('right','右边界',1.),('bottom','下边界',1.)]],
    ],
    'deblur': [
        {'key':'mode','label':'补偿模式','type':'select','default':'conservative','choices': [
          {'value':'conservative','label':'保守细节增强'}, {'value':'motion','label':'实验性运动反卷积'},
          {'value':'restormer','label':'可选 Restormer 盲去模糊'}],
         'help':'保守增强适合轻微欠锐；运动模式需已知直线PSF；Restormer 无需估计轨迹，但需单独安装模型，且可能改变颜色与细节。'},
        {'key':'length','label':'拖影长度（像素）','type':'number','default':7,'min':2,'max':25,'step':.25},
        {'key':'angle','label':'拖影角度','type':'number','default':0,'min':-180,'max':180,'step':.5},
        {'key':'strength','label':'处理强度','type':'number','default':.65,'min':0,'max':1.5,'step':.05},
        {'key':'restoration_tile','label':'盲去模糊上下文边长','type':'select','default':'512','choices':[
          {'value':'256','label':'256 像素'},{'value':'384','label':'384 像素'},{'value':'512','label':'512 像素'}],
         'help':'较大上下文保留更多全局信息但占用更多内存。分块注意力是近似，改变边长可能改变结果；需重新预览。',
         'depends_on':{'key':'mode','value':'restormer','reason':'选择 Restormer 后可设置上下文'}},
        {'key':'restoration_backend','label':'盲去模糊计算后端','type':'select','default':'auto','choices':[
          {'value':'auto','label':'自动'},{'value':'cpu','label':'CPU'},{'value':'mps','label':'Apple MPS'},{'value':'cuda','label':'CUDA'}],
         'help':'需单独安装 torch 与固定权重，执行中不联网。Restormer 处理强度仅支持0–1，0跳过模型。',
         'depends_on':{'key':'mode','value':'restormer','reason':'选择 Restormer 后可设置计算后端'}},
        {'key':'restoration_ensemble','label':'方向平均','type':'select','default':'single','choices':[
          {'value':'single','label':'单向处理'},{'value':'flip2','label':'双向平均 · 较慢'}],
         'help':'分别处理原方向和水平翻转，再还原并平均预测。约两倍推理时间，额外保留一份预测；检查细节与拖影。',
         'depends_on':{'key':'mode','value':'restormer','reason':'选择 Restormer 后可设置方向平均'}},
        {'key':'noise_protect','label':'细节噪声保护','type':'number','default':1.,'min':0,'max':1,'step':.05,
         'help':'按原像素噪声与局部结构降低平坦区域补偿。纹理和相关噪声会影响估计；0关闭保护。',
         'depends_on':{'key':'mode','values':['conservative','motion'],'reason':'仅控制保守增强和运动反卷积，Restormer 不使用此参数。'}},
        {'key':'regularization','label':'运动恢复正则强度','type':'number','default':.0015,'min':.0001,'max':.1,'step':.0001,
         'help':'完整维纳频域求解中的基础噪声与拉普拉斯惩罚。增大可抑制噪声和振铃，也会减少恢复细节。',
         'depends_on':{'key':'mode','value':'motion','reason':'选择运动反卷积后可调整正则强度'}},
        {'key':'restoration_stage','label':'细节恢复阶段','type':'select','default':'render','choices':[
            {'value':'preview','label':'先检查恢复候选与处理区域'},{'value':'render','label':'直接导出恢复图像'}],
         'help':'按原尺寸检查候选、变化图与处理区域，再导出。'},
    ],
}


for _method in ('timeslice','gradient_blend'):
    PARAMETERS[_method].append({'key':'temporal_stage','label':'时域合成阶段','type':'select','default':'render','choices':[
        {'value':'preview','label':'先检查时域候选与来源'},{'value':'render','label':'直接导出时域成片'}],
        'help':'确认对齐与裁切后，检查时间顺序、来源和边界，再导出。'})
PARAMETERS['timeslice'].append({'key':'slice_colour','label':'切片羽化色彩空间','type':'select','default':'linear','choices':[
    {'value':'linear','label':'近似 sRGB 线性光'},{'value':'srgb','label':'传统 sRGB 像素混合'}],
    'help':'只影响羽化区域；线性光保持近似光量混合，sRGB模式便于复现旧颜色。硬切片准确复制来源像素。'})
PARAMETERS['gradient_blend'].append(next(dict(item) for item in PARAMETERS['timeslice'] if item['key']=='sequence_order'))


# Presentation metadata is exported with the numeric contract. Dependencies only
# affect visibility; saved values retain their original calculation semantics.
for method in ('frame_select','photo_cull'):
    PARAMETERS[method] += [
        {'key':'selection_stage','label':'选片处理阶段','type':'select','default':'export','choices':[
            {'value':'preview','label':'先检查排名与保留建议'},{'value':'export','label':'按建议直接导出原文件'}],
         'help':'检查评分与分组，按原始序号选择保留照片，再导出原文件。'},
        *[{'key':'quality_'+key,'label':'评分主体区域'+label,'type':'number','default':default,'min':0,'max':1,'step':.01,
           'help':'原工作图的相对边界；仅决定评分位置，不裁切或配准照片。每边至少16像素；小主体请使用紧凑区域。',
           'depends_on':{'key':'quality_region','values':['custom'],'reason':'选择自定义主体区域后可调整。'}}
          for key,label,default in [('left','左边界',.25),('top','上边界',.25),('right','右边界',.75),('bottom','下边界',.75)]]
    ]

HELP = {
    'sr_scale':'输出宽高各放大 2 或 4 倍，基于输入尺寸限制后的照片；4× 更依赖模型估计。',
    'sr_strength':'EDSR 与同尺寸 Lanczos 插值混合。默认 0.9 可降低高反差边缘振铃；1 使用完整模型结果，0 为插值对照并跳过模型。',
    'sr_tile':'仅影响速度和内存；每块保留完整网络上下文，再裁去上下文，避免接缝。',
    'sr_backend':'自动优先使用 CUDA 或 Apple GPU；遇到设备问题可选择 CPU。',
    'sr_input_encoding':'仅用于无 ICC 的 TIFF。线性平均输出需选线性；嵌入 ICC 的照片按 ICC 解释，RAW 使用相机白平衡。',
    'stretch_encoding':'仅对无 ICC 的 TIFF 生效；按素材来源明确选择线性或 sRGB。RAW/FITS 按线性解码；JPEG 保留兼容显示拉伸。',
    'stretch_normalization':'线性输入以亮度 0.1%–99.98% 分位点设置共同 RGB 显示范围。黑场起点在此范围内调整。',
    'tiff_linear':'用于 16 位 TIFF 的色彩解释。仅在线性 sRGB 且没有嵌入 ICC 的 TIFF 上开启；RAW 自动按相机白平衡解码。',
    'precision_align':'补偿固定机位的轻微平移。手持旋转或明显视差应先检查配准质量。',
    'precision_reject':'按各通道噪声与时域差异剔除短时异常。至少 5 帧，适合同曝光且多数帧无遮挡的序列。',
    'precision_clip_sigma':'数值越低，异常值剔除越严格；数值越高，保留更多原始变化。用于 MAD 稳健合成。',
    'precision_crop':'平移配准后裁剪各帧共有区域，减少边缘无效像素。关闭时按有效像素计权。',
    'ghost_threshold':'控制曝光融合对移动区域的识别阈值。降低数值更容易识别运动；适合有行人或树叶的包围曝光。',
    'moon_fraction':'按全局清晰度保留最佳帧。降低比例可排除模糊帧，提高比例可增加降噪样本。',
    'moon_tile':'局部配准区域的边长。小区域跟踪局部扰动，大区域对低纹理更稳定。',
    'moon_local_keep':'每个局部区域保留的清晰帧比例。降低可强化细节筛选，但减少有效样本。',
    'focus_smooth':'平滑各帧清晰度响应。增大可减少焦点接缝，过高可能减弱细小纹理。',
    'pano_confidence':'拼接可信度门槛。提高会更严格地拒绝弱匹配；适合纹理充足的重叠照片。',
    'pano_min_matches':'建立几何关系所需的最低有效特征数。提高有助于排除错误拼接。',
    'pano_trim':'按有效区域裁切，保留黑色照片内容。完整全景和裁切建议会分别保存。',
    'average_colour':'在线性光中累积可模拟长曝光；传统模式按 sRGB 像素平均。输入按 8 位照片解码。',
    'exposure_match':'将序列中间调匹配到相近亮度。适合曝光轻微漂移；有意记录光线变化时关闭。',
    'startrail_pixel_mode':'整像素亮度保留所选帧的颜色；RGB 通道最大值分别选取通道，适用于传统星轨效果。',
    'hot_pixel_filter':'识别位置固定的异常亮点。适合长曝光热像素明显的序列。',
    'hot_pixel_threshold':'热像素相对周围像素的强度差。提高会减少被判为异常的亮点。',
    'spin_order':'决定交互查看器的视角排列。已手动整理素材序列时选择导入顺序。',
    'duplicate_threshold':'标记外观相似的视角。按相邻视角变化调整阈值，再手动决定保留项。',
    'spin_autoplay':'打开查看器后自动轮播视角；用于产品展示或连续角度检查。',
    'spin_speed':'自动播放每秒切换的视角数。提高可加快环绕展示。',
    'spin_reverse':'反转视角轮播方向，适合拍摄方向与预期展示方向相反的序列。',
    'matcher':'全局匹配比较所有视角；顺序匹配适合按连续路径拍摄的序列。',
    'minimum_registration':'成功注册的相机比例下限。提高可要求更完整的稀疏重建。',
    'colmap_image_edge':'特征提取时的最大边长。增大保留更多细节，同时增加计算和内存用量。',
    'colmap_camera_mode':'同一镜头焦距可共享内参；混合相机使用独立估计，自动模式读取可用拍摄信息。',
    'trim_fraction':'合成前去掉两端极值的比例。提高可抑制偶发异常，但减少参与平均的样本。',
    'clip_sigma':'离群检测的标准差倍数。降低会更严格地排除与序列不一致的像素。',
    'retain':'按评分推荐保留的照片比例。降低得到更精简的候选集，提高保留更多变化。',
    'quality_region':'在工作尺寸上评分。中央区域为画面中间一半，也可自定主体区域。工作尺寸设为 0 时使用原尺寸。',
    'similarity_sensitivity':'相似帧判定阈值。提高会将更多接近的照片归为同组。',
    'background_threshold':'稳定背景允许的像素差。提高可容纳更多光线变化，降低更严格地区分运动。',
    'background_mode':'真实像素规则从输入帧选取最接近中位数的像素；传统中位数逐通道估计。',
    'threshold':'运动与背景的差异阈值。降低识别更细微的运动，提高可减少噪声轨迹。',
    'trail_opacity':'运动轨迹的混合强度。提高让轨迹更明显，降低保留更多背景。',
    'minimum_motion_area':'过滤小于此面积的运动区域。提高可减少噪声点和细碎变化。',
    'trail_decay':'较早帧的可见比例。降低形成更明显的时间衰减，提高让轨迹更均匀。',
    'gradient_direction':'决定时间在画面中横向还是纵向推进，适合固定机位的日夜变化。',
    'gradient_easing':'平滑曲线让相邻时间段渐变更自然，线性曲线保持匀速过渡。',
    'gradient_colour':'线性光混合更接近光量叠加；sRGB 混合保留传统像素过渡效果。',
    'gradient_exposure':'匹配序列相对亮度，减少曝光跳变；需要保留日夜差异时关闭。',
    'direction':'决定时间切片的排列方向。竖向切片沿水平方向依次呈现时间。',
    'feather':'羽化宽度占相邻较窄切片宽度的比例，最多一半。0 使用硬边界。',
    'sequence_order':'决定帧的时间顺序。手动排序选导入顺序，EXIF 模式要求每帧都有拍摄时间。',
    'strength':'控制当前处理效果的强度。提高会加强效果，建议从默认值开始比较细节。',
    'smoothing_window':'去闪烁亮度曲线的邻域帧数。较大窗口更平稳，较小窗口保留快速光线变化。',
    'max_correction_ev':'限制单帧修正幅度。线性光模式使用相对曝光 EV；传统模式使用 sRGB 像素的 log2 增益。',
    'dark_pixel_mode':'整像素选择保留来源照片的自然颜色；逐通道最小值适合传统择暗效果。',
    'dark_robust':'两种模式均需至少 3 帧。第二暗值影响全部像素；孤立模式按局部与时域差异选择替换区域。',
    'clip':'限制局部对比度增强幅度。提高强化细节，也可能增强噪声。',
    'tile_grid':'局部对比度网格数量。提高使用更小的局部区域，适合细节较密的画面。',
    'contrast_mix':'增强结果与原图的混合比例。降低可获得更自然的局部对比。',
    'shadow_protect':'按原像素噪声和亮度降低增强；提高会减少噪声放大，也可能减弱低对比纹理。保边基础层单独控制噪声。',
    'black_point':'拉伸时的黑场起点。提高使背景更暗，过高可能截断微弱信号。',
    'highlight_protect':'限制亮星的增强。提高更保守地处理高亮区域，保留亮部层次。',
    'max_shift':'允许 RGB 通道对齐的最大偏移。适合修正轻微色边，超出范围应先检查素材。',
    'mode':'保守模式增强细节；运动反卷积按估计拖影补偿，适合方向与长度明确的轻微模糊。',
    'length':'工作图像中的离散长度，端点跨度为长度减1。先完成几何与尺寸准备，再按工作像素估计。',
    'angle':'工作画面水平向右为0度，正角顺时针。配合长度使用，通过原尺寸候选检查振铃。',
}
DEPENDENCIES = {
    **{key:{'key':'moon_backend','values':['native'],'reason':'选择内置月面后端后可调整。'}
       for key in ['moon_reference_frame','moon_local_align','moon_tile','moon_local_keep']},
    **{key:{'key':'moon_backend','values':['pss'],'reason':'选择外部 PSS 月面后端后可调整。'}
       for key in ['pss_noise','pss_ap_box']},
    'precision_clip_sigma': {'key':'precision_reject','value':'mad','reason':'选择 MAD 稳健估计后可调整异常帧阈值'},
    'precision_crop': {'key':'precision_align','value':'translation','reason':'开启平移配准后可调整公共区域裁剪'},
    'hot_pixel_threshold': {'key':'hot_pixel_filter','value':'on','reason':'开启热像素过滤后可调整强度阈值'},
    'spin_speed': {'key':'spin_autoplay','value':'on','reason':'开启自动播放后可调整帧率'},
    'length': {'key':'mode','value':'motion','reason':'选择运动反卷积后可调整拖影长度'},
    'angle': {'key':'mode','value':'motion','reason':'选择运动反卷积后可调整拖影方向'},
}
for descriptor in PARAMETERS['motion_trail']:
    if descriptor['key'].startswith('subject_'):
        descriptor['depends_on']=({'key':'motion_selection','value':'reference','reason':'仅用于参考外观匹配，SAM2 不使用此阈值。'}
            if descriptor['key']=='subject_confidence' else
            {'key':'motion_selection','values':['reference','sam2'],'reason':'选择参考外观或 SAM2 主体分割后可调整。'})
    if descriptor['key']=='threshold':
        descriptor['depends_on']={'key':'motion_selection','values':['all','reference'],'reason':'SAM2 使用模型掩膜，不使用差分阈值。'}

METHOD_HELP = {
    ('deflicker','strength'): '控制序列亮度波动的修正比例。提高会更强地压制闪烁，降低则保留更多原始光线变化。',
    ('astro_stretch','strength'): '增强天文影像的微弱信号。提高拉伸会让暗弱结构更明显，请同时检查背景噪声与亮星。',
    ('deblur','strength'): '控制恢复候选混合比例；Restormer 仅支持0–1。提高也可能增强振铃或改变细节，检查原尺寸参考与候选。',
}
for method, descriptors in PARAMETERS.items():
    for descriptor in descriptors:
        descriptor['help'] = descriptor.get('help') or METHOD_HELP.get((method, descriptor['key']), HELP.get(descriptor['key'], ''))
        descriptor['presentation'] = 'select' if descriptor['type'] == 'select' else 'number-slider'
        if descriptor['key'] in DEPENDENCIES:
            descriptor['depends_on'] = DEPENDENCIES[descriptor['key']]


def get_parameter_schema() -> dict[str, list[dict]]:
    """Return pure JSON values suitable for API clients and code generators."""
    return PARAMETERS


def validate_parameters(method: str, data: dict) -> dict:
    # Lazy import avoids circular dependency with the operations module.
    from .operations import WorkflowError
    if not isinstance(data, dict):
        raise WorkflowError('参数必须是对象')
    allowed = {spec['key']: spec for spec in PARAMETERS.get(method, [])}
    unknown = set(data) - set(allowed)
    if unknown:
        raise WorkflowError('当前模块不支持这些参数：' + ', '.join(sorted(unknown)))
    normalized = {}
    for key, val in data.items():
        spec = allowed[key]
        if spec['type'] == 'select':
            if not isinstance(val, str) or val not in [v['value'] for v in spec['choices']]:
                raise WorkflowError(f'{key} 的选项无效')
            normalized[key] = val
            continue
        if isinstance(val, bool):
            raise WorkflowError(f'{key} 必须为数值')
        try:
            number = float(val)
        except (ValueError, TypeError) as exc:
            raise WorkflowError(f'{key} 必须为数值') from exc
        if not math.isfinite(number) or not spec['min'] <= number <= spec['max']:
            raise WorkflowError(f"{key} 必须在 {spec['min']}–{spec['max']} 范围内")
        normalized[key] = number
    if method=='hdr_fusion' and normalized.get('hdr_reference_frame',-1)%1:
        raise WorkflowError('曝光参考帧必须是整数序号（-1 自动，其余从 0 开始）')
    if method=='denoise' and normalized.get('denoise_reference_frame',-1)%1:
        raise WorkflowError('降噪参考帧必须是整数序号（-1 中间，其余从 0 开始）')
    if method=='colmap3d' and normalized.get('colmap_dense_edge',960)%1:
        raise WorkflowError('稠密预览边长必须是整数像素')
    if method=='clahe' and normalized.get('tile_grid',8)%1:
        raise WorkflowError('局部网格数必须为整数')
    if method=='deblur' and normalized.get('mode')=='restormer' and normalized.get('strength',.65)>1:
        raise WorkflowError('Restormer 处理强度仅支持0–1')
    if method=='moon':
        keys=['pss_noise','pss_ap_box'] if normalized.get('moon_backend')=='pss' else ['moon_reference_frame','moon_tile']
        if any(normalized.get(key,0)%1 for key in keys):
            raise WorkflowError('月面参考帧、噪声级别和局部区域大小必须为整数')
    if method in {'frame_select','photo_cull'} and normalized.get('quality_region')=='custom':
        if (normalized.get('quality_left',.25)>=normalized.get('quality_right',.75)
                or normalized.get('quality_top',.25)>=normalized.get('quality_bottom',.75)):
            raise WorkflowError('评分区域左/上边界必须小于右/下边界')
    if method=='photo_cull' and normalized.get('similarity_sensitivity',8)%1:
        raise WorkflowError('相似帧灵敏度必须为整数')
    if method == 'motion_trail':
        if (normalized.get('motion_left', 0) >= normalized.get('motion_right', 1) or
                normalized.get('motion_top', 0) >= normalized.get('motion_bottom', 1)):
            raise WorkflowError('运动检测范围的左/上边界必须小于右/下边界')
        if normalized.get('motion_selection','all') in {'reference','sam2'}:
            if normalized.get('subject_frame',0) % 1:
                raise WorkflowError('主体参考帧必须是整数序号（从 0 开始）')
            if (normalized.get('subject_left',.25) >= normalized.get('subject_right',.75) or
                    normalized.get('subject_top',.25) >= normalized.get('subject_bottom',.75)):
                raise WorkflowError('主体参考框的左/上边界必须小于右/下边界')
            for side,default in [('left',.25),('top',.25),('right',.75),('bottom',.75)]:
                detection=normalized.get('motion_'+side,0 if side in ('left','top') else 1)
                subject=normalized.get('subject_'+side,default)
                if ((side in ('left','top') and subject < detection) or
                        (side in ('right','bottom') and subject > detection)):
                    raise WorkflowError('参考主体框必须位于运动检测范围内')
    if method in {'astro_stack','astro_stretch'} and normalized.get('background_mode') == 'region':
        if (normalized.get('background_left',0) >= normalized.get('background_right',.2) or
                normalized.get('background_top',0) >= normalized.get('background_bottom',.2)):
            raise WorkflowError('背景区域的左/上边界必须小于右/下边界')
    if method=='spin360':
        if normalized.get('spin_left',.2)>=normalized.get('spin_right',.8) or normalized.get('spin_top',.2)>=normalized.get('spin_bottom',.8):
            raise WorkflowError('转台检查区域左/上边界必须小于右/下边界')
        if normalized.get('spin_speed',12)%1:raise WorkflowError('转台播放帧率必须是整数')
    if method=='min':
        if normalized.get('dark_threshold',20)%1:raise WorkflowError('孤立暗点差异必须为整数码值')
        if normalized.get('dark_robust')=='isolated' and normalized.get('dark_pixel_mode','source')!='source':
            raise WorkflowError('空间孤立暗点保护需要整像素来源模式')
    if method=='max':
        if (normalized.get('trail_meter_left',0)>=normalized.get('trail_meter_right',1) or
                normalized.get('trail_meter_top',0)>=normalized.get('trail_meter_bottom',1)):
            raise WorkflowError('星轨测光区域左/上边界必须小于右/下边界')
    if method == 'average':
        if (normalized.get('meter_left',0)>=normalized.get('meter_right',1) or
                normalized.get('meter_top',0)>=normalized.get('meter_bottom',1)):
            raise WorkflowError('测光区域的左/上边界必须小于右/下边界')
    if method == 'deflicker':
        if (normalized.get('meter_left',.2) >= normalized.get('meter_right',.8) or
                normalized.get('meter_top',.2) >= normalized.get('meter_bottom',.8)):
            raise WorkflowError('测光区域的左/上边界必须小于右/下边界')
        if normalized.get('smoothing_window',7) % 2 != 1:
            raise WorkflowError('亮度平滑窗口必须是奇数整数')
    return normalized


# Editing uses its own versioned recipe; legacy algorithm settings stay stable.
EDIT_PARAMETERS = []
for key, label, group, low, high, step, unit, help_text in [
    ('exposure', '曝光', '基本', -5., 5., .01, 'EV', '以档位调整光量。+1 EV 对应两倍线性光量，适合修正整体明暗。'),
    ('contrast', '对比度', '基本', -100, 100, 1, '', '调整中间调的明暗差异。提高增强层次，降低柔化反差。'),
    ('highlights', '高光', '基本', -100, 100, 1, '', '调整较亮区域，降低可保留天空与反光处的层次。'),
    ('shadows', '阴影', '基本', -100, 100, 1, '', '调整暗部亮度。提高时同时观察背景噪声。'),
    ('whites', '白色色阶', '基本', -100, 100, 1, '', '调整最亮区域的范围，配合直方图检查亮部截断。'),
    ('blacks', '黑色色阶', '基本', -100, 100, 1, '', '调整最暗区域的深度，保留暗部纹理。'),
    ('temperature', '色温偏移', '色彩', -100, 100, 1, '', '相对输入白平衡调整冷暖。负值偏蓝，正值偏暖。'),
    ('tint', '色调', '色彩', -100, 100, 1, '', '沿绿色与洋红方向修正色偏。'),
    ('vibrance', '自然饱和度', '色彩', -100, 100, 1, '', '优先调整低饱和颜色，减少鲜艳颜色的过度增强。'),
    ('saturation', '饱和度', '色彩', -100, 100, 1, '', '统一调整颜色浓度。-100 为灰度。'),
]:
    EDIT_PARAMETERS.append(dict(key=key, label=label, group=group, type='number', default=0,
                                neutral=0, min=low, max=high, step=step, unit=unit,
                                precision=2 if step < 1 else 0, help=help_text,
                                presentation='number-slider'))


def get_edit_schema():
    return {'version': 1, 'working_space': 'linear-sRGB-float32', 'parameters': EDIT_PARAMETERS,
            'curve_channels': ['luminance', 'rgb', 'red', 'green', 'blue'],
            'mask_types': ['raster','brush', 'linear', 'radial', 'luminance', 'color'],
            'mask_operations': ['add', 'subtract', 'intersect']}


for _items in PARAMETERS.values():
    for _spec in _items:
        if _spec['type'] == 'number':
            _spec.setdefault('neutral', _spec['default'])
            _spec.setdefault('unit', '')
            _spec.setdefault('precision', max(0, len(str(_spec['step']).partition('.')[2].rstrip('0'))))


# Dedicated scene-linear paths are opt-in; existing max defaults remain stable.
PARAMETERS['max'] += [
    {'key':'trail_pipeline','label':'工作精度','type':'select','default':'legacy','choices':[{'value':'legacy','label':'兼容 8 位流程'},{'value':'linear','label':'32 位线性光'}],'help':'线性光保留 RAW、FITS 与高位深 TIFF 精度，输出线性 FITS 和 16 位成品。'},
    {'key':'trail_exposure','label':'曝光突变修正','type':'select','default':'off','choices':[{'value':'off','label':'关闭'},{'value':'limited','label':'有限修正'}],'help':'以局部中位趋势估计突变，限制修正幅度；渐变天光继续保留。'},
    {'key':'trail_max_ev','label':'最大曝光修正','type':'number','default':.3,'min':.05,'max':.5,'step':.05,'unit':'EV','help':'限制单帧修正幅度。较大的修正可能改变星色和轨迹亮度。'},
    {'key':'trail_background','label':'天空背景控制','type':'number','default':0,'min':0,'max':1,'step':.05,'help':'抑制后续帧相对首帧的背景增亮；暮光序列建议保持为零。'},
    {'key':'trail_highlights','label':'高光保护','type':'number','default':.7,'min':0,'max':1,'step':.05,'help':'仅显示副本使用最大通道共同RGB柔肩，保留颜色比例；0为共同范围限制。线性FITS不做高光映射，饱和原片无法恢复。'},
    {'key':'trail_tiff_encoding','label':'无ICC的TIFF输入编码','type':'select','default':'srgb','choices':[
        {'value':'srgb','label':'sRGB显示编码'},{'value':'linear','label':'已确认线性sRGB'}],
     'help':'只控制无ICC的TIFF。RAW按相机白平衡线性解码，FITS保持线性，带ICC的TIFF按配置文件解释。'},
    *[{'key':'trail_meter_'+key,'label':'星轨测光区域'+label,'type':'number','default':default,'min':0,'max':1,'step':.01,
        'help':'使用未裁切工作图中的稳定天空/背景，避免亮星和移动灯光；不对齐恒星。'}
        for key,label,default in [('left','左',0.),('top','上',0.),('right','右',1.),('bottom','下',1.)]],
    {'key':'trail_stage','label':'线性星轨处理阶段','type':'select','default':'render','choices':[
        {'value':'preview','label':'先检查线性星轨与显示候选'},{'value':'render','label':'直接导出线性星轨'}],
        'help':'检查来源、高光和轨迹间断后确认；可单独选择整数裁切，复用已保存的线性及显示像素。'},
]
PARAMETERS['astro_stack'] = [
    {'key':'astro_mode','label':'天文流程','type':'select','default':'milkyway','choices':[{'value':'milkyway','label':'银河 · 星点配准降噪'},{'value':'deep_sky','label':'深空 · Siril 校准堆栈'}],'help':'银河使用星点相似变换，地景在相机坐标平均；深空在去马赛克前完成暗场、平场校准。'},
    {'key':'astro_sigma','label':'异常像素阈值','type':'number','default':3,'min':2,'max':5,'step':.1,'unit':'σ','help':'依据配准后的像素噪声分布剔除异常值。提高阈值可保留更多微弱星点。','depends_on':{'key':'astro_mode','value':'milkyway','reason':'银河流程使用此阈值；Siril 采用固定可复现的 Winsorized 3σ。'}},
    {'key':'sky_boundary','label':'天空下边界','type':'number','default':1,'min':0,'max':1,'step':.01,'help':'按画面高度选择天空范围。1 表示全天空；地景位于边界下方。复杂轮廓可使用手工天空蒙版。','depends_on':{'key':'astro_mode','value':'milkyway','reason':'银河配准需要天空范围；深空使用完整星野。'}},
]
PARAMETERS['astro_stack'] += [
    {'key':'deep_sky_stage','label':'深空堆叠阶段','type':'select','default':'render','choices':[
        {'value':'preview','label':'先检查实际配准亮场'},{'value':'render','label':'直接堆叠已通过配准的亮场'}],
     'help':'检查亮场的配准名单、参考帧与有效区域，选择保留亮场和裁切后开始堆叠。',
     'depends_on':{'key':'astro_mode','value':'deep_sky','reason':'深空校准与星点配准后检查。'}},
    {'key':'siril_star_roundness','label':'Siril最小星点圆度','type':'number','default':.5,'min':.2,'max':.9,'step':.05,
     'help':'沿用Siril默认0.5；轻微拖长星点可试0.4，降低会接受更细长的候选，需检查配准。仍要求至少12对星点，不启用relax。',
     'depends_on':{'key':'astro_mode','value':'deep_sky','reason':'仅控制Siril星点检测。'}},
    {'key':'siril_star_sigma','label':'Siril星点检测阈值','type':'number','default':1.,'min':.1,'max':5.,'step':.1,
     'help':'相对于估计背景噪声的检测阈值；降低可能发现弱星，也增加假星风险。每次重置Siril检测设置，避免继承外部GUI偏好。',
     'depends_on':{'key':'astro_mode','value':'deep_sky','reason':'仅控制Siril星点检测。'}},
    {'key':'siril_normalization','label':'亮场归一化','type':'select','default':'add','choices':[
        {'value':'add','label':'仅匹配背景（同曝光推荐）'},
        {'value':'addscale','label':'背景与缩放（兼容旧版）'},
        {'value':'none','label':'关闭归一化'}],
     'help':'同曝光默认只平移背景，不因插值后的噪声差异缩放星点强度。背景与缩放保留旧方式，但可能改变星点通量；关闭时保留帧间背景差异。几何参考保留，剔除该帧后以首个所选亮场作归一化参考。',
     'depends_on':{'key':'astro_mode','value':'deep_sky','reason':'深空亮场堆叠前的归一化。'}},
]

# A calibrated linear stack can be inspected and re-rendered with astro_stretch
# without repeating Siril calibration. Ordinary photo/landscape paths stay off.
for _method, _background_default in [('astro_stack', 'auto'), ('astro_stretch', 'off')]:
    PARAMETERS[_method] += [
        {'key':'background_mode','label':'线性背景处理','type':'select','default':_background_default,'choices':[
            {'value':'off','label':'关闭 · 保留线性背景'}, {'value':'auto','label':'自动背景中和 · 检查采样'},
            {'value':'region','label':'指定背景区域中和'}, {'value':'gradient','label':'一阶渐变扣除 · 检查模型'}],
         'help':'在线性拉伸前校正通道背景差。自动采样时避开星云区域。'},
    ]
    for _key, _label, _default in [('left','背景左边界',0.), ('top','背景上边界',0.),
                                   ('right','背景右边界',.2), ('bottom','背景下边界',.2)]:
        PARAMETERS[_method].append({'key':'background_'+_key,'label':_label,'type':'number','default':_default,
            'min':0,'max':1,'step':.01,'presentation':'number-slider','group':'背景','neutral':_default,'precision':2,
            'help':'以图像宽高比例指定无星云、无亮星的有效背景；至少选择 8×8 像素。',
            'depends_on':{'key':'background_mode','value':'region','reason':'选择指定背景区域中和后可调整。'}})
    PARAMETERS[_method][-5].update(presentation='select',group='背景')
    if _method == 'astro_stack':
        PARAMETERS[_method][-5]['depends_on']={'key':'astro_mode','value':'deep_sky','reason':'深空在线性校准后处理中使用；银河和地景保留原背景。'}
    _denoise = {'key':'astro_denoise_strength','label':'线性降噪强度','type':'number',
        'default':.65 if _method == 'astro_stack' else 0.,'min':0,'max':1,'step':.05,
        'presentation':'number-slider','group':'降噪','neutral':0.,'precision':2,
        'help':'在背景修正后的线性 RGB 上抑制细尺度噪声，共同保护亮星和强边缘。0 关闭；检查微弱星云是否损失。原始、背景修正、降噪 FITS 分别保留；重复处理降噪结果时建议设为 0。'}
    if _method == 'astro_stack':
        _denoise['depends_on']={'key':'astro_mode','value':'deep_sky','reason':'仅在深空校准堆栈后使用；银河和地景保留原处理。'}
    PARAMETERS[_method].append(_denoise)
for method in ['max','astro_stack']:
    for descriptor in PARAMETERS[method]:
        descriptor.setdefault('presentation','select' if descriptor['type']=='select' else 'number-slider')
        descriptor.setdefault('group','处理')
        if descriptor['type']=='number':
            descriptor.setdefault('neutral',descriptor['default']);descriptor.setdefault('unit','');descriptor.setdefault('precision',2)
for descriptor in PARAMETERS['max']:
    if descriptor['key'] in {'trail_exposure','trail_background','trail_highlights','trail_tiff_encoding','trail_stage'} or descriptor['key'].startswith('trail_meter_'):
        descriptor['depends_on']={'key':'trail_pipeline','value':'linear','reason':'选择 32 位线性光后启用。'}
    if descriptor['key']=='trail_max_ev':descriptor['depends_on']={'key':'trail_exposure','value':'limited','reason':'开启有限曝光修正后启用。'}
