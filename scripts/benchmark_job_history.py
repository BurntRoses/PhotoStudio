#!/usr/bin/env python3
"""Compare historical job listing; generated reports are always removed on exit."""
import argparse
import ast
import importlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'apps/engine'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', required=True)
    parser.add_argument('--count', type=int, default=1000)
    parser.add_argument('--report-kib', type=int, default=64)
    parser.add_argument('--runs', type=int, default=9)
    args = parser.parse_args()
    if min(args.count, args.report_kib, args.runs) < 1:
        parser.error('count, report-kib and runs must be positive')
    source = subprocess.check_output(['git', 'show', args.baseline_ref+':apps/engine/photorecipelab/app.py'], cwd=ROOT)
    tree = ast.parse(source)
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in {'_saved_job', 'list_jobs'}]
    for node in nodes:
        node.decorator_list = []
    with TemporaryDirectory(prefix='photostudio-history-') as directory:
        work = Path(directory)
        os.environ['PRL_WORKSPACE'] = str(work/'workspace')
        api = importlib.import_module('photorecipelab.app')
        from photorecipelab.job_history import JobHistory
        folder = work/'records'
        folder.mkdir()
        for i in range(args.count):
            path = folder/f'{i:016x}'
            path.mkdir()
            (path/'job.json').write_text(json.dumps({
                'id': path.name, 'name': f'fixture-{i}', 'method': 'focus', 'status': 'finished',
                'created_at': f'{i:016d}', 'count': 5, 'result': {'report': 'x'*(args.report_kib*1024)},
            }), encoding='utf8')
        api.OUTPUTS = folder
        api.JOBS = {}
        api.JOB_HISTORY = JobHistory(api.TOKEN_RE)
        namespace = dict(vars(api))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), '<baseline>', 'exec'), namespace)
        before, after = namespace['list_jobs'], api.list_jobs
        expected = before(200)
        assert after(200) == expected
        read, reads = Path.read_text, []

        def counted(path, *pos, **kw):
            reads.append(path)
            return read(path, *pos, **kw)

        Path.read_text = counted
        times, counts = {key: [] for key in ['before', 'after']}, {key: [] for key in ['before', 'after']}
        try:
            for _ in range(args.runs):
                for name, function in [('before', before), ('after', after)]:
                    reads.clear()
                    start = time.perf_counter()
                    actual = function(200)
                    times[name].append((time.perf_counter()-start)*1000)
                    counts[name].append(len(reads))
                    assert actual == expected
        finally:
            Path.read_text = read
        result = {'records': args.count, 'report_kib_each': args.report_kib, 'runs': args.runs,
                  'python': platform.python_version(), 'platform': platform.platform(),
                  'median_ms': {key: statistics.median(values) for key, values in times.items()},
                  'all_ms': times, 'json_reads_per_refresh': counts,
                  'cached_summaries': len(api.JOB_HISTORY.cache),
                  'summary_json_bytes': sum(len(json.dumps(value[1]).encode()) for value in api.JOB_HISTORY.cache.values()),
                  'result_equal': True, 'scope': 'warm directory and file caches; isolated generated reports; no full-process RSS claim'}
        api.EDIT_PREVIEWS.close()
        api.MODELS.close()
        api.SAMPLES.close()
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
