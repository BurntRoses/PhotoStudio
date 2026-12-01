"""Quality-aware exposure and focus fusion; original independent implementation.

The spatial masks are diagnostics, not ground-truth segmentation. These
algorithms work on 8-bit display-referred inputs; calibrated RAW/HDR pipelines
are separate roadmap items.
"""
from __future__ import annotations

import cv2
import numpy as np
from .task_control import checkpoint


from .hdr_quality import exposure_fusion


def _focus_noise_variance(image: np.ndarray, valid_mask: np.ndarray | None = None) -> np.ndarray:
    """Robust per-channel high-pass noise proxy, sampled without resizing.

    The separable [1,-2,1] x [1,-2,1] kernel has white-noise gain 6.
    At most 65,536 locations retain their original immediate neighbours;
    resizing would change the noise spectrum. Texture can bias this estimate.
    """
    h, w = image.shape[:2]
    if min(h, w) < 5:
        return np.zeros(3, np.float32)
    stride = max(1, int(np.ceil(np.sqrt((h-4)*(w-4)/65536))))
    residual = np.zeros_like(image[2:h-2:stride, 2:w-2:stride], dtype=np.float32)
    for dy, wy in [(-1, 1), (0, -2), (1, 1)]:
        for dx, wx in [(-1, 1), (0, -2), (1, 1)]:
            residual += (wy*wx)*image[2+dy:h-2+dy:stride, 2+dx:w-2+dx:stride].astype(np.float32)
    if valid_mask is not None:
        # Only measured 3x3 neighborhoods may inform the noise estimate.
        valid=cv2.erode(valid_mask,np.ones((3,3),np.uint8))[2:h-2:stride,2:w-2:stride]>0
        residual=residual[valid]
        if not residual.size:return np.zeros(3,np.float32)
        sigma=np.median(np.abs(residual),axis=0)/(6*.67448975*255.)
    else:
        sigma = np.median(np.abs(residual), axis=(0, 1)) / (6*.67448975*255.)
    return sigma*sigma


def _focus_response(image: np.ndarray, smoothing: float,
                    noise: np.ndarray | None = None, noise_field=None) -> tuple[np.ndarray, float]:
    # Colour derivatives preserve isoluminant red/green or blue/yellow detail
    # that disappears in an 8-bit grayscale proxy. Process one channel at a
    # time rather than retaining another float RGB burst.
    if noise is None:
        noise = _focus_noise_variance(image)
    energy = np.zeros(image.shape[:2], np.float32)
    derivative, unit = np.float32([1, -2, 1]), np.float32([1])
    for channel in range(3):
        signal = cv2.GaussianBlur(image[..., channel].astype(np.float32)/255., (5, 5), .55)
        dx = cv2.sepFilter2D(signal, -1, derivative, unit)
        dy = cv2.sepFilter2D(signal, -1, unit, derivative)
        np.square(dx, out=dx)
        np.square(dy, out=dy)
        dx += dy
        energy += dx
        del signal, dx, dy
    energy *= 1/3
    local = cv2.GaussianBlur(energy, (0, 0), max(.6, smoothing*.5))
    gaussian = cv2.getGaussianKernel(5, .55).ravel()
    differentiated = np.convolve(gaussian, derivative)
    gain = 2*np.sum(differentiated*differentiated)*np.sum(gaussian*gaussian)
    # Two times the expected noise response rejects weak random peaks without
    # dividing by noise (which would favour a clean but defocused frame).
    if noise_field is None:
        np.maximum(local - 2*gain*float(noise.mean()), 0, out=local)
    else:
        h, w = local.shape
        for y in range(4):
            for x in range(4):
                part = local[y*h//4:(y+1)*h//4, x*w//4:(x+1)*w//4]
                np.maximum(part - 2*gain*float(noise_field[y, x].mean()), 0, out=part)
    return local, float(noise.mean())


def _focus_shared_derivatives(channel: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    signal = cv2.GaussianBlur(channel.astype(np.float32)/255.,(5,5),.55)
    derivative, unit = np.float32([1, -2, 1]), np.float32([1])
    return (cv2.sepFilter2D(signal, -1, derivative, unit),
            cv2.sepFilter2D(signal, -1, unit, derivative))


def _focus_shared_rgb(reference,image,sigma,*,stripe_rows=128):
    """Average RGB derivative covariance, bounded halo and plane buffers.

    Reference-only mode returns its RGB energy. Covariance is a focus cue,
    not independence evidence: correlated noise can agree across frames too.
    """
    h,w=reference.shape[:2];result=np.empty((h,w),np.float32)
    # Float Gaussian automatic support <= ceil(4*sigma) each side, plus
    # 2px preblur and 1px derivative support. True image edges use OpenCV's
    # original reflect101 behavior; synthetic stripe edges are discarded.
    halo=int(np.ceil(4*sigma))+3
    for y in range(0,h,stripe_rows):
        checkpoint('检查原尺寸RGB共同焦点结构')
        end=min(h,y+stripe_rows);lo=max(0,y-halo);hi=min(h,end+halo)
        shared=np.zeros((hi-lo,w),np.float32)
        for channel in range(3):
            rx,ry=_focus_shared_derivatives(reference[lo:hi,:,channel])
            if image is None:shared+=rx*rx+ry*ry
            else:
                dx,dy=_focus_shared_derivatives(image[lo:hi,:,channel]);shared+=rx*dx+ry*dy
        shared*=1/3
        result[y:end]=cv2.GaussianBlur(shared,(0,0),sigma)[y-lo:end-lo]
    return result


def _focus_consistency(winner: np.ndarray, frames: int) -> np.ndarray:
    """Remove isolated decisions using categorical, not numeric, neighbours."""
    if min(winner.shape) < 3:
        return winner
    result = winner.copy()
    if frames > 8:
        # A strict majority of nine labels must also be their numeric median.
        # The median is ONLY a candidate: require five matching neighbours,
        # otherwise keep the original label. This is independent of source
        # numbering, and avoids scanning the whole image once per input frame.
        # medianBlur replicates its border, so explicitly reflect the halo and
        # discard that outer row/column to match the categorical box filter.
        h, w = winner.shape
        for y in range(0, h, 128):
            checkpoint('清理焦点来源离散点')
            end = min(h, y + 128)
            halo = winner[max(0, y-1):min(h, end+1)]
            padded = cv2.copyMakeBorder(halo, int(y == 0), int(end == h),
                                       1, 1, cv2.BORDER_REFLECT_101)
            candidate = cv2.medianBlur(padded, 3)[1:-1, 1:-1]
            support = np.zeros(candidate.shape, np.uint8)
            for dy in range(3):
                for dx in range(3):
                    support += padded[dy:dy+end-y, dx:dx+w] == candidate
            np.copyto(result[y:end], candidate, where=support >= 5)
        return result
    # For small stacks a few native box filters cost less than verifying nine
    # neighbours. Both paths implement exactly the same categorical rule.
    for index in range(frames):
        support = cv2.boxFilter((winner == index).astype(np.uint8), cv2.CV_16U,
                               (3, 3), normalize=False, borderType=cv2.BORDER_REFLECT_101)
        # A strict majority is unique. Thin three-pixel lines are preserved;
        # taking a median of source indices depends on arbitrary input order.
        result[support >= 5] = index
    return result


def _focus_masks(images, valid_masks, reference_index):
    masks=[None]*len(images) if valid_masks is None else list(valid_masks)
    if len(masks)!=len(images):raise ValueError('焦点有效掩膜数量不匹配')
    for mask,image in zip(masks,images):
        if mask is not None and (not isinstance(mask,np.ndarray) or mask.shape!=image.shape[:2]
                or mask.dtype!=np.uint8 or not np.all((mask==0)|(mask==255))):
            raise ValueError('焦点有效掩膜需要同尺寸 0/255 uint8 图像')
    if masks[reference_index] is not None and not np.all(masks[reference_index]==255):
        raise ValueError('焦点几何参考帧必须全幅有效；请重新配准或先确认公共裁切')
    return [None if mask is None or np.all(mask==255) else mask for mask in masks]


def _focus_score_support(mask, radius):
    return cv2.erode(mask,np.ones((2*radius+1,2*radius+1),np.uint8))>0


def _focus_blend(images, winner, counts, levels, valid_masks=None):
    """Same Laplacian weights and equations, one source/colour at a time.

    RGB filtering is separable by colour. Keep the output coefficients planar
    so reconstruction also needs only one full-resolution float plane. Native
    C1/C3 float filter rounding can change the final quantized code by one.
    """
    active = np.flatnonzero(counts)
    if len(active) == 1 and (valid_masks is None or valid_masks[active[0]] is None):
        # A single complete source has unit weights at every pyramid level:
        # decomposition and reconstruction cancel. Copy the actual selected
        # bytes, including lazy photometric mapping, without float pyramids.
        image = images[active[0]]
        output = np.empty(image.shape, np.uint8)
        for y in range(0, image.shape[0], 128):
            checkpoint('复制唯一获选的完整焦点源')
            output[y:y+128] = image[y:y+128]
        return output
    planes=[[],[],[]];denominators=[]
    for index,image in enumerate(images):
        checkpoint(f'融合清晰区域 {index + 1}/{len(images)}')
        if counts[index]==0:continue
        mask=None if valid_masks is None else valid_masks[index]
        support=None;expanded_support=None
        if mask is not None:
            # Normalized convolution: missing warp samples never enter any
            # Gaussian or expanded lowpass, even at coarser pyramid levels.
            support=[mask.astype(np.float32)/255]
            for _ in range(levels):support.append(cv2.pyrDown(support[-1]))
            expanded_support=[np.maximum(cv2.pyrUp(support[l+1],
                dstsize=(support[l].shape[1],support[l].shape[0])),1e-7) for l in range(levels)]
        weights=[(winner==index).astype(np.float32)]
        for _ in range(levels):weights.append(cv2.pyrDown(weights[-1]))
        first=not denominators
        if first:denominators=list(weights)
        else:
            for denom,weight in zip(denominators,weights):denom+=weight
        for channel in range(3):
            checkpoint(f'融合焦点颜色通道 {channel+1}/3')
            g=[image[...,channel].astype(np.float32)/255.]
            if support is not None:g[0]*=support[0]
            for level in range(levels):
                if support is None:g.append(cv2.pyrDown(g[-1]))
                else:g.append(cv2.pyrDown(g[-1]*support[level])/np.maximum(support[level+1],1e-7))
            for level in range(levels+1):
                lap=g[level]
                if level<levels:
                    lowpass=g[level+1] if support is None else g[level+1]*support[level+1]
                    expanded=cv2.pyrUp(lowpass,dstsize=(lap.shape[1],lap.shape[0]))
                    if support is not None:expanded/=expanded_support[level]
                    cv2.subtract(lap,expanded,dst=lap)
                    del lowpass,expanded
                lap*=weights[level]
                if first:planes[channel].append(lap)
                else:planes[channel][level]+=lap
                g[level]=None
            del g,lap
        del weights,support,expanded_support
    for denom in denominators:np.maximum(denom,1e-7,out=denom)
    for layers in planes:
        for layer,denom in zip(layers,denominators):layer/=denom
    del layer,denom,layers
    denominators.clear()
    output=np.empty(images[0].shape,np.uint8)
    for channel,layers in enumerate(planes):
        checkpoint(f'重建焦点颜色通道 {channel+1}/3')
        result=layers.pop()
        while layers:
            layer=layers.pop()
            expanded=cv2.pyrUp(result,dstsize=(layer.shape[1],layer.shape[0]))
            expanded+=layer
            result=expanded
            del layer,expanded
        result*=255.
        result+=.5
        np.clip(result,0,255,out=result)
        output[...,channel]=result.astype(np.uint8)
        del result
    return output


def focus_fusion(images: list[np.ndarray], *, smoothing: float = 3.,
                 source_indices: bool = False, valid_masks=None,
                 reference_index: int = -1) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """Noise-aware colour detail selection with hard fine-scale source masks.

    Score RGB structure above an estimated noise floor. Keep original detail
    coefficients and blend low frequencies at source boundaries. Only one
    source/colour pyramid is resident at a time, independent of the frame count.
    `source_indices` returns lossless uint16 decisions for provenance; the
    default remains the legacy 8-bit display map. Neither map describes every
    source's contribution to the coarser blended frequencies.
    """
    if len(images) < 2 or len(images) > 200 or len({im.shape for im in images}) != 1:
        raise ValueError('焦点堆栈需要 2–200 张同尺寸图像')
    if not (1 <= smoothing <= 8):
        raise ValueError('smoothing 必须在 1–8')
    if any(im.dtype != np.uint8 or im.ndim != 3 or im.shape[2] != 3 or not im.size for im in images):
        raise ValueError('焦点融合需要同尺寸 8-bit BGR 图像')
    if (isinstance(reference_index,bool) or not isinstance(reference_index,(int,np.integer))
            or not -1<=reference_index<len(images)):
        raise ValueError('焦点几何参考帧序号无效')
    geometry_reference=len(images)//2 if reference_index==-1 else int(reference_index)
    masks=_focus_masks(images,valid_masks,geometry_reference)
    from .focus_photometry import match_brightness
    images,photometry=match_brightness(images,masks,geometry_reference)
    h, w = images[0].shape[:2]
    best = np.zeros((h, w), np.float32)
    second = np.zeros_like(best)
    winner = np.zeros((h, w), np.uint16)
    noise_estimates = []
    for index, image in enumerate(images):
        checkpoint(f'估计焦点噪声 {index + 1}/{len(images)}')
        noise_estimates.append(_focus_noise_variance(image,masks[index]))
    from .focus_noise import refine_noise
    noise_estimates, noise_report = refine_noise(images, masks, noise_estimates, geometry_reference)
    from .focus_local_noise import local_noise_fields
    noise_fields, local_noise_report = local_noise_fields(images, masks, noise_estimates)
    noises = [float(n.mean()) for n in noise_estimates]
    # Shared-detail and unmeasured fallback need a real full-frame anchor.
    complete=[i for i,mask in enumerate(masks) if mask is None]
    reference = min(complete,key=lambda i:noises[i])
    # Dense genuine texture can look like noise in a single-frame MAD proxy.
    # Rescue it only when its derivatives agree with a lower-noise frame and
    # exceed that frame's own detail by a 20% margin. Independent noise has
    # zero expected cross-frame covariance. This is a heuristic, not a sensor
    # noise calibration; shared/correlated noise remains a limitation.
    rescue = [n > max(4*noises[reference], (2/255.)**2) for n in noises]
    reference_energy = None
    shared_sigma = max(3., smoothing)
    score_radius=int(np.ceil(4*max(.6,smoothing*.5)))+3
    support_radii=[max(score_radius,int(np.ceil(4*shared_sigma))+3) if active else score_radius
                   for active in rescue]
    if any(rescue):
        reference_energy = _focus_shared_rgb(images[reference],None,shared_sigma)
    for index, (image, estimate) in enumerate(zip(images, noise_estimates)):
        checkpoint(f'评估彩色细节焦点 {index + 1}/{len(images)}')
        local, _ = _focus_response(image, smoothing, estimate, noise_fields[index])
        if rescue[index]:
            shared = _focus_shared_rgb(images[reference],image,shared_sigma)
            shared[shared < 1.2*reference_energy] = 0
            np.maximum(local, shared, out=local)
            del shared
        if masks[index] is not None:
            local[~_focus_score_support(masks[index],support_radii[index])]=0
        stronger = local > best
        np.maximum(second, local, out=second)
        np.copyto(second, best, where=stronger)
        winner[stronger] = index
        np.maximum(best, local, out=best)
        # Do not retain the previous full response and comparison mask while
        # allocating the next frame's derivatives or the consistency buffers.
        del local, stronger
    del reference_energy
    confidence = np.clip((best-second)/np.maximum(best, 1e-7)*255, 0, 255).astype(np.uint8)
    consistent = _focus_consistency(winner, len(images))
    for index,mask in enumerate(masks):
        if mask is not None:
            unavailable=(consistent==index)&~_focus_score_support(mask,support_radii[index])
            consistent[unavailable]=winner[unavailable]
    # A neighbour-corrected decision is not the measured sharpness maximum.
    confidence[consistent != winner] = 0
    winner = consistent
    unmeasured = best < 1e-8
    winner[unmeasured] = reference
    confidence[unmeasured] = 0
    counts = np.bincount(winner.ravel(), minlength=len(images))
    del best, second, consistent, unmeasured
    levels = max(1, min(5, int(np.floor(np.log2(max(2, min(h, w))))) - 4))
    output = _focus_blend(images,winner,counts,levels,masks)
    from .focus_detail import preserve_source_detail
    output, source_fidelity = preserve_source_detail(images, winner, confidence, output,
                                                     counts, masks, photometry)
    source_map = winner if source_indices else np.uint8(winner.astype(np.float32)*(255./(len(images)-1)))
    diagnostics = {'frames': len(images), 'levels': levels, 'mean_confidence': round(float(confidence.mean()) / 255., 5),
                   'fusion': 'noise-aware-rgb-laplacian-source-consistent-v8',
                   'source_fidelity': source_fidelity,
                   'photometric_alignment': photometry,
                   'source_pixel_counts': counts.tolist(),
                   'active_pyramid_sources': int(np.count_nonzero(counts)),
                   'noise_sigma_proxy_8bit': [round(255*np.sqrt(n), 4) for n in noises],
                   'noise_policy': 'two-times expected RGB derivative noise energy; temporal/global repeating-detail bounds plus qualified local repeating-detail bounds for regional noise',
                   'noise_estimation': noise_report,
                   'local_noise_estimation': local_noise_report,
                   'shared_detail_rescue_frames': [i for i, active in enumerate(rescue) if active],
                   'shared_detail_policy': 'mean RGB derivative covariance above 1.2x lower-noise RGB reference energy; haloed128-row evaluation',
                   'low_confidence_fraction': round(float((confidence < 26).mean()), 5),
                   'source_map_encoding': 'uint16 zero-based input index' if source_indices else 'round-down(index * 255 / (frames - 1)); display map',
                   'source_map_scope': 'finest-scale selection, not physical depth or all pyramid contributions',
                   'working_space': '8-bit display-referred BGR; no radiometric reconstruction',
                   'pyramid_storage': ('single-source128-row-byte-copy' if np.count_nonzero(counts)==1 else
                                       'one-source-and-one-colour-at-a-time; planar reconstruction'),
                   'warning': '低纹理、遮挡边缘、噪声与未覆盖的焦点仍需对照原帧检查'}
    if any(mask is not None for mask in masks):
        diagnostics.update(geometry_reference_index=geometry_reference,
            full_support_fallback_index=reference,
            geometric_valid_fraction=[1. if mask is None else float(np.count_nonzero(mask)/mask.size) for mask in masks],
            score_support_radius=support_radii,
            validity_policy='complete derivative/blur neighborhood; categorical changes rechecked; normalized source pyramids exclude all missing values',
            coverage_encoding='optional uint16 focus_coverage.tiff: geometrically valid input count, not sharpness or quality probability',
            geometric_warning='完整画幅的边缘可能只有少数焦点可用；公共裁切可减少缺测区，无法补回未拍到的清晰信息。')
    return output, source_map, confidence, diagnostics
