import importlib
import json
import os
import re

import pytest
from fastapi.testclient import TestClient

from photorecipelab.job_history import JobHistory, read_saved_job, summary


def saved(root, index, **fields):
    path = root/f'{index:016x}'/'job.json'
    path.parent.mkdir(exist_ok=True)
    item = dict(id=path.parent.name, status='finished', method='focus', name='Stack',
                created_at=f'2026-11-07T12:{index:02d}:00Z', result={'large_report': 'x'*10000}, **fields)
    path.write_text(json.dumps(item))
    return path, item


def test_history_reuses_only_summaries_and_invalidates_same_size_replacements(tmp_path, monkeypatch):
    path, item = saved(tmp_path, 1)
    history = JobHistory(re.compile('[a-f0-9]{16}'))
    calls = []
    from pathlib import Path
    read = Path.read_text
    monkeypatch.setattr(Path, 'read_text', lambda self, **kwargs: (calls.append(self), read(self, **kwargs))[1])
    assert history.records(tmp_path, {}) == [summary(item)]
    again = history.records(tmp_path, {}); again[0]['name'] = 'private mutation'
    assert history.records(tmp_path, {}) == [summary(item)] and len(calls) == 1
    stamp = path.stat().st_mtime_ns
    changed = {**item, 'name': 'Other'}
    replacement = path.with_suffix('.tmp'); replacement.write_text(json.dumps(changed))
    os.utime(replacement, ns=(stamp, stamp)); replacement.replace(path)
    assert history.records(tmp_path, {}) == [summary(changed)] and len(calls) == 2
    assert 'result' not in history.cache[path][1]


def test_history_discovers_changes_deletions_and_repaired_records(tmp_path):
    history = JobHistory(re.compile('[a-f0-9]{16}'))
    path, item = saved(tmp_path, 1)
    path.write_text('{incomplete')
    assert history.records(tmp_path, {}) == []
    path.write_text(json.dumps(item))
    assert history.records(tmp_path, {}) == [summary(item)]
    other, second = saved(tmp_path, 2)
    assert {row['id'] for row in history.records(tmp_path, {})} == {item['id'], second['id']}
    path.unlink(); other.unlink()
    assert history.records(tmp_path, {}) == [] and not history.cache
    bad = tmp_path/'invalid'; bad.mkdir(); (bad/'job.json').write_text(json.dumps(item))
    assert history.records(tmp_path, {}) == []


def test_history_bounds_memory_and_live_jobs_override_disk_without_restart_normalization(tmp_path):
    history = JobHistory(re.compile('[a-f0-9]{16}'), capacity=2)
    for i in range(4): saved(tmp_path, i)
    assert len(history.records(tmp_path, {})) == 4 and len(history.cache) == 2
    live = {'0000000000000001': summary({'id': '0000000000000001', 'status': 'running'})}
    records = history.records(tmp_path, live)
    assert len(records) == 4
    assert next(row for row in records if row['id'] in live)['status'] == 'running'
    assert len(history.cache) <= 2


@pytest.mark.parametrize('status', ['queued', 'running', 'finished', 'cancelled', 'failed'])
def test_disk_job_restart_policy_preserves_full_report(tmp_path, status):
    path, item = saved(tmp_path, 1)
    item['status'] = status; path.write_text(json.dumps(item))
    actual = read_saved_job(path)
    assert actual['status'] == ('interrupted' if status in {'queued', 'running'} else status)
    assert actual['result'] == item['result'] and json.loads(path.read_text()) == item


def test_job_api_keeps_filters_order_limits_and_full_detail(tmp_path, monkeypatch):
    api = importlib.import_module('photorecipelab.app')
    path, first = saved(tmp_path, 1)
    _, second = saved(tmp_path, 2)
    monkeypatch.setattr(api, 'OUTPUTS', tmp_path)
    monkeypatch.setattr(api, 'JOBS', {})
    monkeypatch.setattr(api, 'JOB_HISTORY', JobHistory(api.TOKEN_RE))
    client = TestClient(api.app)
    response = client.get('/api/jobs?limit=1').json()
    assert response == {'items': [summary(second)], 'total': 2, 'active': 0}
    assert client.get('/api/jobs/'+first['id']).json()['result'] == first['result']
    api.JOBS[first['id']] = {**first, 'status': 'queued'}
    api.JOBS['invalid'] = {**first, 'id': 'invalid', 'status': 'queued'}
    response = client.get('/api/jobs?status=queued').json()
    assert response['total'] == response['active'] == 1 and response['items'][0]['id'] == first['id']
    assert client.get('/api/jobs?status=invalid').status_code == 400
    assert client.get('/api/jobs?limit=201').status_code == 400


RETRIES = [
    ('panorama_crop', 'confirm_panorama_crop', {'rect': [1, 2, 30, 40]}),
    ('channel_crop', 'confirm_channel_crop', {'rect': [1, 2, 30, 40]}),
    ('motion_composite', 'confirm_motion_composite', {'keep_frames': [0, 1, 2]}),
    ('hdr_confirm', 'confirm_hdr_fusion', {}), ('denoise_confirm', 'confirm_denoise_export', {}),
    ('temporal_confirm', 'confirm_temporal_export', {}), ('average_confirm', 'confirm_average_export', {}),
    ('dark_confirm', 'confirm_dark_export', {}),
    ('turntable_confirm', 'confirm_turntable_export', {'keep_frames': [0, 1, 2, 3], 'rect': [1, 2, 30, 40]}),
    ('reconstruction_confirm', 'confirm_reconstruction', {'keep_frames': list(range(12))}),
    ('precision_confirm', 'confirm_precision_export', {'rect': [1, 2, 30, 40]}),
    ('astro_stretch_confirm', 'confirm_astro_stretch', {}),
    ('focus_confirm', 'confirm_focus_export', {'patches': [{'frame': 0, 'rect': [1, 2, 30, 40], 'feather': 2}]}),
    ('video_confirm', 'confirm_video_export', {'fps': 25, 'keep_frames': [0, 2], 'rect': [1, 2, 30, 40]}),
    ('deep_sky_confirm', 'confirm_deep_sky_stack', {'keep_frames': [0, 1, 2], 'rect': [1, 2, 30, 40]}),
    ('startrail_confirm', 'confirm_startrail_export', {'rect': [1, 2, 30, 40]}),
    ('contrast_confirm', 'confirm_contrast_export', {}), ('background_confirm', 'confirm_background_export', {}),
    ('restoration_confirm', 'confirm_restoration_export', {}),
    ('resolution_confirm', 'confirm_resolution_export', {'strength': .8, 'rect': [1, 2, 30, 40]}),
    ('resolution_infer', 'confirm_resolution_input', {'parameters': {'resolution_scale': 2}, 'rect': [1, 2, 30, 40]}),
    ('moon_confirm', 'confirm_moon_export', {}),
    ('selection_confirm', 'confirm_selection_export', {'keep_frames': [0, 1, 2]}),
]


@pytest.mark.parametrize('method,handler,options', RETRIES)
def test_retry_routes_keep_model_payload_and_task_context(monkeypatch, method, handler, options):
    api = importlib.import_module('photorecipelab.app')
    context = {'client_task_id': 'owner', 'task_name': '照片任务', 'run_number': 7}
    item = dict(method=method, status='finished', settings={'source_job': '0000000000000001', **options}, **context)
    monkeypatch.setattr(api, '_saved_job', lambda job: item)
    seen = []
    def capture(source, request):
        seen.append((source, request.model_dump()))
        return {'job_id': 'retried'}
    monkeypatch.setattr(api, handler, capture)
    assert TestClient(api.app).post('/api/jobs/0000000000000002/retry').json() == {'job_id': 'retried'}
    assert seen == [('0000000000000001', {**context, **options})]
