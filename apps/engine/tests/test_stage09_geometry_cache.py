"""Geometry cache must not reuse stale alignment when a frame or setting differs."""
from __future__ import annotations
from pathlib import Path
import cv2
import numpy as np
from photorecipelab.decode_cache import cache_context
from photorecipelab.geometry_cache import cache_stats
from photorecipelab import operations


def setup_photos(tmp_path):
    rng=np.random.default_rng(551)
    scene=np.uint8(rng.integers(35,230,(192,256,3)))
    cv2.putText(scene,'PhotoStudio',(12,98),cv2.FONT_HERSHEY_SIMPLEX,.8,(230,40,70),2)
    p1,p2=tmp_path/'a.png',tmp_path/'b.png'
    assert cv2.imwrite(str(p1),scene)
    shifted=cv2.warpAffine(scene,np.float32([[1,0,7],[0,1,-4]]),(256,192))
    assert cv2.imwrite(str(p2),shifted)
    return [p1,p2]


def test_geometric_registration_reuse_across_workflows(tmp_path,monkeypatch):
    paths=setup_photos(tmp_path)
    called=[]
    original=operations._estimate_phase_motion
    def track(*args):
        called.append(1)
        return original(*args)
    monkeypatch.setattr(operations,'_estimate_phase_motion',track)
    with cache_context(tmp_path/'private'/'decoded8'):
        images,meta=operations._load_all(paths,0,'phase',auto_crop=True)
        assert meta['geometry_cache_hit'] is False
        assert len(called)==1
        # Another algorithm would pass identical path and geometric settings.
        again,meta2=operations._load_all(paths,0,'phase',auto_crop=True)
        assert meta2['geometry_cache_hit'] is True and len(called)==1
        assert all(np.array_equal(a,b) for a,b in zip(images,again))
        assert meta2['crop_rect']==meta['crop_rect']
        # A different crop policy invalidates the previous crop and key.
        _,meta3=operations._load_all(paths,0,'phase',auto_crop=False)
        assert meta3['geometry_cache_hit'] is False and len(called)==2
        assert cache_stats(tmp_path/'private'/'registered')['entries']==2


def test_modified_input_cannot_reuse_stale_geometry(tmp_path,monkeypatch):
    paths=setup_photos(tmp_path)
    with cache_context(tmp_path/'private'/'decoded8'):
        _,a=operations._load_all(paths,0,'phase')
        _,b=operations._load_all(paths,0,'phase')
        assert b['geometry_cache_hit']
        arr=cv2.imread(str(paths[0]));arr[30:34,40:44]=250
        assert cv2.imwrite(str(paths[0]),arr)
        _,c=operations._load_all(paths,0,'phase')
        assert c['geometry_cache_hit'] is False
        assert c['geometry_cache_key']!=a['geometry_cache_key']


def test_corrupt_cached_frame_falls_back_to_recompute(tmp_path):
    paths=setup_photos(tmp_path)
    with cache_context(tmp_path/'private'/'decoded8'):
        _,meta=operations._load_all(paths,0,'phase')
        cache_dir=tmp_path/'private'/'registered'/meta['geometry_cache_key']
        (cache_dir/'0000.npy').write_bytes(b'invalid npy')
        imgs,b=operations._load_all(paths,0,'phase')
        assert not b['geometry_cache_hit'] and len(imgs)==2
        assert (cache_dir/'0000.npy').stat().st_size>32


def test_context_exit_disables_geometry_caching(tmp_path):
    paths=setup_photos(tmp_path)
    images,meta=operations._load_all(paths,0,'phase')
    assert 'geometry_cache_hit' not in meta
    assert len(images)==2


def test_reference_and_valid_masks_survive_cache_and_corruption(tmp_path):
    paths=setup_photos(tmp_path)
    with cache_context(tmp_path/'private/decoded8'):
        first=operations._load_all(paths,0,'phase',reference_index=0,with_masks=True)
        again=operations._load_all(paths,0,'phase',reference_index=0,with_masks=True)
        assert again[1]['geometry_cache_hit'] and again[2][0] is None
        np.testing.assert_array_equal(first[2][1],again[2][1])
        changed=operations._load_all(paths,0,'phase',reference_index=1,with_masks=True)
        assert changed[1]['geometry_cache_key']!=first[1]['geometry_cache_key']
        assert changed[2][1] is None and changed[2][0] is not None
        cache=tmp_path/'private/registered'/first[1]['geometry_cache_key']
        (cache/'0001-mask.npy').write_bytes(b'invalid')
        recovered=operations._load_all(paths,0,'phase',reference_index=0,with_masks=True)
        assert not recovered[1]['geometry_cache_hit']
        np.testing.assert_array_equal(recovered[2][1],first[2][1])
        cropped=operations._load_all(paths,0,'phase',auto_crop=True,reference_index=0,with_masks=True)
        assert cropped[2]==[None,None]
