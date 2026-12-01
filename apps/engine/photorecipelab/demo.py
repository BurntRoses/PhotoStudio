"""Locally generated teaching sequences; no license issues, no fake 'real photography'."""
from pathlib import Path
import cv2
import numpy as np
from .image_io import imwrite

SUPPORTED = {'hdr_fusion','focus','moon','median','average','max','panorama','timeslice','timelapse','spin360','denoise','frame_select','min','motion_trail','gradient_blend','deflicker','clahe','astro_stretch','channel_align','photo_cull','deblur'}


def create_demo(method: str, folder: Path) -> list[Path]:
    if method not in SUPPORTED:
        raise ValueError('这个模式暂不提供内置演示素材')
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261011)
    h, w = 420, 620
    y, x = np.mgrid[:h, :w]
    # Landscapes are synthetic, intentionally distinct from photographic source files.
    sky = np.stack([90+30*y/h, 92+70*y/h, 100+100*y/h], axis=2)
    base = np.uint8(np.clip(sky, 0, 255))
    ridge = 240 + 27*np.sin(x/55)+11*np.cos(x/19)
    base[y > ridge] = (57, 87, 74)
    ridge2 = 310 + 23*np.sin((x+45)/42)
    base[y > ridge2] = (39, 57, 47)
    cv2.circle(base, (480, 95), 37, (200, 240, 255), -1, cv2.LINE_AA)
    for k in range(20):
        xx = int(rng.integers(10,w-10)); yy=int(rng.integers(310, h))
        cv2.line(base, (xx, yy), (xx-4, yy-16), (31, 66, 42), 2)
    paths = []
    n = {'hdr_fusion':5,'focus':8,'moon':16,'median':8,'average':16,'max':16,'panorama':5,'timeslice':12,'timelapse':36,'spin360':32,'denoise':8,'frame_select':9,'min':7,'motion_trail':10,'gradient_blend':8,'deflicker':36,'clahe':1,'astro_stretch':1,'channel_align':1,'photo_cull':10,'deblur':1}[method]
    for i in range(n):
        im = base.copy()
        if method in ('hdr_fusion','timeslice','timelapse','deflicker','gradient_blend'):
            factor = ([.35,.55,.85,1.15,1.7][i] if method=='hdr_fusion' else .3+1.25*i/max(1,n-1)+(.10*(-1)**i if method=='deflicker' else 0))
            im = np.uint8(np.clip(im.astype(np.float32)*factor,0,255))
        elif method in ('median','motion_trail'):
            px = 14+(i*67)%w
            cv2.rectangle(im,(px,280),(px+39,372),(45,51,210),-1)
            cv2.circle(im,(px+19,268),16,(78,130,220),-1)
        elif method in ('average','denoise','frame_select','photo_cull'):
            if method in ('denoise','frame_select','photo_cull'):
                im=np.uint8(np.clip(im.astype(float)+rng.normal(0, 5+i*(1 if method in ('frame_select','photo_cull') else 0), im.shape),0,255))
            else:
                # Flowing diagonal light bands demonstrate temporal averaging.
                for s in range(-2,7):
                    px= (s*110+i*13)%760-80
                    cv2.line(im,(px,280),(px+70,415),(205,205,240),5,cv2.LINE_AA)
        elif method in ('max','min'):
            if method=='max': im[:] = (5,9,13)
            for j in range(16):
                xx=int((j*97+21)%w); yy=int((j*43+51)%h)
                cv2.circle(im,(xx, yy), 1,(170,170,180),-1)
            cv2.line(im,(60+i*11,260-i*3),(66+i*11,260-i*3),(255,210,170),3,cv2.LINE_AA)
        elif method=='focus':
            blurred=cv2.GaussianBlur(im,(0,0),6)
            center=(i+.5)*w/n
            weight=np.clip(1-np.abs(np.arange(w)[None,:]-center)/(w/3),0,1)
            weight=weight[...,None]
            im=np.uint8(im.astype(float)*weight+blurred.astype(float)*(1-weight))
        elif method=='moon':
            im[:] = (7,10,12)
            cv2.circle(im,(310+i%3-1,210+(i//3)%3-1),122,(152,169,174),-1,cv2.LINE_AA)
            for j in range(15):
                px=int(310+90*np.cos(j*2.4)); py=int(210+90*np.sin(j*2.4))
                cv2.circle(im,(px,py),8+(j%3)*4,(132,151,155),2,cv2.LINE_AA)
            im=np.uint8(np.clip(im.astype(float)+rng.normal(0,5,im.shape),0,255))
        elif method=='panorama':
            # Each frame overlaps in a 1240px wide scene.
            if i==0:
                wide = np.tile(base,(1,3,1))
                wide[:,w:,:]=np.clip(wide[:,w:,:].astype('int16')+[5,0,-5],0,255).astype('uint8')
            im=wide[:,int(i*0.37*w):int(i*0.37*w)+w].copy()
        elif method=='spin360':
            im[:]=(228,227,223)
            cv2.ellipse(im,(310,350),(125,23),0,0,360,(194,191,187),-1,cv2.LINE_AA)
            angle=2*np.pi*i/n
            cx=int(310+24*np.sin(angle)); wid=int(72+35*abs(np.cos(angle)))
            cv2.rectangle(im,(cx-wid,120),(cx+wid,325),(68,106,147),-1)
            cv2.circle(im,(cx,110),36,(77,132,188),-1,cv2.LINE_AA)
            cv2.line(im,(cx,155),(cx+int(45*np.cos(angle)),155),(240,240,236),7,cv2.LINE_AA)
        if method=='deblur': im=cv2.GaussianBlur(im,(0,0),1.1)
        if method=='clahe': im=cv2.convertScaleAbs(im, alpha=.62, beta=28)
        elif method=='astro_stretch': im=cv2.convertScaleAbs(im,alpha=.13,beta=2)
        elif method=='channel_align':
            blue,green,red=cv2.split(im)
            red=cv2.warpAffine(red,np.float32([[1,0,5],[0,1,-2]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
            blue=cv2.warpAffine(blue,np.float32([[1,0,-4],[0,1,2]]),(w,h),borderMode=cv2.BORDER_REFLECT_101)
            im=cv2.merge((blue,green,red))
        out = folder/f'{i:04d}.png'
        if not imwrite(out,im):
            raise ValueError('无法写入演示素材')
        paths.append(out)
    return paths
