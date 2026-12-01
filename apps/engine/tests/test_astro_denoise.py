"""Linear astronomical noise, signal and stage-output regressions."""
import json

import cv2
import numpy as np
import pytest
from astropy.io import fits

from photorecipelab.astro_denoise import linear_multiscale_denoise
from photorecipelab.astro_background import neutralize_background
from photorecipelab.editing import read_working
from photorecipelab.operations import WorkflowError, run_workflow


def synthetic_scene(seed=91):
    rng=np.random.default_rng(seed)
    image=np.full((400,256,3),.003,np.float32)
    image[:,128:]=.02
    image[195:199,125:131]=.8
    image += rng.normal(0,.0005,image.shape).astype(np.float32)
    image[:10]=0
    return image


def test_linear_denoise_reduces_quiet_noise_and_preserves_signal():
    source=synthetic_scene(); original=source.copy()
    result,report=linear_multiscale_denoise(source,strength=.65)
    assert result.dtype==np.float32 and result.shape==source.shape
    assert np.std(result[20:80,:100]) < np.std(source[20:80,:100])*.4
    assert np.mean(result[:,128,0]-result[:,127,0]) > np.mean(source[:,128,0]-source[:,127,0])*.98
    assert result[197,128,0] > .79
    assert np.all(result[:10]==0)
    np.testing.assert_array_equal(source,original)
    assert report['applied'] and report['noise_reduction_proxy_ratio_rgb'][0]>.7
    np.testing.assert_allclose(report['estimated_noise_rgb'],.0005,rtol=.06)


def test_faint_diffuse_signal_and_star_aperture_flux_are_retained():
    y,x=np.mgrid[:256,:320].astype(np.float32)
    nebula=np.exp(-((x-210)**2+(y-145)**2)/800)[...,None]*np.float32([.0006,.0002,.0004])
    star=np.exp(-((x-80)**2+(y-80)**2)/4)[...,None]*np.float32([.04,.025,.015])
    truth=np.float32(.003)+nebula+star
    source=truth+np.random.default_rng(194).normal(0,.0005,truth.shape).astype(np.float32)
    result,_=linear_multiscale_denoise(source)
    assert np.mean((result-truth)**2) < np.mean((source-truth)**2)*.12
    # 11x11 encloses >99.99% of this Gaussian star, without a large sky-noise
    # aperture whose individual realization need not remain unchanged.
    np.testing.assert_allclose(result[75:86,75:86].sum(axis=(0,1)),
                               source[75:86,75:86].sum(axis=(0,1)),atol=.001)
    region=(slice(130,160),slice(195,225))
    np.testing.assert_allclose((result[region]-.003).mean(axis=(0,1)),
                               nebula[region].mean(axis=(0,1)),atol=.00006)
    np.testing.assert_allclose(result[region].mean(axis=(0,1)),source[region].mean(axis=(0,1)),atol=.00001)
    assert result[80,80,0] >= source[80,80,0]*.99


def test_star_aperture_has_no_systematic_flux_increase():
    y,x=np.mgrid[:128,:160].astype(np.float32)
    star=np.exp(-((x-80)**2+(y-64)**2)/4)[...,None]*np.float32([.04,.025,.015])
    changes=[]
    for seed in range(24):
        source=.003+star+np.random.default_rng(seed).normal(0,.0005,star.shape).astype(np.float32)
        result,_=linear_multiscale_denoise(source)
        changes.append((result[54:75,70:91]-source[54:75,70:91]).sum(axis=(0,1)))
    assert np.max(np.abs(np.mean(changes,axis=0))/star.sum(axis=(0,1))) < .01


def test_stripes_match_transposed_filtering_including_mask_edges():
    # Transposition moves both the stripe seams and the zero-mask edge; identical
    # output proves complete context and normalized padding at the original seams.
    source=synthetic_scene();source[171:213,35:57]=0
    result,_=linear_multiscale_denoise(source)
    transposed,_=linear_multiscale_denoise(source.transpose(1,0,2))
    np.testing.assert_allclose(result,transposed.transpose(1,0,2),rtol=0,atol=1e-8)


def test_zero_padding_does_not_pull_valid_background_towards_black():
    source=np.full((400,256,3),.003,np.float32)
    source+=np.random.default_rng(123).normal(0,.0003,source.shape).astype(np.float32)
    source[:,120:]=0
    result,_=linear_multiscale_denoise(source)
    assert abs(float(result[20:-20,119].mean())-.003)<.00005
    assert np.all(result[:,120:]==0)


def test_zero_strength_is_exact_and_does_not_estimate_noise(monkeypatch):
    import photorecipelab.astro_denoise as module
    monkeypatch.setattr(module,'_noise_estimate',lambda *a:pytest.fail('zero strength must bypass estimation'))
    source=synthetic_scene();result,report=linear_multiscale_denoise(source,strength=0)
    np.testing.assert_array_equal(result,source)
    assert report['applied'] is False


@pytest.mark.parametrize('shape',[(1,1,3),(2,8,3),(10,10,3)])
def test_small_constant_and_empty_signal_are_exact_noops(shape):
    for value in [0.,-.003,.003]:
        source=np.full(shape,value,np.float32)
        result,report=linear_multiscale_denoise(source)
        np.testing.assert_array_equal(result,source)
        assert not report['applied']


@pytest.mark.parametrize('value',[-.01,1.01,float('nan'),True])
def test_strength_bounds(value):
    with pytest.raises(ValueError):linear_multiscale_denoise(synthetic_scene(),strength=value)


@pytest.mark.parametrize('source',[np.zeros((8,8),np.float32),np.zeros((0,8,3),np.float32),
                                   np.zeros((8,8,3),np.uint16),np.full((8,8,3),np.nan,np.float32)])
def test_invalid_linear_input_rejected(source):
    with pytest.raises(ValueError):linear_multiscale_denoise(source)


def test_can_cancel_between_stripes():
    from photorecipelab.task_control import WorkflowCancelled,task_context
    def callback(message):
        if message=='线性天文降噪 384/400 行':
            raise WorkflowCancelled('cancel test')
    with task_context(callback),pytest.raises(WorkflowCancelled):
        linear_multiscale_denoise(synthetic_scene())


def test_fits_reprocessing_keeps_background_and_denoised_outputs_separate(tmp_path):
    source=tmp_path/'source.fits';rgb=synthetic_scene()
    fits.writeto(source,np.moveaxis(rgb,-1,0));before=source.read_bytes()
    dest=tmp_path/'out'
    manifest=run_workflow('astro_stretch',[source],dest,max_edge=0,
                          parameters={'background_mode':'auto','astro_denoise_strength':.65})
    corrected,_=neutralize_background(rgb)
    denoised,_=linear_multiscale_denoise(corrected)
    saved_background,_=read_working(dest/'astro_background_corrected.fits')
    saved_denoised,_=read_working(dest/'astro_denoised.fits')
    np.testing.assert_array_equal(saved_background,corrected)
    np.testing.assert_array_equal(saved_denoised,denoised)
    assert not np.array_equal(saved_background,saved_denoised)
    assert source.read_bytes()==before
    assert {'astro_denoised.fits','astro_background_corrected.fits'}<=set(manifest['outputs'])
    # The display is made from the exact denoised linear data being exported.
    from photorecipelab.tonal_quality import astro_asinh_linear
    from photorecipelab.editing import linear_to_srgb
    display,_,_=astro_asinh_linear(denoised,strength=8,normalization='percentile')
    expected=np.uint8(np.clip(linear_to_srgb(display)[...,::-1]*255+.5,0,255))
    np.testing.assert_array_equal(cv2.imread(str(dest/'astro_stretch.png')),expected)
    report=json.loads((dest/'astro_stretch_report.json').read_text())
    assert report['denoise']['input_stage']=='background_corrected'


def test_display_jpeg_linear_denoise_request_is_rejected(tmp_path):
    path=tmp_path/'source.jpg';cv2.imwrite(str(path),np.full((32,32,3),64,np.uint8))
    with pytest.raises(WorkflowError,match='线性天文降噪'):
        run_workflow('astro_stretch',[path],tmp_path/'out',parameters={'astro_denoise_strength':.5})


def test_parameter_keys_unique_and_defaults_match_workflow():
    from photorecipelab.parameters import get_parameter_schema
    for mode,specs in get_parameter_schema().items():
        keys=[s['key'] for s in specs]
        assert len(keys)==len(set(keys)),mode
    assert next(s for s in get_parameter_schema()['astro_stack'] if s['key']=='astro_denoise_strength')['default']==.65
    assert next(s for s in get_parameter_schema()['astro_stretch'] if s['key']=='astro_denoise_strength')['default']==0


def test_api_preflight_rejects_display_input_and_describes_linear_precision(tmp_path,monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    api=importlib.import_module('photorecipelab.app')
    jpeg=tmp_path/'display.jpg';cv2.imwrite(str(jpeg),np.full((32,32,3),64,np.uint8))
    linear=tmp_path/'linear.fits';fits.writeto(linear,np.moveaxis(synthetic_scene(),-1,0))
    monkeypatch.setattr(api,'SETS',{
        '0123456789abcdef':{'kind':'upload','paths':[jpeg]},
        '1123456789abcdef':{'kind':'upload','paths':[linear]}})
    client=TestClient(api.app)
    settings=json.dumps({'astro_denoise_strength':.65})
    r=client.get('/api/import/0123456789abcdef/check',params={'method':'astro_stretch','parameters':settings})
    assert r.status_code==200 and not r.json()['ready']
    assert any('线性天文降噪' in error for error in r.json()['errors'])
    r=client.get('/api/import/1123456789abcdef/check',params={'method':'astro_stretch','parameters':settings})
    assert r.status_code==200 and r.json()['ready']
    assert any('32 位线性浮点' in note for note in r.json()['warnings'])
    assert not any('至 8 位' in note for note in r.json()['warnings'])


def test_correlated_noise_is_measured_per_band_not_as_white_noise():
    noise=np.random.default_rng(87).normal(0,.0008,(256,320,3)).astype(np.float32)
    source=.003+cv2.GaussianBlur(noise,(0,0),sigmaX=.9)
    result,report=linear_multiscale_denoise(source)
    assert np.std(result-.003)<np.std(source-.003)*.6
    assert max(report['strong_support_fraction'])<.25
    assert abs(float(result.mean()-source.mean()))<1e-6
