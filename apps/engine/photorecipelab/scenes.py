"""Deterministic, versioned scene analysis. No network or model inference."""
from __future__ import annotations
import json
from pathlib import Path
import cv2
import numpy as np
from .task_control import checkpoint
from .parameters import get_parameter_schema, validate_parameters

VERSION = 'scene-rules-1'
GROUPS = [
    ('trails','星轨与车轨',['max'],'固定机位、完整顺序；星轨保留相机坐标。'),
    ('astro','银河与深空',['astro_stack','astro_stretch','channel_align'],'星空序列；深空需要同相机校准组。'),
    ('lunar','月面细节',['moon','frame_select'],'同次拍摄的月面连拍，短曝光。'),
    ('hdr','高反差风光与室内',['hdr_fusion'],'同构图的真实包围曝光。'),
    ('macro','微距与静物景深',['focus'],'固定构图、焦点逐步移动的序列。'),
    ('motion','人流与运动',['median','min','motion_trail'],'固定机位，动态主体经过不同位置。'),
    ('water','水流与云层',['average'],'固定机位、连续曝光。'),
    ('time','日落与日夜变化',['timeslice','gradient_blend','timelapse','deflicker'],'完整时序，保留自然光线变化。'),
    ('burst','高感与高精度合成',['denoise','precision_average'],'同曝光连拍，优先 RAW。'),
    ('photo','照片精修与筛选',['develop','clahe','deblur','super_resolution','photo_cull'],'单张照片或同场景连拍。'),
    ('geometry','全景、环绕与重建',['panorama','spin360','colmap3d'],'全景需重叠视野；环绕与重建需真实多视角。'),
]


def catalog():
    return {'version':VERSION,'items':[{'id':i,'title':title,'methods':methods,'requirements':description}
        for i,title,methods,description in GROUPS]}


def scene_for(method):
    return next((i for i,_,methods,_ in GROUPS if method in methods),None)


def analyze(paths, method, scene_id, parameters=None):
    from .operations import read_image, WORKFLOWS, WorkflowError
    if scene_id != scene_for(method):
        raise WorkflowError('当前模块与场景不匹配，请重新选择场景')
    if len(paths) < WORKFLOWS[method]['min']:
        raise WorkflowError('素材数量不足，请补充同场景照片')
    frames=[];previous=None;shapes=set();warnings=[];errors=[]
    for index,path in enumerate(paths):
        checkpoint(f'分析素材 {index+1}/{len(paths)} · {path.name}')
        try:
            image=read_image(path,640);gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY).astype(np.float32)/255
            shapes.add(round(image.shape[1]/image.shape[0],3))
            smooth=cv2.GaussianBlur(gray,(0,0),1)
            noise=float(np.median(np.abs(gray-smooth))/.6745)
            sharp=float(cv2.Laplacian(np.uint8(gray*255),cv2.CV_32F).var())
            median=float(np.median(gray));q=np.quantile(gray,[.01,.5,.95,.99])
            movement=float(np.mean(np.abs(gray-previous))) if previous is not None and previous.shape==gray.shape else None
            peaks=(gray-cv2.GaussianBlur(gray,(0,0),2))>max(.025,noise*4)
            labels,_,stats,_=cv2.connectedComponentsWithStats(np.uint8(peaks))
            stars=int(sum(1 for v in stats[1:] if 1<=v[cv2.CC_STAT_AREA]<=80))
            frames.append({'index':index,'file':path.name,'median':round(median,5),'p01':round(float(q[0]),5),
                'p95':round(float(q[2]),5),'p99':round(float(q[3]),5),'clipped_fraction':round(float(np.mean(gray>=.995)),5),
                'noise_estimate':round(noise,5),'sharpness':round(sharp,3),'motion':None if movement is None else round(movement,5),
                'point_candidates':stars})
            if float(np.mean(gray>=.995))>.15:warnings.append(f'{path.name}：高光溢出超过 15%，建议换用较短曝光')
            if median<.005:warnings.append(f'{path.name}：画面接近全黑，请检查曝光或 FITS 线性显示')
            previous=gray
        except Exception as exc:
            errors.append({'file':path.name,'index':index,'reason':str(exc),'next_step':'移出此素材或重新导入可读取的照片'})
    if errors:
        raise WorkflowError('；'.join(f"{e['file']}：{e['reason']}。{e['next_step']}" for e in errors))
    if len(shapes)>1 and method not in {'panorama','colmap3d','photo_cull','develop'}:
        raise WorkflowError('素材长宽比不一致，请检查序列或先统一尺寸')
    schema=get_parameter_schema().get(method,[])
    defaults={s['key']:s['default'] for s in schema}
    supplied=validate_parameters(method,parameters or {})
    manual={k:v for k,v in supplied.items() if v != defaults.get(k)}
    estimated={};reasons=[]
    def suggest(key,value,reason):
        spec=next((s for s in schema if s['key']==key),None)
        if not spec:return
        if spec['type']=='number':
            value=spec['min']+round((value-spec['min'])/spec['step'])*spec['step']
            value=round(max(spec['min'],min(spec['max'],value)),8)
        estimated[key]=value;reasons.append({'parameter':key,'value':value,'reason':reason,'manual_override':key in manual})
    noise=float(np.median([f['noise_estimate'] for f in frames]));motion=float(np.median([f['motion'] for f in frames if f['motion'] is not None] or [0]))
    sharp=np.array([f['sharpness'] for f in frames]);levels=np.array([f['median'] for f in frames])
    if method=='develop':
        from .editing import srgb_to_linear
        middle=float(srgb_to_linear(np.array(levels[0])));highlight=float(srgb_to_linear(np.array(frames[0]['p99'])))
        exposure=float(np.clip(min(np.log2(.18/max(.005,middle)),np.log2(.98/max(.01,highlight))),-2,2))
        reasons.append({'parameter':'exposure','value':round(exposure,2),'reason':'中间调显示亮度建议；请确认主体与高光','manual_override':False})
    if method=='hdr_fusion':suggest('ghost_threshold',.1,'先匹配各通道曝光响应，再检查彩色运动与饱和区；降低阈值可检出更弱变化')
    if method in {'frame_select','moon','photo_cull'}:
        keep=float(np.clip(np.mean(sharp>=np.median(sharp)*.8),.25,.85))
        suggest('moon_fraction' if method=='moon' else 'retain',keep,'依据清晰度分布保留稳定帧')
    if method=='denoise':
        suggest('trim_fraction',.2 if len(frames)>=8 else .1,'结合帧数限制去极值强度')
        suggest('clip_sigma',3 if noise>.015 else 2.5,'噪声较高时采用更宽的异常阈值')
    if method=='motion_trail':suggest('threshold',max(12,noise*255*5),'依据高频残差估计运动阈值，避免噪声形成轨迹')
    if method=='median':suggest('background_threshold',max(12,noise*255*5),'依据噪声估计背景稳定阈值')
    if method=='clahe':
        suggest('contrast_mix',.5 if noise>.02 else .75,'高频残差偏高时减少局部对比增强')
        suggest('shadow_protect',.8 if noise>.02 else .6,'暗部残差越高，保护强度越大')
    if method=='deblur':suggest('strength',.35 if noise>.02 else .55,'控制噪声放大与边缘振铃')
    if method=='deflicker':suggest('max_correction_ev',.3,'限制曝光修正，保留日夜变化')
    if method=='max':
        suggest('startrail_pixel_mode','luminance','整像素择亮保留星色')
        if 'trail_pipeline' in defaults:suggest('trail_pipeline','linear','在线性浮点工作图中保留高位深')
        # Sudden exposure steps are distinguished from gradual twilight trends.
        ev=np.log2(np.maximum(levels,.005));steps=np.diff(ev)
        jumps=[i+1 for i,v in enumerate(steps) if abs(v)>.35 and (i==0 or abs(v-np.median(steps[max(0,i-2):i+3]))>.25)]
        for i in jumps:warnings.append(f'{paths[i].name}：检测到突变 {steps[i-1]:+.2f} EV；检查相机曝光，渐变天光保持原样')
    if method=='hdr_fusion' and np.ptp(levels)<.025:warnings.append('各帧曝光差异较小，请确认包含真实包围曝光')
    if method in {'max','average','median','motion_trail','min'} and motion>.2:warnings.append('帧间差异较大，请确认机位固定；光照变化也会提高差异指标')
    params={**defaults,**supplied,**estimated,**manual}
    return {'version':VERSION,'scene_id':scene_id,'method':method,'frames':frames,'parameters':params,
        'reasons':reasons,'manual_overrides':manual,'excluded':[],'warnings':warnings,
        'metrics':{'noise_estimate':round(noise,5),'motion':round(motion,5),'brightness_span':round(float(np.ptp(levels)),5)},
        'analysis_note':'缩略图统计采用确定性规则；高频残差包含纹理，星点候选不代表天文配准成功。'}


def save_report(report, destination):
    path=Path(destination)/'scene_analysis.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
