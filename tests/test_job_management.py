"""Task-center deletion and file-manager commands stay scoped to job outputs."""
import importlib
import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from photorecipelab import local_folders
from photorecipelab.operations import WorkflowError


@pytest.mark.parametrize('system,command', [('Darwin', 'open'), ('Linux', 'xdg-open')])
def test_file_manager_receives_a_single_literal_folder(tmp_path, monkeypatch, system, command):
    folder = tmp_path / 'photos $(untouched)'; folder.mkdir()
    calls = []
    monkeypatch.setattr(local_folders.platform, 'system', lambda: system)
    monkeypatch.setattr(local_folders.subprocess, 'run', lambda argv, **kw: calls.append((argv, kw)))
    local_folders.open_folder(folder, tmp_path)
    assert calls[0][0] == [command, str(folder)]
    assert 'shell' not in calls[0][1] and calls[0][1]['timeout'] == 5


def test_windows_folder_dispatch(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(local_folders.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(local_folders.os, 'startfile', calls.append, raising=False)
    local_folders.open_folder(tmp_path, tmp_path)
    assert calls == [str(tmp_path)]


def test_open_folder_rejects_missing_and_escaping_targets(tmp_path):
    root = tmp_path / 'outputs'; root.mkdir()
    outside = tmp_path / 'personal'; outside.mkdir()
    link = root / 'linked'; link.symlink_to(outside, target_is_directory=True)
    for folder in [root / 'missing', link]:
        with pytest.raises(WorkflowError, match='不存在'):
            local_folders.open_folder(folder, root)


def test_file_manager_failure_reports_an_actionable_error(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired('open', 5)
    monkeypatch.setattr(local_folders.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(local_folders.subprocess, 'run', fail)
    with pytest.raises(WorkflowError, match='文件管理器'):
        local_folders.open_folder(tmp_path, tmp_path)


@pytest.fixture
def jobs(tmp_path, monkeypatch):
    module = importlib.import_module('photorecipelab.app')
    outputs = tmp_path / 'outputs'; outputs.mkdir()
    monkeypatch.setattr(module, 'OUTPUTS', outputs)
    monkeypatch.setattr(module, 'JOBS', {})
    monkeypatch.setattr(module, 'FUTURES', {})
    def create(job='a' * 16, status='finished', **extra):
        folder = outputs / job; folder.mkdir(exist_ok=True)
        state = {'id': job, 'status': status, 'name': 'test', 'created_at': '2026-11-10', **extra}
        (folder / 'job.json').write_text(json.dumps(state))
        (folder / 'result.png').write_bytes(b'generated')
        module.JOBS[job] = state
        return job, folder
    return module, TestClient(module.app), create


def test_job_folder_is_resolved_from_the_job_id_and_blocks_cross_site(jobs, monkeypatch):
    module, client, create = jobs
    job, folder = create()
    calls = []
    monkeypatch.setattr(local_folders, 'open_folder', lambda folder, root: calls.append((folder, root)))
    assert client.post(f'/api/jobs/{job}/open-folder').json() == {'opened': job}
    assert calls == [(folder, module.OUTPUTS)]
    assert client.post(f'/api/jobs/{job}/open-folder', headers={'origin': 'https://example.org'}).status_code == 403
    assert len(calls) == 1
    assert client.post('/api/jobs/' + 'b' * 16 + '/open-folder').status_code == 404
    assert client.post('/api/jobs/not-a-token/open-folder').status_code == 404


def test_delete_record_removes_only_generated_files_and_disappears_from_history(jobs, tmp_path):
    module, client, create = jobs
    job, folder = create()
    source = tmp_path / 'original.nef'; source.write_bytes(b'original')
    assert client.delete(f'/api/jobs/{job}').json()['deleted'] == job
    assert not folder.exists() and job not in module.JOBS
    assert client.get(f'/api/jobs/{job}').status_code == 404
    assert not client.get('/api/jobs').json()['items']
    assert source.read_bytes() == b'original'


def test_delete_rejects_active_record_or_candidate_in_use(jobs):
    module, client, create = jobs
    job, folder = create(status='running')
    assert client.delete(f'/api/jobs/{job}').status_code == 409
    module.JOBS[job]['status'] = 'finished'
    child, _ = create('b' * 16, 'queued', settings={'source_job': job})
    assert client.delete(f'/api/jobs/{job}').status_code == 409
    assert folder.is_dir() and module.JOBS[child]['status'] == 'queued'


@pytest.mark.parametrize('settings', [
    {'source_job': 'a' * 16},
    {'preparation': {'review_id': 'a' * 16}},
])
def test_delete_retains_sources_of_finished_records_after_restart(jobs, settings):
    module, client, create = jobs
    job, folder = create()
    child, child_folder = create('b' * 16, 'finished', settings=settings)
    module.JOBS.clear()
    rejected = client.delete(f'/api/jobs/{job}')
    assert rejected.status_code == 409 and '后续' in rejected.json()['detail']
    assert folder.is_dir() and child_folder.is_dir()
    assert client.delete(f'/api/jobs/{child}').status_code == 200
    assert client.delete(f'/api/jobs/{job}').status_code == 200


def test_retry_geometric_review_uses_its_original_review_request(jobs, monkeypatch):
    module, client, create = jobs
    settings = {'method': 'focus', 'max_edge': 800, 'algorithm': 'none', 'size_match': True,
                'reference_index': 0, 'local_refine': False, 'parameters': {}}
    job, _ = create(status='cancelled', method='review_registration', settings=settings,
                    batch_id='c' * 16, client_task_id='original-task', task_name='original name', run_number=3)
    calls = []
    monkeypatch.setattr(module, '_get_batch', lambda token: {'paths': []})
    monkeypatch.setattr(module, 'create_review', lambda req: calls.append(req.model_dump()) or {'job_id': 'd' * 16, 'status': 'queued'})
    assert client.post(f'/api/jobs/{job}/retry').status_code == 200
    assert calls == [{**settings, 'batch_id': 'c' * 16, 'client_task_id': 'original-task',
                      'task_name': 'original name', 'run_number': 3}]
    assert client.post(f'/api/jobs/{job}/retry', json={'client_task_id': 'current-task', 'task_name': 'renamed', 'run_number': 8}).status_code == 200
    assert calls[-1]['client_task_id'] == 'current-task'
    assert calls[-1]['task_name'] == 'renamed' and calls[-1]['run_number'] == 8


def test_delete_rejects_symlink_and_preserves_record_on_failure(jobs, tmp_path, monkeypatch):
    module, client, create = jobs
    job, folder = create()
    def busy(*args, **kwargs):
        raise PermissionError('file busy')
    monkeypatch.setattr(module.shutil, 'rmtree', busy)
    assert client.delete(f'/api/jobs/{job}').status_code == 409
    assert job in module.JOBS and folder.is_dir()
    link_job = 'c' * 16
    outside = tmp_path / 'personal'; outside.mkdir()
    (outside / 'job.json').write_text(json.dumps({'id': link_job, 'status': 'finished'}))
    (module.OUTPUTS / link_job).symlink_to(outside, target_is_directory=True)
    assert client.delete(f'/api/jobs/{link_job}').status_code == 400
    assert (outside / 'job.json').is_file()
