"""Generate a stable machine-readable algorithm registry and short agent PRDs."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps' / 'engine'))
from photorecipelab.catalog import get_catalog  # noqa: E402

SPECS = {
'precision_average': ('同构图 RAW 连拍或用户确认的线性 16-bit TIFF / 2–200 张','rawpy 使用 gamma=1、相机白平衡、输出16位；float64 均值；原子缓存；16-bit TIFF + SDR 预览','TIFF 线性传递函数需要明确用户确认，不能自动配准或仿造 ICC；不提供完整 RAW 色彩校准','输出线性光 16-bit TIFF、正确 sRGB 显示预览、逐文件精度来源和 SHA256 缓存状态'),
'hdr_fusion': ('曝光包围照片 / 2–7 张','ECC或MTB对齐，线性/高位深融合通路另立任务','动态叶片、鬼影与饱和像素必须给出可检查结果','输出 SDR 融合图及配准报告，移动物体不允许出现大块双边重影'),
'focus': ('同构图不同焦点照片 / 8–100 张','焦点区域可信度图、焦点呼吸校正、边缘遮挡混合','透明表面、主体移动、不同倍率需给出失败原因','输出景深扩展图及每层获选的可信度可视化'),
'moon': ('月面同倍率连拍或视频提帧 / 20–1000 帧','帧质量选择、月面局部特征配准、多点局部堆栈','过曝或大幅视宁度扰动要降低可信度，禁止虚构细节','输出堆栈照片与最佳帧比例及位移质量曲线'),
'median': ('固定场景时间序列 / 5–50 张','配准、遮挡变化检测、稳健中位数恢复','始终被遮挡的区域需告知不可恢复','输出背景恢复图与遮挡覆盖率估计'),
'average': ('固定机位连续序列 / 8–100 张','同构图配准、时间均值，保留可控运动模糊','光照变化、曝光漂移与动态鬼影','输出模拟长曝光及帧平均强度参数'),
'max': ('固定机位连续夜景 / 20–500 张','逐像素亮度最大值，支持静态背景保护','不得先对齐星星本身以致抹掉轨迹','输出光轨图并支持热像素移除'),
'panorama': ('相邻视角有足够重叠的照片 / 3–40 张','关键点配对、单应与相机估计、自动接缝、投影选择','视差、低纹理和动态主体必须诊断','输出无明显接缝的全景图、位姿和相邻匹配统计'),
 'timeslice': ('同一视角跨时间序列 / 6–50 张','按EXIF顺序排序、校正细微偏移、按分区拼接','时间顺序错乱和光线突然跳变','输出时间切片图，切片方向与宽度可设置'),
 'timelapse': ('间隔照片 / 24–3000 张','自然排序、视频帧率控制、可选稳定化与视频编码','连续帧尺寸和曝光不一致','输出可播放 MP4，并报告实际帧数与时长'),
 'spin360': ('物体环绕角度序列 / 24–144 张','旋转顺序整理、主体居中、按拖动显示对应帧','不是三维网格，不应虚构背面','输出可离线运行的交互式 HTML 及照片包'),
 'colmap3d': ('具有视差的重叠多视角照片 / 40–500 张','COLMAP外部工具分阶段SfM、注册统计与点云预览','仅纯旋转、镜面或玻璃场景应拒绝虚假成功','输出真实稀疏 PLY 和相机注册率；后续网格为独立能力'),
 'denoise': ('同曝光静态场景连拍 / 8–100 张','保守配准、截尾均值与运动区域剔除','细节变化和噪声导致过平滑','输出去噪图、参考图以及噪声评估'),
 'frame_select': ('同一主体高速连拍 / 10–2000 帧','局部清晰度排序、主体特征与帧质量分数','纯全局拉普拉斯不可作为唯一选帧依据','输出排序CSV、保留帧压缩包、阈值及解释'),
 'min': ('同构图序列 / 3–50 张','逐像素最暗值并提供异常像素保护','曝光差异会使结果整体发暗','输出暗值图，展示受影响像素占比'),
 'motion_trail': ('静态背景加运动主体序列 / 6–40 张','估计稳健背景、运动差分蒙版、多帧主体叠加','遮挡与主体接触边缘需减少重影','输出运动序列合成与背景蒙版'),
 'gradient_blend': ('固定机位日夜多时刻照片 / 6–50 张','曝光与时序排序、渐变权重、过渡区掩模','强烈天气变化及运动主体可能有接缝','输出连续光影过渡图与可编辑过渡位置'),
 'deflicker': ('延时摄影序列 / 24–3000 帧','提取中位亮度曲线、平滑异常峰值、按比例校正','真实日夜变化不应被过度抹平','输出去闪烁视频及前后亮度曲线'),
 'clahe': ('单张JPEG或RAW解码预览','在亮度通道内执行受限局部直方图均衡','高ISO纹理/噪声及色彩偏移','输出增强图，并在100%视图验证噪声放大'),
 'astro_stretch': ('天文校准后的图像 / 1 张','非线性亮度压缩、背景黑点和亮星保护','不能把单帧拉伸称为完整深空堆栈校正','输出拉伸结果并标注校准前置要求'),
 'channel_align': ('有彩色星点边缘偏差图 / 1 张','以G通道为参考，RGB各通道做有限平移配准','放大倍率与非线性色差不在当前能力范围','输出RGB校正图与估计的平移量'),
 'photo_cull': ('混合人像和连续拍摄照片 / 2–500 张','按时间/感知哈希分组，结合主体清晰度曝光评估','不是审美模型，不能删除原件或主观过度筛选','输出分组、评分依据、保留建议及可撤销选择'),
 'deblur': ('轻微拖影或细节欠锐化照片 / 1 张','保守锐化优先，方向已知时可选择实验性运动去卷积','严重失焦及欠采样不能恢复真实丢失细节','输出补偿图和放大对比，振铃伪影必须有提示'),
}

OUT = ROOT / 'docs' / 'prompts' / 'algorithms'
OUT.mkdir(parents=True, exist_ok=True)
modules = []
for info in get_catalog():
    mid=info['id']
    src, pipeline, risk, ac=SPECS[mid]
    status='external-required' if mid=='colmap3d' else 'legacy-implemented'
    record={'id':mid,'name':info['title'],'category':info['category'],'min_photos':int(info['min']),
            'status':status,'quality':'beta','input':src,'output_hint':ac,
            'shot_guidance':info['tips'],'preflight_checks':info['check'],
            'parameters_contract':'apps/engine/photorecipelab/operations.py::validate_parameters'}
    modules.append(record)
    body=(f'# {info["title"]} · `{mid}`\n\n'
          f'**产品目标**：{info["subtitle"]}。\n\n'
          f'**输入**：{src}。\n\n'
          f'**实现提示词**：基于当前 Python 引擎与统一 Studio 属性面板，完成：{pipeline}。'
          f'使用统一任务队列、可取消作业、非破坏性导出；适当缓存中间结果，不得写入原始照片。\n\n'
          f'**风险与边界**：{risk}。\n\n'
          f'**验收标准**：{ac}；提供至少一个真实授权样本、一个合成可重复测试和一个明确失败案例。'
          f'更新 `/api/catalog` 元数据、参数验证、质量报告与操作说明。\n\n'
          f'**当前状态**：{status}；当前旧引擎代码存在不代表专业级画质。\n')
    (OUT / f'{mid}.md').write_text(body,encoding='utf8')

(ROOT / 'packages' / 'contracts' / 'algorithms.json').write_text(json.dumps({'schema_version':'1.0','modules':modules},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print('wrote',len(modules),'module PRDs')
