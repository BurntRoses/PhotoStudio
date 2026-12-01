import subprocess
import sys
import os

import pytest

from photorecipelab.process_control import run_process
from photorecipelab.task_control import WorkflowCancelled, task_context


@pytest.mark.parametrize('mode',['cancel','timeout'])
def test_external_algorithm_is_reaped_on_stop(monkeypatch,mode):
    real=subprocess.Popen
    children=[]
    def spawn(*args,**kwargs):
        child=real(*args,**kwargs);children.append(child);return child
    monkeypatch.setattr(subprocess,'Popen',spawn)
    def callback(_):
        if children and mode=='cancel':raise WorkflowCancelled()
    with task_context(callback),pytest.raises(WorkflowCancelled if mode=='cancel' else subprocess.TimeoutExpired):
        run_process([sys.executable,'-c','import time; time.sleep(30)'],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=.1)
    assert children and children[0].poll() is not None


def test_external_environment_is_forwarded(tmp_path):
    output=tmp_path/'env.txt'
    with output.open('w') as stream:
        result=run_process([sys.executable,'-c','import os; print(os.environ["PRL_PROCESS_TEST"])'],
            stdout=stream,stderr=subprocess.DEVNULL,timeout=5,env={**os.environ,'PRL_PROCESS_TEST':'offscreen'})
    assert result.returncode==0 and output.read_text().strip()=='offscreen'
