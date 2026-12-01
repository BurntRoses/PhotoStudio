"""Generate synthetic examples for checking the local UI. No real photography required.

Run: python examples/make_demo_data.py
Then import files from each generated subfolder in the PhotoRecipeLab UI.
"""
from pathlib import Path

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parent/'generated'
ROOT.mkdir(parents=True, exist_ok=True)
rng=np.random.default_rng(2026)
h,w=480,720
base=rng.integers(35,175,(h,w,3), dtype=np.uint8)
base=cv2.GaussianBlur(base,(3,3),0)
cv2.putText(base, 'SAMPLE 2026',(85,95),cv2.FONT_HERSHEY_SIMPLEX,1.8,(220,220,220),3)

for name in ('hdr','tourist_removal','time_slice','focus'):
    (ROOT/name).mkdir(exist_ok=True)

for i, ev in enumerate((.38, .72, 1.0, 1.38, 1.9)):
    sample=np.clip(base.astype('float32')*ev,0,255).astype('uint8')
    cv2.imwrite(str(ROOT/'hdr'/f'{i:04d}.png'),sample)

for i in range(5):
    sample=base.copy()
    x=25+i*125
    cv2.rectangle(sample,(x,240),(x+55,390),(10,50,245),-1)
    cv2.imwrite(str(ROOT/'tourist_removal'/f'{i:04d}.png'),sample)

for i, ev in enumerate((.3,.5,.8,1.0,1.3,1.65)):
    sample=np.clip(base.astype('float32')*ev,0,255).astype('uint8')
    cv2.imwrite(str(ROOT/'time_slice'/f'{i:04d}.png'),sample)

# Artificially varying focus bands; this tests interface and algorithms, not macro quality.
blur=cv2.GaussianBlur(base,(0,0),7)
for i in range(6):
    center=(i+.5)*w/6
    focus=np.clip(1-np.abs(np.arange(w)[None,:]-center)/(w/2),0,1)
    focus=np.repeat(focus,h,axis=0).astype('float32')[:,:,None]
    img=(focus*base+(1-focus)*blur).astype('uint8')
    cv2.imwrite(str(ROOT/'focus'/f'{i:04d}.png'),img)

print(f'Synthetic sample folders ready: {ROOT}')
