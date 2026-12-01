"""Shared reviewed-stage execution must preserve durable output and cancellation."""
import importlib
import json

import pytest

from photorecipelab.task_control import WorkflowCancelled


@pytest.mark.parametrize('outcome', ['success', 'failure', 'cancel', 'cancel_failure', 'already_cancelled'])
def test_confirmation_publication_and_cleanup(tmp_path, monkeypatch, outcome):
    api = importlib.import_module('photorecipelab.app')
    job = 'a' * 16
    folder = tmp_path / job
    folder.mkdir()
    state = {'id': job, 'method': 'average_confirm', 'status':
             'cancelled' if outcome == 'already_cancelled' else 'queued'}
    monkeypatch.setattr(api, 'OUTPUTS', tmp_path)
    monkeypatch.setattr(api, 'JOBS', {job: state})
    monkeypatch.setattr(api, 'FUTURES', {job: object()})
    calls = []

    def process():
        calls.append(True)
        (folder / 'result.png').write_bytes(b'candidate bytes')
        if outcome == 'cancel':
            raise WorkflowCancelled('cancelled')
        if outcome == 'cancel_failure':
            state['cancel_requested'] = True
        if outcome in {'failure', 'cancel_failure'}:
            raise ValueError('export error')
        return {'outputs': ['result.png'], 'source_job': 'source'}

    api._execute_confirmation(job, process, running='running', finished='finished', failed='failed')
    assert job not in api.FUTURES
    assert bool(calls) == (outcome != 'already_cancelled')
    expected = 'finished' if outcome == 'success' else 'failed' if outcome == 'failure' else 'cancelled'
    assert state['status'] == expected
    if outcome == 'success':
        manifest = json.loads((folder / 'manifest.json').read_text())
        assert manifest['outputs'] == ['result.png']
        assert manifest['source_job'] == 'source'
        assert manifest['elapsed_seconds'] >= 0
        assert state['result']['outputs'] == [{'name': 'result.png', 'url': f'/outputs/{job}/result.png'}]
    elif outcome == 'failure':
        assert state['error'] == 'export error'
        assert not (folder / 'manifest.json').exists()
    else:
        assert not (folder / 'result.png').exists()
        assert not (folder / 'manifest.json').exists()
