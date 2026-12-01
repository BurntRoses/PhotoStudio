import builtins
import hashlib
import importlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab import blind_restoration as blind
from photorecipelab.image_io import imread, imwrite
from photorecipelab.operations import run_workflow, WorkflowError
from photorecipelab.parameters import validate_parameters
from photorecipelab.restoration_review import export_confirmed
from photorecipelab.task_control import WorkflowCancelled, task_context


def test_weight_digest_required_and_status_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv('PRL_RESTORATION_MODEL_ROOT', str(tmp_path))
    item = blind.model_manifest()['models'][0]
    data = b'fixed model'
    monkeypatch.setattr(blind, 'model_manifest', lambda: {'models': [{**item, 'bytes':len(data),
        'sha256':hashlib.sha256(data).hexdigest()}]})
    with pytest.raises(WorkflowError, match='安装并校验'):blind.verified_model()
    (tmp_path/item['name']).write_bytes(b'0'*len(data))
    with pytest.raises(WorkflowError, match='安装并校验'):blind.verified_model()
    (tmp_path/item['name']).write_bytes(data)
    assert blind.verified_model()[0].read_bytes() == data
    api = importlib.import_module('photorecipelab.app')
    result = TestClient(api.app).get('/api/restoration/models')
    assert result.status_code == 200 and result.json()['items'][0]['installed']


def test_zero_strength_preview_export_no_runtime_or_reprocessing(tmp_path, monkeypatch):
    original_import = builtins.__import__
    def without_torch(name, *args, **kwargs):
        if name == 'torch' or name.startswith('torch.'):raise ImportError('optional')
        return original_import(name, *args, **kwargs)
    def forbidden(*args, **kwargs):raise AssertionError('must bypass')
    monkeypatch.setattr(builtins, '__import__', without_torch)
    monkeypatch.setattr(blind, 'verified_model', forbidden)
    image = np.random.default_rng(66).integers(0,256,(57,85,3),dtype=np.uint8)
    path = tmp_path/'原片.png';assert imwrite(path,image)
    folder = tmp_path/'候选'
    result = run_workflow('deblur',[path],folder,0,parameters={'mode':'restormer','strength':0,
        'restoration_stage':'preview','restoration_backend':'cuda','restoration_ensemble':'flip2'})
    np.testing.assert_array_equal(imread(folder/'restoration_candidate.png'),image)
    path.unlink()
    monkeypatch.setattr(blind,'restore_blind',forbidden)
    export_confirmed(folder,result['restoration_preparation'],tmp_path/'确认','preview')
    assert (tmp_path/'确认/deblurred.png').read_bytes()==(folder/'restoration_candidate.png').read_bytes()
    report = json.loads((folder/'restoration_report.json').read_text())
    assert report['mode']=='restormer' and not report['applied']
    assert report['ensemble']=='flip2' and report['inference_passes']==0


@pytest.mark.parametrize('colour',[(0,0,0),(255,255,255),(3,16,230)])
def test_spatially_constant_input_never_invents_detail(colour,monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('no model needed for constant input')
    monkeypatch.setattr(blind,'verified_model',forbidden)
    image=np.full((64,88,3),colour,np.uint8)
    result,change,report,gate=blind.restore_blind(image)
    np.testing.assert_array_equal(result,image)
    assert 'spatially constant' in report['bypass'] and not change.any() and not gate.any()


@pytest.mark.parametrize('shape',[(57,85),(311,523),(568,701)])
def test_context_partition_covers_edges_preserves_rgb_and_geometry(shape):
    torch = pytest.importorskip('torch')
    class Affine(torch.nn.Module):
        def forward(self,x):
            assert x.shape[-1]%8==x.shape[-2]%8==0
            assert max(x.shape[-2:])<=256
            return x*torch.tensor([.8,.9,1.],dtype=x.dtype)[None,:,None,None]+.01
    image = np.random.default_rng(7).integers(0,240,(*shape,3),dtype=np.uint8)
    original = image.copy()
    result,report = blind.tiled_inference(image,Affine(),256,'cpu')
    expected = image.astype(np.float32)/255*np.array([1.,.9,.8],np.float32)+.01
    np.testing.assert_allclose(result,expected,atol=3e-7)
    np.testing.assert_array_equal(image,original)
    assert report['global_attention'].startswith('per-context approximation')


def test_padding_matches_whole_architecture_and_tiling_is_not_equivalent():
    torch = pytest.importorskip('torch')
    from photorecipelab.restormer_arch import Restormer
    torch.manual_seed(66)
    previous = torch.get_num_threads();torch.set_num_threads(2)
    try:
        model = Restormer(dim=8,num_blocks=[1,1,1,1],num_refinement_blocks=1,heads=[1,1,2,4]).eval()
        image=np.random.default_rng(66).integers(0,256,(57,85,3),dtype=np.uint8)
        padded=cv2.copyMakeBorder(image,0,7,0,3,cv2.BORDER_REFLECT_101)
        with torch.inference_mode():
            full=model(torch.from_numpy(padded[:,:,::-1].transpose(2,0,1).copy()).float()[None]/255)
        expected=full[0,:,:57,:85].permute(1,2,0).numpy()[:,:,::-1]
        result,_=blind.tiled_inference(image,model,256,'cpu')
        np.testing.assert_allclose(result,expected,atol=2e-6)
        # Global channel attention differs when contexts differ. Do not test or
        # advertise the EDSR whole-image equivalence invariant for this model.
        larger=np.tile(image,(4,4,1))
        small,_=blind.tiled_inference(larger,model,256,'cpu')
        large,_=blind.tiled_inference(larger,model,512,'cpu')
        assert np.max(abs(small-large))>1e-5
    finally:torch.set_num_threads(previous)


def test_cancel_and_invalid_output_stop_inference():
    torch = pytest.importorskip('torch')
    image=np.zeros((264,280,3),np.uint8)
    calls=[]
    def cancel(message):
        calls.append(message)
        if len(calls)==2:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        blind.tiled_inference(image,torch.nn.Identity(),256,'cpu')
    class Invalid(torch.nn.Module):
        def forward(self,x):return x*float('nan')
    with pytest.raises(WorkflowError,match='无效像素'):blind.tiled_inference(image,Invalid(),256,'cpu')


@pytest.mark.parametrize('kwargs',[{'strength':True},{'strength':float('nan')},{'strength':1.01},
    {'tile':True},{'tile':300},{'backend':'unknown'}])
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):blind.restore_blind(np.zeros((48,64,3),np.uint8),**kwargs)


def test_parameter_and_memory_constraints(monkeypatch):
    with pytest.raises(WorkflowError,match='0–1'):
        validate_parameters('deblur',{'mode':'restormer','strength':1.5})
    assert validate_parameters('deblur',{'mode':'motion','strength':1.5})['strength']==1.5
    monkeypatch.setattr(blind.psutil,'virtual_memory',lambda:type('Memory',(),{'available':1,'total':1})())
    with pytest.raises(WorkflowError,match='内存'):blind.check_budget(48,64,256)


@pytest.mark.parametrize('shape', [(57,85),(311,523)])
def test_two_pass_average_undoes_flip_before_source_mix_and_keeps_inputs(shape):
    torch = pytest.importorskip('torch')
    class Directional(torch.nn.Module):
        def forward(self,x):
            ramp=torch.linspace(0,.1,x.shape[-1],device=x.device)[None,None,None,:]
            return x+ramp
    image=np.random.default_rng(772).integers(0,220,(*shape,3),dtype=np.uint8)
    before=image.copy();model=Directional()
    first,_=blind.tiled_inference(image,model,256,'cpu')
    second,_=blind.tiled_inference(np.ascontiguousarray(image[:,::-1]),model,256,'cpu')
    expected=(first+second[:,::-1])*.5
    averaged,report=blind.ensemble_inference(image,model,256,'cpu','flip2')
    np.testing.assert_array_equal(averaged,expected)
    np.testing.assert_array_equal(image,before)
    assert report['inference_passes']==2
    assert report['context_count']==sum(report['context_count_per_pass'])
    assert report['additional_cpu_array_bytes_estimate']>=image.size*5
    single,strategy=blind.ensemble_inference(image,model,256,'cpu','single')
    np.testing.assert_array_equal(single,first)
    assert 'inference_passes' not in strategy


def test_two_pass_cancel_before_second_direction_does_not_infer_it(monkeypatch):
    calls=[]
    def inference(image,*args):
        calls.append(1)
        return image.astype(np.float32)/255,{'context_count':1}
    monkeypatch.setattr(blind,'tiled_inference',inference)
    def stop(message):
        if message=='盲去模糊方向 2/2 · 水平翻转':raise WorkflowCancelled()
    with task_context(stop),pytest.raises(WorkflowCancelled):
        blind.ensemble_inference(np.zeros((57,85,3),np.uint8),None,256,'cpu','flip2')
    assert calls==[1]


def test_two_pass_zero_strength_and_constants_still_bypass_runtime(monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('no runtime for bypass')
    monkeypatch.setattr(blind,'verified_model',forbidden)
    random=np.random.default_rng(7).integers(0,256,(57,85,3),dtype=np.uint8)
    for image,strength in [(random,0),(np.full((57,85,3),(3,16,230),np.uint8),.65)]:
        result,_,report,_=blind.restore_blind(image,strength=strength,ensemble='flip2')
        np.testing.assert_array_equal(result,image)
        assert not report['applied'] and report['ensemble']=='flip2'


def test_two_pass_parameter_and_additional_cpu_budget_are_explicit(monkeypatch):
    assert validate_parameters('deblur',{'mode':'restormer','restoration_ensemble':'flip2'})['restoration_ensemble']=='flip2'
    with pytest.raises(WorkflowError):validate_parameters('deblur',{'restoration_ensemble':'unknown'})
    monkeypatch.setattr(blind.psutil,'virtual_memory',lambda:type('Memory',(),{'available':64*1024**3,'total':64*1024**3})())
    assert blind.check_budget(57,85,256,'flip2')-blind.check_budget(57,85,256)==64*88*15
