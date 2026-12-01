import numpy as np
import pytest
import tifffile
from PIL import Image
from photorecipelab.editing import (validate_recipe,render,srgb_to_linear,linear_to_srgb,
    mask_alpha,develop,read_working,convert_icc,srgb_profile,curve_lut)
from photorecipelab.operations import WorkflowError


def test_linear_exposure_and_identity():
    a=np.random.default_rng(40).uniform(.01,.4,(16,20,3)).astype(np.float32)
    np.testing.assert_array_equal(render(a,validate_recipe()),a)
    np.testing.assert_allclose(render(a,validate_recipe({'adjustments':{'exposure':1}})),a*2,rtol=1e-6)
    np.testing.assert_allclose(srgb_to_linear(linear_to_srgb(a)),a,atol=1e-6)


@pytest.mark.parametrize('recipe',[
 {'adjustments':{'exposure':float('nan')}},{'adjustments':{'wrong':1}},
 {'curves':{'rgb':[[0,0],[0,1]]}},{'masks':[{'components':[{'type':'unknown'}]}]},
 {'version':2},{'masks':[{'components':[{'type':'brush','strokes':[[[float('nan'),.5]]]}]}]},
])
def test_invalid_recipe(recipe):
    with pytest.raises(WorkflowError):validate_recipe(recipe)


def test_mask_composition_and_locality():
    a=np.full((30,40,3),.1,np.float32)
    r=validate_recipe({'masks':[{'components':[{'type':'linear','start':[.3,.5],'end':[.7,.5]}],
                               'adjustments':{'exposure':1}}]})
    b=render(a,r)
    np.testing.assert_allclose(b[:,0],a[:,0]);np.testing.assert_allclose(b[:,-1],a[:,-1]*2)
    r['masks'][0]['invert']=True
    c=render(a,r);np.testing.assert_allclose(c[:,0],a[:,0]*2)


def test_icc_float_and_16bit_export(tmp_path):
    encoded=np.random.default_rng(4).integers(0,65535,(32,32,3),dtype=np.uint16)
    tifffile.imwrite(tmp_path/'in.tif',encoded,photometric='rgb',iccprofile=srgb_profile())
    rgb,meta=read_working(tmp_path/'in.tif')
    assert meta['source_bit_depth']==16 and rgb.dtype==np.float32
    develop(tmp_path/'in.tif',tmp_path/'out')
    result=tifffile.imread(tmp_path/'out/develop.tiff')
    assert np.max(np.abs(result.astype(int)-encoded.astype(int)))<=4
    with Image.open(tmp_path/'out/develop.png') as im:assert im.info['icc_profile']
    np.testing.assert_allclose(convert_icc(encoded/65535,srgb_profile()),encoded/65535,atol=3e-5)


def test_monotone_curve_has_no_overshoot():
    lut=curve_lut([[0,0],[.2,.05],[.7,.85],[1,1]])
    assert np.all(np.diff(lut)>=0) and lut[0]==0 and lut[-1]==1


def test_curve_input_endpoints_clip_without_extrapolation():
    points=[[.1,.05],[.4,.3],[.8,.9]]
    recipe=validate_recipe({'curves':{'rgb':points}})
    lut=curve_lut(recipe['curves']['rgb'],1001)
    np.testing.assert_allclose(lut[:101],.05,atol=1e-7)
    np.testing.assert_allclose(lut[800:],.9,atol=1e-7)
    assert np.all(np.diff(lut)>=0)
    encoded=np.linspace(0,1,1001,dtype=np.float32)[None,:,None].repeat(3,axis=2)
    output=linear_to_srgb(render(srgb_to_linear(encoded),recipe))
    np.testing.assert_allclose(output[0,:,0],lut,atol=3e-5)
    # Existing recipes with closely spaced points continue to load.
    validate_recipe({'curves':{'red':[[0,0],[.002,.1],[1,1]]}})
    with pytest.raises(WorkflowError):
        validate_recipe({'curves':{'rgb':[[.8,0],[.2,1]]}})


def test_float_icc_conversion_from_linear_rgb_profile():
    """A linear D65/sRGB-primary profile must encode through the target TRC."""
    import imagecodecs
    profile=imagecodecs.cms_profile('rgb',whitepoint=(.3127,.329,1.),
        primaries=(.64,.33,.3,.6,.15,.06),gamma=1.)
    linear=np.array([[[.02,.18,.5],[.8,.1,.3]]],np.float32)
    converted=convert_icc(linear,profile)
    np.testing.assert_allclose(converted,linear_to_srgb(linear),atol=.001)
    assert converted.dtype==np.float32


def test_white_is_zero_tiff_keeps_polarity_and_native_gray_profile(tmp_path):
    import imagecodecs
    path = tmp_path/'gray.tiff'
    samples = np.array([[0, 10937, 32768, 65535]], np.uint16)
    linear_gray = imagecodecs.cms_profile('gray', whitepoint=(.3127,.329,1.), gamma=1.)
    tifffile.imwrite(path, samples, photometric='miniswhite', iccprofile=linear_gray)
    rgb, meta = read_working(path)
    expected = np.repeat((1 - samples / 65535)[..., None], 3, axis=2)
    np.testing.assert_allclose(rgb, expected, atol=.0002)
    assert meta['source_bit_depth'] == 16 and meta['icc']


@pytest.mark.parametrize('dtype', [np.uint8, np.uint16])
def test_gray_png_uses_gray_profile_before_expanding_to_rgb(tmp_path, dtype):
    import imagecodecs
    path = tmp_path/'gray.png'
    maximum = np.iinfo(dtype).max
    samples = np.array([[0, maximum//3, maximum//2, maximum]], dtype)
    linear_gray = imagecodecs.cms_profile('gray', whitepoint=(.3127,.329,1.), gamma=1.)
    Image.fromarray(samples).save(path, icc_profile=linear_gray)
    rgb, meta = read_working(path)
    expected = np.repeat((samples / maximum)[..., None], 3, axis=2)
    np.testing.assert_allclose(rgb, expected, atol=.0002)
    assert meta['source_bit_depth'] == maximum.bit_length() and meta['icc']


def test_indexed_tiff_exports_palette_colours_at_16_bit(tmp_path):
    path = tmp_path/'palette.tiff'
    indices = np.array([[1, 7, 20, 1]], np.uint8)
    colors = np.zeros((3, 256), np.uint16)
    colors[:, [1, 7, 20]] = [[50137, 3122, 65535], [13005, 64001, 65535], [2203, 17777, 65535]]
    tifffile.imwrite(path, indices, photometric='palette', colormap=colors)
    result = develop(path, tmp_path/'edited')
    expected = colors.T[indices]
    np.testing.assert_allclose(tifffile.imread(tmp_path/'edited'/'develop.tiff'), expected, atol=1)
    assert result['edit']['source']['palette_bit_depth'] == 16


def test_packed_tiff_uses_recorded_sample_depth(tmp_path):
    path = tmp_path/'packed.tiff'
    samples = np.array([[0, 1024, 4095]], np.uint16)
    try:
        tifffile.imwrite(path, samples, photometric='minisblack', bitspersample=12)
    except NotImplementedError:
        pytest.skip('installed imagecodecs cannot encode a packed TIFF fixture')
    rgb, meta = read_working(path, encoding='linear')
    np.testing.assert_allclose(rgb[..., 0], samples / 4095, atol=1e-7)
    assert meta['source_bit_depth'] == 12
    from photorecipelab.precision import read_linear16
    rgb_path = tmp_path/'packed-rgb.tiff'
    tifffile.imwrite(rgb_path, np.repeat(samples[..., None],3,axis=2), photometric='rgb', bitspersample=12)
    with pytest.raises(WorkflowError, match='样本不是 16 位'):
        read_linear16(rgb_path, assume_linear_tiff=True)


def test_untagged_cmyk_tiff_is_not_silently_interpreted_as_rgb(tmp_path):
    path = tmp_path/'ink.tiff'
    samples = np.array([[[0,0,0,0], [0,0,0,255]]], np.uint8)
    tifffile.imwrite(path, samples, photometric='separated')
    with pytest.raises(WorkflowError, match='CMYK 配置文件'):
        read_working(path)
