"""SAM2 integration contracts without downloading optional weights in CI."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from photorecipelab import motion_video
from photorecipelab.scene_quality import motion_trail
from photorecipelab.task_control import WorkflowCancelled, task_context


class Tensor(np.ndarray):
    def cpu(self):return self
    def numpy(self):return np.asarray(self)


class Processor:
    def __init__(self):self.sessions=[]
    def init_video_session(self, **kwargs):
        session=SimpleNamespace(output_dict_per_obj={0:{'cond_frame_outputs':{},'non_cond_frame_outputs':{}}})
        session.add_new_frame=lambda pixels,index:session.processed_frames.update({index:pixels})
        self.sessions.append(session)
        return session
    def add_inputs_to_inference_session(self, session, **kwargs):
        session.anchor=kwargs['frame_idx']
        assert kwargs['original_size']==(20,30)
    def video_processor(self, videos, **kwargs):
        return SimpleNamespace(pixel_values_videos=[[videos[0]]])
    def post_process_masks(self, masks, **kwargs):return masks


class Model:
    num_maskmem=7
    config=SimpleNamespace(max_object_pointers_in_encoder=16)
    def __init__(self):self.calls=[]
    def __call__(self, session, frame_idx, reverse):
        slots=session.processed_frames
        assert len(slots)==40 and sum(value is not None for value in slots.values())==1
        outputs=session.output_dict_per_obj[0]
        assert len(outputs['non_cond_frame_outputs'])<=16
        key='cond_frame_outputs' if frame_idx==session.anchor else 'non_cond_frame_outputs'
        outputs[key][frame_idx]={'object_score_logits':np.array([4.])}
        self.calls.append((frame_idx,reverse))
        mask=(slots[frame_idx][...,0]>0)[None,None].view(Tensor)
        return SimpleNamespace(pred_masks=mask)


def test_bounded_frames_history_and_independent_directions():
    images=[np.full((20,30,3),(0,0,i%2),np.uint8) for i in range(40)]
    model=Model();processor=Processor();result={}
    motion_video.propagate_masks(model,processor,images,20,(.1,.2,.8,.9),
        lambda index,mask,detail:result.update({index:mask.copy()}))
    assert list(result)==list(range(20,40))+list(range(19,-1,-1))
    assert len(processor.sessions)==2
    for index,mask in result.items():assert np.all(mask==(255 if index%2 else 0))
    for session in processor.sessions:
        assert len(session.processed_frames)==40 and not any(value is not None for value in session.processed_frames.values())
        assert len(session.output_dict_per_obj[0]['non_cond_frame_outputs'])<=16


def test_cancellation_stops_between_model_frames():
    model=Model();processor=Processor()
    def cancel(message):
        if len(model.calls)==2:raise WorkflowCancelled()
    with task_context(cancel),pytest.raises(WorkflowCancelled):
        motion_video.propagate_masks(model,processor,[np.zeros((20,30,3),np.uint8)]*40,0,
            (.1,.2,.8,.9),lambda *args:None)
    assert len(model.calls)==2


@pytest.mark.parametrize('missing_runtime',[False,True])
def test_missing_model_or_runtime_fails_without_network(tmp_path,monkeypatch,missing_runtime):
    monkeypatch.setenv('PRL_WORKSPACE',str(tmp_path))
    monkeypatch.setattr(motion_video.importlib.util,'find_spec',lambda name:None if missing_runtime else True)
    with pytest.raises(ValueError,match='运行时' if missing_runtime else '不自动联网'):
        motion_video.verified_sam2()


def test_motion_example_reports_its_optional_model_requirement(monkeypatch):
    from photorecipelab import sample_packs
    pack=sample_packs.entry('brisbane-ferry-continuous')
    def missing():raise ValueError('not installed')
    monkeypatch.setattr(motion_video,'verified_sam2',missing)
    requirement=sample_packs.requirements(pack,'motion_trail',{'motion_selection':'sam2'})
    assert len(requirement)==1 and requirement[0]['available'] is False
    assert sample_packs.requirements(pack,'motion_trail',{'motion_selection':'reference'})==[]
    monkeypatch.setattr(motion_video,'verified_sam2',lambda:None)
    assert sample_packs.requirements(pack,'motion_trail',{'motion_selection':'sam2'})[0]['available'] is True


def test_sam_mask_keeps_low_contrast_body_and_clips_to_detection(monkeypatch):
    class Selector:
        def __init__(self,*args,**kwargs):self.report={'backend':'test'}
        def mask(self,index):
            mask=np.zeros((40,80),np.uint8)
            if index!=2:mask[10:20,5+15*index:25+15*index]=255
            return mask,{'status':'absent' if index==2 else 'segmented'}
    monkeypatch.setattr(motion_video,'VideoSubjectSelector',Selector)
    images=[np.full((40,80,3),100,np.uint8) for _ in range(4)]
    for i,im in enumerate(images):im[10:20,5+15*i:25+15*i]=110
    masks=[]
    result=motion_trail(images,selection='sam2',subject_region=(.2,.3,.4,.5),
        region=(.1,0,.9,1),on_mask=lambda i,m,d:masks.append(m.copy()))
    assert result[-1]['selected_frames']==[0,1,3] and result[-1]['rejected_frames']==[2]
    assert np.count_nonzero(masks[1])==200 and not masks[0][:,:8].any()
    assert result[-1]['review_required'] and result[-1]['video_segmentation']['backend']=='test'
    assert np.all(result[0][12,30]>100)


@pytest.mark.parametrize('mode',['reference','sam2'])
def test_bad_frame_is_rejected_before_decoding(tmp_path,monkeypatch,mode):
    from photorecipelab import operations
    monkeypatch.setattr(operations,'_load_all',lambda *args,**kwargs:pytest.fail('decoded invalid request'))
    with pytest.raises(operations.WorkflowError,match='超出范围'):
        operations.run_workflow('motion_trail',[tmp_path/f'{i}.png' for i in range(4)],tmp_path/'out',
            parameters={'motion_selection':mode,'subject_frame':4})
