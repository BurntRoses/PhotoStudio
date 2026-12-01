"""v0.6: new executable modes + authentic studio binding checks."""
import re
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from photorecipelab.app import app
from photorecipelab.catalog import get_catalog
from photorecipelab.demo import SUPPORTED, create_demo
from photorecipelab.operations import WORKFLOWS, run_workflow, validate_parameters, WorkflowError

NEW_MODES = ('denoise','frame_select','min','motion_trail','gradient_blend','deflicker','clahe','astro_stretch','channel_align')
ROOT = Path(__file__).parents[1]


def test_studio_default_and_modules():
    client=TestClient(app)
    html=client.get('/legacy').text
    assert client.get('/').status_code==200
    assert 'studio.js' in html and 'studio.css' in html
    for term in ('module-sidebar','main-animation','filmstrip-items','panel-params','output-links'):
        assert term in html
    assert len(client.get('/api/catalog').json())==26
    assert set(NEW_MODES) <= set(WORKFLOWS)
    assert set(NEW_MODES) <= SUPPORTED
    js=(ROOT/'photorecipelab/static/studio.js').read_text(encoding='utf8')
    ids=set(re.findall(r'\bid="([\w-]+)"',html))
    used=set(re.findall(r"\$\('([\w-]+)'\)",js))
    assert not used-ids,used-ids


@pytest.mark.parametrize('method', NEW_MODES)
def test_new_algorithms_output_files(tmp_path,method):
    files=create_demo(method,tmp_path/method/'input')
    result=run_workflow(method,files,tmp_path/method/'output',max_edge=700,auto_align=False,auto_crop=False)
    assert result['inputs']==len(files)
    assert result['outputs']
    for name in result['outputs']:
        assert (tmp_path/method/'output'/name).stat().st_size>0
    assert (tmp_path/method/'output'/'manifest.json').is_file()


def test_frame_selection_rank_and_csv(tmp_path):
    rng=np.random.default_rng(16)
    image=rng.integers(10,240,(160,220,3),dtype=np.uint8)
    files=[]
    for i in range(5):
        blur=cv2.GaussianBlur(image,(0,0),1+i*1.2)
        p=tmp_path/f'{i:03}.png';cv2.imwrite(str(p),blur);files.append(p)
    out=run_workflow('frame_select',files,tmp_path/'out',parameters={'retain':.4})
    report=(tmp_path/'out'/'quality_report.csv').read_text(encoding='utf8')
    assert '001.png' in report and 'selected' in report
    assert '2/5' in out['detail']


def test_new_parameters_rejected():
    with pytest.raises(WorkflowError):validate_parameters('astro_stretch',{'strength':80})
    with pytest.raises(WorkflowError):validate_parameters('deflicker',{'strength':-1})
    with pytest.raises(WorkflowError):validate_parameters('denoise',{'trim_fraction':.9})
    assert validate_parameters('denoise',{'trim_fraction':.15})['trim_fraction']==.15
