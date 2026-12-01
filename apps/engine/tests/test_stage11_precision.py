"""Stage 11: real 16-bit output, transient rejection, transactional output checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import cv2
import numpy as np
import pytest
from photorecipelab.precision import precision_average
from photorecipelab.precision_robust import robust_mean16
from photorecipelab.precision_product import prepare_output_manifest, publish_checked, sha256_file
from photorecipelab.operations import WorkflowError, run_workflow


def stack(seed=42, n=7, size=(96,128)):
    rng=np.random.default_rng(seed)
    h,w=size
    yy,xx=np.mgrid[:h,:w]
    base=np.stack([18000+xx*90+yy*44, 12000+xx*72+yy*65, 8000+xx*61+yy*82],axis=2).astype(np.uint16)
    frames=[]
    for i in range(n):
        noise=rng.normal(0,90,size=base.shape)
        frame=np.uint16(np.clip(base.astype(np.float32)+noise+.5,0,65535))
        if i==3: frame[24:72,40:86,:]=[59000,900,59000]
        frames.append(frame)
    return base,frames


def write_sequence(tmp_path,frames):
    paths=[]
    for i,im in enumerate(frames):
        p=tmp_path/f'{i:02d}.tif'
        assert cv2.imwrite(str(p),im)
        paths.append(p)
    return paths


def test_robust_16bit_rejects_transient_and_preserves_background():
    base,frames=stack()
    fused,stats=robust_mean16(frames)
    naive=np.uint16(np.mean(frames,axis=0)+.5)
    patch=(slice(24,72),slice(40,86))
    naive_error=np.abs(naive[patch].astype(np.int32)-base[patch].astype(np.int32)).mean()
    robust_error=np.abs(fused[patch].astype(np.int32)-base[patch].astype(np.int32)).mean()
    assert robust_error < naive_error*.08, (naive_error,robust_error)
    assert stats['rejected_observation_fraction']>0
    assert fused.dtype==np.uint16
    assert abs(float(np.mean(fused[:16,:16]))-float(np.mean(base[:16,:16])))<50


def test_stripe_budget_returns_identical_pixels():
    _,frames=stack(n=9,size=(190,255))
    a,sa=robust_mean16(frames,memory_budget_mb=16)
    b,sb=robust_mean16(frames,memory_budget_mb=128)
    assert np.array_equal(a,b)
    assert sa['adaptive_stripe_rows']<=sb['adaptive_stripe_rows']


def test_mask_excludes_warp_padding_and_prefers_valid_pixels():
    base,frames=stack(n=7)
    masks=[np.ones(base.shape[:2],bool) for _ in frames]
    frames[-1][:, :10]=0
    masks[-1][:,:10]=False
    fused,stats=robust_mean16(frames,validity=masks)
    assert np.mean(np.abs(fused[:,:10].astype(int)-base[:,:10].astype(int)))<100
    assert stats['fallback_to_median_pixel_fraction']>=0


def test_reject_five_frame_limit():
    _,frames=stack(n=4)
    with pytest.raises(ValueError,match='5–200'):
        robust_mean16(frames)


def test_real_tiff_roundtrip_and_hash_manifest(tmp_path):
    base,frames=stack()
    paths=write_sequence(tmp_path,frames)
    destination=tmp_path/'out'
    res=precision_average(paths,destination,assume_linear_tiff=True,temporal_reject='mad')
    manifest=json.loads((destination/'precision_checksums.json').read_text(encoding='utf8'))
    for name,digest in manifest['sha256'].items():
        assert sha256_file(destination/name)==digest
    result=cv2.imread(str(destination/'linear_average_16bit.tiff'),cv2.IMREAD_UNCHANGED)
    assert result.dtype==np.uint16 and result.shape==base.shape
    assert np.mean(np.abs(result[24:72,40:86].astype(int)-base[24:72,40:86].astype(int)))<65
    assert res['precision']['temporal_rejection_report']['rejected_observation_fraction']>0
    assert 'precision_checksums.json' in res['outputs']
    assert not list(tmp_path.glob('.precision-*'))


def test_api_validates_new_robust_option(tmp_path):
    _,frames=stack()
    paths=write_sequence(tmp_path,frames)
    res=run_workflow('precision_average',paths,tmp_path/'outputs'/'job',max_edge=0,
         auto_align=False,auto_crop=False,
         parameters={'tiff_linear':'on','precision_reject':'mad','precision_clip_sigma':2.5})
    assert res['precision']['temporal_rejection']=='mad'
    with pytest.raises(WorkflowError,match='至少需要 5'):
        run_workflow('precision_average',paths[:4],tmp_path/'wrong',max_edge=0,
         auto_align=False,auto_crop=False,
         parameters={'tiff_linear':'on','precision_reject':'mad'})


def test_failed_preview_does_not_publish_partial_tiff(tmp_path,monkeypatch):
    from photorecipelab import precision
    _,frames=stack(n=5)
    paths=write_sequence(tmp_path,frames)
    orig=precision.imwrite
    def fake(path,*args,**kw):
        return False if str(path).endswith('display_preview.jpg') else orig(path,*args,**kw)
    monkeypatch.setattr(precision,'imwrite',fake)
    with pytest.raises(WorkflowError,match='预览'):
        precision_average(paths,tmp_path/'out',assume_linear_tiff=True,temporal_reject='mad')
    assert not (tmp_path/'out'/'linear_average_16bit.tiff').exists()
    assert not list((tmp_path/'.scratch').glob('.precision-product-*'))


def test_publish_rollback_preserves_old_outputs(tmp_path):
    stage=tmp_path/'stage';dst=tmp_path/'dest'
    stage.mkdir();dst.mkdir()
    for name in ('a.txt','b.txt'):
        (stage/name).write_text('new '+name)
        (dst/name).write_text('old '+name)
    state={'calls':0}
    def fail_on_second_publication(src,dest):
        state['calls']+=1
        if src.parent==stage and src.name=='b.txt':
            raise OSError('simulated storage failure')
        return os.replace(src,dest)
    with pytest.raises(OSError,match='simulated'):
        publish_checked(stage,dst,['a.txt','b.txt'],move=fail_on_second_publication)
    assert (dst/'a.txt').read_text(encoding='utf8')=='old a.txt'
    assert (dst/'b.txt').read_text(encoding='utf8')=='old b.txt'
    assert (stage/'b.txt').read_text(encoding='utf8')=='new b.txt'


def test_publish_rejects_unverified_missing_files(tmp_path):
    stage=tmp_path/'stage';stage.mkdir()
    with pytest.raises(ValueError,match='不完整'):
        prepare_output_manifest(stage,['missing.tif'])


def test_preflight_disk_budget_refuses_oversized_staging(tmp_path,monkeypatch):
    from photorecipelab import precision
    from types import SimpleNamespace
    _,frames=stack(n=5)
    files=write_sequence(tmp_path,frames)
    monkeypatch.setattr(precision.shutil,'disk_usage',lambda _:SimpleNamespace(free=4096))
    with pytest.raises(WorkflowError,match='临时磁盘不足'):
        precision_average(files,tmp_path/'job',assume_linear_tiff=True,temporal_reject='mad')
    assert not (tmp_path/'job'/'linear_average_16bit.tiff').exists()


def test_input_hashes_in_precision_provenance(tmp_path):
    _,frames=stack(n=5)
    files=write_sequence(tmp_path,frames)
    result=precision_average(files,tmp_path/'job',assume_linear_tiff=True,temporal_reject='mad')
    provenance=result['precision']['input_file_sha256']
    assert len(provenance)==len(files)
    assert list(provenance.values())==[sha256_file(p) for p in files]


def test_mac_acceptance_is_explicitly_skipped_without_raw():
    import importlib.util
    from pathlib import Path
    script=Path(__file__).resolve().parents[3]/'scripts'/'mac_acceptance.py'
    spec=importlib.util.spec_from_file_location('local_mac_acceptance',script)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    summary=mod.run([])
    assert summary['result']=='SKIPPED_NO_RAW_SEQUENCE'
    assert summary['raw_files_present'] is False
