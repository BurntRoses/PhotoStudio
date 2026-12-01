"""Noise-adaptive, common-colour rejection of registered linear uint16 frames."""
from __future__ import annotations

from statistics import NormalDist
import numpy as np
from .task_control import checkpoint

MAD_NORMAL = 1.482602218505602


def _fit_signal_noise(signals, residuals):
    """Empirical affine variance, accepted only with broad tonal evidence.

    Paired differences cancel static texture. Intensity bins distinguish shot
    noise from a constant spatial floor; this is not a sensor calibration.
    A poor/flat fit keeps the existing spatial estimate for that colour.
    """
    if not signals:
        return [None]*3
    signal = np.concatenate(signals)
    residual = np.concatenate(residuals)
    models = []
    for channel in range(3):
        checkpoint('拟合16位信号相关噪声')
        level, difference = signal[:, channel], residual[:, channel]
        # Endpoint clipping violates the symmetric difference model. Exclude
        # those pairs from fitting, rather than interpreting a clipped tail as
        # a genuinely low sensor variance.
        usable = np.isfinite(level)
        level, difference = level[usable], difference[usable]
        bins = np.minimum((level/4096).astype(np.int32), 15)
        points = []
        for index in np.unique(bins):
            selected = bins == index
            count = int(np.count_nonzero(selected))
            if count < 256:
                continue
            values = difference[selected]
            sigma = np.median(np.abs(values-np.median(values)))*(MAD_NORMAL/np.sqrt(2))
            if sigma > 0:
                points.append((np.median(level[selected]), sigma*sigma, count))
        if len(points) < 3:
            models.append(None)
            continue
        x, variance, count = np.asarray(points, np.float64).T
        # Variance estimates have relative sampling error. Weight by sqrt(N)
        # / variance so bright bins cannot dominate the dark read-noise floor.
        weight = np.sqrt(count)/variance
        design = np.column_stack((x, np.ones_like(x)))
        slope, offset = np.linalg.lstsq(design*weight[:, None], variance*weight, rcond=None)[0]
        if offset < 0:
            offset = 0.
            slope = np.sum(weight*weight*x*variance)/np.sum(weight*weight*x*x)
        predicted = slope*x+offset
        relative_error = np.abs(predicted-variance)/variance
        r_squared = 1-np.sum((predicted-variance)**2)/max(1e-12, np.sum((variance-variance.mean())**2))
        if (np.ptp(x) < 2048 or slope <= 0 or predicted[-1] < 2*predicted[0]
                or r_squared < .85 or np.median(relative_error) > .2 or relative_error.max() > .35):
            models.append(None)
            continue
        models.append({'variance_slope_dn': float(slope), 'variance_offset_dn2': float(offset),
                       'signal_range_dn': np.quantile(level, [.005, .995]).tolist(),
                       'r_squared': float(r_squared), 'maximum_relative_bin_error': float(relative_error.max()),
                       'supported_bins': len(points), 'sample_count': int(len(level))})
    return models


def estimate_temporal_noise(frames, validity=None):
    """Bounded native patches; adjacent-pair MAD / sqrt(2), per colour.

    Local pair medians remove a constant offset, not scene motion. Residual
    misregistration, changing texture, correlated noise and occlusion can bias
    this floor; it is an empirical code-value estimate, not camera calibration.
    """
    h,w=frames[0].shape[:2];ny=min(8,max(1,h//64));nx=min(8,max(1,w//64))
    grid=np.full((ny,nx,3),np.nan,np.float32);pairs=np.unique(np.linspace(0,len(frames)-2,min(5,len(frames)-1),dtype=int))
    records=[];signals=[];residuals=[]
    for gy in range(ny):
        for gx in range(nx):
            ph=min(64,h//ny);pw=min(64,w//nx)
            y=min(h-ph,max(0,round((gy+.5)*h/ny-ph/2)));x=min(w-pw,max(0,round((gx+.5)*w/nx-pw/2)))
            estimates=[]
            for p in pairs:
                checkpoint('估计原尺寸16位时域噪声')
                first=frames[p][y:y+ph,x:x+pw].astype(np.float32)
                second=frames[p+1][y:y+ph,x:x+pw].astype(np.float32)
                diff=second-first
                valid=np.ones((ph,pw),bool) if validity is None else validity[p][y:y+ph,x:x+pw]&validity[p+1][y:y+ph,x:x+pw]
                values=diff[valid]
                if len(values)>=32:
                    centre=np.median(values,axis=0)
                    estimates.append(np.median(np.abs(values-centre),axis=0)*(MAD_NORMAL/np.sqrt(2)))
                    # At most 8*8*5*512 RGB observations, independent of image
                    # dimensions and stack length. Copy the subsample so views
                    # do not retain every full 64px patch until fitting.
                    stride=max(1,int(np.ceil(len(values)/512)))
                    levels=((first+second)*.5)[valid][::stride].copy()
                    clipped=((first==0)|(first==65535)|(second==0)|(second==65535))[valid][::stride]
                    levels[clipped]=np.nan
                    signals.append(levels);residuals.append(values[::stride]-centre)
            if estimates:grid[gy,gx]=np.median(estimates,axis=0)
            records.append({'rect':[x,y,pw,ph],'usable_pairs':len(estimates)})
    reliable=np.all(np.isfinite(grid),axis=2)
    replacement=np.median(grid[reliable],axis=0) if np.any(reliable) else np.zeros(3,np.float32)
    grid[~reliable]=replacement
    return grid,{'method':'native-adjacent-pair-centred-MAD-over-sqrt2','grid_size':[nx,ny],
        'sigma_dn_by_colour':grid.tolist(),'pairs':[[int(p),int(p+1)] for p in pairs],
        'signal_variance_models':_fit_signal_noise(signals,residuals),
        'signal_variance_policy':'per-colour affine variance only with >=3 populated bins, >=2048DN span, >=2x variance range and validated residual fit; no extrapolation beyond sampled .5-99.5% signal range',
        'samples':records,'unsupported_cells':int(np.count_nonzero(~reliable)),
        'unsupported_policy':'median reliable cell; zero if no reliable cell; temporal MAD and one-DN threshold remain',
        'limits':'empirical linear-code floor, not calibrated shot/read noise; scene motion, correlation and interpolation can bias it'}


def _noise_stripe(grid,y,end,width,height):
    # OpenCV-style half-pixel bilinear coordinates, without a full HxWx3 map.
    ny,nx=grid.shape[:2]
    xs=np.clip((np.arange(width,dtype=np.float64)+.5)*nx/width-.5,0,nx-1)
    ys=np.clip((np.arange(y,end,dtype=np.float64)+.5)*ny/height-.5,0,ny-1)
    x0=xs.astype(int);x1=np.minimum(x0+1,nx-1);wx=(xs-x0).astype(np.float32)[None,:,None]
    y0=ys.astype(int);y1=np.minimum(y0+1,ny-1);wy=(ys-y0).astype(np.float32)[:,None,None]
    top=grid[y0[:,None],x0[None,:]]*(1-wx)+grid[y0[:,None],x1[None,:]]*wx
    bottom=grid[y1[:,None],x0[None,:]]*(1-wx)+grid[y1[:,None],x1[None,:]]*wx
    return top*(1-wy)+bottom*wy


def robust_mean16(frames, *, validity=None, clip_sigma=3.0,
                  noise_floor_dn=None, memory_budget_mb=96,
                  output=None, contribution_output=None):
    """Adaptive row stripes, float64 sums, one shared accept mask for all RGB.

    Explicit noise_floor_dn retains a caller-specified residual threshold;
    otherwise a bounded local temporal-difference estimate supplies the floor.
    Inconsistent medians fall back to one nearest real valid RGB observation.
    """
    n=len(frames)
    if not 5<=n<=200:raise ValueError('稳健 16 位合成需要 5–200 帧')
    if not (1.5<=clip_sigma<=6 and (noise_floor_dn is None or 0<noise_floor_dn<=2048)):
        raise ValueError('稳健合成的异常阈值越界')
    shape=frames[0].shape
    if len(shape)!=3 or shape[2]!=3 or any(f.shape!=shape or f.dtype!=np.uint16 for f in frames):
        raise ValueError('稳健合成需要相同尺寸的三通道 uint16 帧')
    if validity is not None and (len(validity)!=n or any(m.shape!=shape[:2] or m.dtype!=bool for m in validity)):
        raise ValueError('有效区域蒙版与帧不匹配')
    height,width=shape[:2]
    if memory_budget_mb<16 or not np.isfinite(memory_budget_mb):raise ValueError('稳健合成内存预算不足 16 MiB')
    rows=min(128,max(1,int(memory_budget_mb*1024**2)//max(1,n*width*3*24)))
    if output is None:output=np.empty(shape,np.uint16)
    if output.dtype!=np.uint16 or output.shape!=shape:raise ValueError('输出缓冲区必须是同尺寸 uint16')
    if contribution_output is not None and (len(contribution_output)!=2 or any(a.dtype!=np.uint16 or a.shape!=shape[:2] for a in contribution_output)):
        raise ValueError('贡献输出必须是同尺寸 uint16 计数')
    grid,noise_report=estimate_temporal_noise(frames,validity) if noise_floor_dn is None else (None,None)
    # Bonferroni: common RGB rejection has at most the requested scalar normal
    # tail probability under the noise model; no channel-independence claim.
    marginal_sigma=NormalDist().inv_cdf(1-(1-NormalDist().cdf(clip_sigma))/3)
    accepted=available=fallback_pixels=discarded=0;sigma_total=0.
    for y in range(0,height,rows):
        checkpoint('按共同RGB掩膜计算16位稳健平均')
        end=min(height,y+rows);stack=np.stack([f[y:end] for f in frames],dtype=np.float32)
        geometry=np.ones((n,end-y,width),bool) if validity is None else np.stack([m[y:end] for m in validity])
        if not np.all(np.any(geometry,axis=0)):raise ValueError('部分像素不存在有效来源帧')
        all_valid=bool(np.all(geometry))
        centre=np.median(stack,axis=0) if all_valid else np.nanmedian(np.where(geometry[...,None],stack,np.nan),axis=0)
        floor=_noise_stripe(grid,y,end,width,height) if grid is not None else None
        if floor is not None:
            for channel,model in enumerate(noise_report['signal_variance_models']):
                if model is None:continue
                signal=centre[...,channel]
                low,high=model['signal_range_dn']
                supported=(signal>=low)&(signal<=high)
                predicted=np.sqrt(np.maximum(0,signal*model['variance_slope_dn']+model['variance_offset_dn2']))
                np.copyto(floor[...,channel],predicted,where=supported)
        keep=geometry.copy();distance=np.zeros(geometry.shape,np.float32);sigma=np.zeros((end-y,width),np.float32)
        for channel in range(3):
            residual=np.abs(stack[...,channel]-centre[None,...,channel])
            local=(np.median(residual,axis=0) if all_valid else np.nanmedian(np.where(geometry,residual,np.nan),axis=0))*MAD_NORMAL
            sigma=np.maximum(sigma,local)
            threshold=np.maximum(1,marginal_sigma*np.maximum(local,floor[...,channel])) if floor is not None else np.maximum(noise_floor_dn,clip_sigma*local)
            keep &= residual<=threshold[None]
            distance=np.maximum(distance,residual/threshold[None])
        sigma_total+=float(sigma.sum(dtype=np.float64))
        count=keep.sum(axis=0);geometric_count=geometry.sum(axis=0)
        fallback=count<np.ceil(geometric_count/2)
        if np.any(fallback):
            nearest=np.argmin(np.where(geometry,distance,np.inf),axis=0)
            fy,fx=np.nonzero(fallback);keep[:,fy,fx]=False;keep[nearest[fy,fx],fy,fx]=True
            count[fallback]=1
        fused=np.einsum('nhwc,nhw->hwc',stack,keep,dtype=np.float64,optimize=False)/count[...,None]
        output[y:end]=np.uint16(np.clip(fused+.5,0,65535))
        if contribution_output is not None:
            contribution_output[0][y:end]=count;contribution_output[1][y:end]=geometric_count
        fallback_pixels+=int(np.count_nonzero(fallback));available+=int(geometric_count.sum());accepted+=int(count.sum())
        discarded+=int(np.count_nonzero(geometry&~keep))
    return output,{'algorithm':'common-RGB-noise-adaptive-MAD-mean16-v3','frames':n,'clip_sigma':float(clip_sigma),
        'marginal_colour_sigma':marginal_sigma,'noise_floor_dn':noise_floor_dn,'noise_estimation':noise_report,
        'minimum_residual_threshold_dn':1. if noise_floor_dn is None else float(noise_floor_dn),
        'adaptive_stripe_rows':rows,'memory_budget_mb':float(memory_budget_mb),
        'rejected_observation_fraction':round(discarded/max(1,available),6),
        'fallback_to_median_pixel_fraction':0.,'fallback_to_source_pixel_fraction':round(fallback_pixels/(width*height),6),
        'mean_temporal_sigma_dn':round(sigma_total/(width*height),3),
        'mean_accepted_observations':accepted/(width*height),
        'limits':'Common-channel acceptance is not a colour calibration or background probability; majority occlusion, exposure variation and unregistered motion remain ambiguous'}
