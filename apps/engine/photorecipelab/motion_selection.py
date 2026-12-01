"""Fixed-reference appearance selection, not semantic or identity tracking.

OpenCV masked normalized correlation; no learned weights or adaptive template.
Independent matches cannot establish identity across sparse photographs.
"""
from __future__ import annotations

import cv2
import numpy as np


def normalized_rect(region, width, height):
    if (len(region) != 4 or not all(np.isfinite(v) and 0 <= v <= 1 for v in region)
            or region[0] >= region[2] or region[1] >= region[3]):
        raise ValueError('运动检测或参考主体范围无效')
    left, top, right, bottom = region
    return (int(left*width), int(top*height), int(np.ceil(right*width)), int(np.ceil(bottom*height)))


class ReferenceSelector:
    """Translation-only appearance matches at <=960px, source masks at full size."""

    def __init__(self, images, background, *, frame, region, allowed, threshold, confidence, valid_mask=None):
        self.frame = frame
        self.confidence = confidence
        self.height, self.width = images[0].shape[:2]
        self.rect = normalized_rect(region, self.width, self.height)
        x0, y0, x1, y1 = self.rect
        a0, b0, a1, b1 = allowed
        if x0 < a0 or y0 < b0 or x1 > a1 or y1 > b1:
            raise ValueError('参考主体框必须位于运动检测范围内')
        scale = min(1., 960/max(self.height, self.width))
        self.size = (round(self.width*scale), round(self.height*scale))
        self.sx, self.sy = self.size[0]/self.width, self.size[1]/self.height
        self.search = (round(a0*self.sx), round(b0*self.sy), round(a1*self.sx), round(b1*self.sy))
        self.anchor = (round(x0*self.sx), round(y0*self.sy), round(x1*self.sx), round(y1*self.sy))
        ax0, ay0, ax1, ay1 = self.anchor
        if min(ax1-ax0, ay1-ay0) < 6:
            raise ValueError('参考主体框过小：960px 匹配预览中每边至少需要 6px')
        source = self._resize(images[frame])
        bg = self._resize(background)
        self.template = source[ay0:ay1, ax0:ax1].astype(np.float32)
        self.mask = np.uint8(np.max(np.abs(self.template-bg[ay0:ay1, ax0:ax1].astype(np.float32)), axis=2) > threshold)
        if valid_mask is not None:
            observed=self._resize(np.float32(valid_mask>0))>=1.-1e-6
            self.mask &= observed[ay0:ay1,ax0:ax1]
        foreground = self.template[self.mask > 0]
        if len(foreground) < 12 or float(np.sqrt(np.mean(np.var(foreground, axis=0)))) < 4:
            raise ValueError('参考主体框没有足够的运动纹理；请框紧主体或选择另一帧')

    def _resize(self, image):
        return image if image.shape[1::-1] == self.size else cv2.resize(image, self.size, interpolation=cv2.INTER_AREA)

    def select(self, image, motion_mask, index, *, valid_mask=None):
        if index == self.frame:
            return self.rect, {'status': 'reference', 'score': 1., 'rect': list(self.rect)}
        x0, y0, x1, y1 = self.search
        search = self._resize(image)[y0:y1, x0:x1].astype(np.float32)
        scores = cv2.matchTemplate(search, self.template, cv2.TM_CCOEFF_NORMED, mask=self.mask)
        scores[~np.isfinite(scores)] = -1
        # Static lookalikes are not motion. Require half of the reference's
        # moving support to be moving here too, before comparing match peaks.
        moving = cv2.resize(np.float32(motion_mask > 0), self.size, interpolation=cv2.INTER_AREA)[y0:y1, x0:x1]
        support = cv2.matchTemplate(moving, self.mask.astype(np.float32), cv2.TM_CCORR)/float(self.mask.sum())
        scores[support < .5] = -1
        if valid_mask is not None:
            observed=np.float32(self._resize(np.float32(valid_mask>0))[y0:y1,x0:x1]>=1.-1e-6)
            coverage=cv2.matchTemplate(observed,self.mask.astype(np.float32),cv2.TM_CCORR)
            scores[coverage<self.mask.sum()-.5]=-1
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        detail = {'status': 'below_confidence', 'score': round(float(score), 5), 'rect': None}
        if score < self.confidence:
            return None, detail
        th, tw = self.mask.shape
        # Suppress overlapping placements of this same patch, then test the
        # next independent peak. Similar simultaneous subjects need review.
        scores[max(0,y-th):y+th+1, max(0,x-tw):x+tw+1] = -1
        second = float(scores.max())
        detail['second_score'] = round(second, 5)
        if score-second < .06:
            detail['status'] = 'ambiguous'
            return None, detail
        px, py = round((x+x0)/self.sx), round((y+y0)/self.sy)
        rx0, ry0, rx1, ry1 = self.rect
        rect = (px, py, min(self.width, px+rx1-rx0), min(self.height, py+ry1-ry0))
        detail.update(status='matched', rect=list(rect))
        return rect, detail
