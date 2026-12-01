"""Bounded, in-memory summaries; full job reports stay on disk."""
from collections import OrderedDict
import json
import threading


SUMMARY_FIELDS = ('id', 'name', 'method', 'status', 'progress', 'count', 'created_at',
                  'finished_at', 'batch_id', 'error', 'client_task_id', 'task_name', 'run_number')


def summary(item):
    return {key: item.get(key) for key in SUMMARY_FIELDS}


def read_saved_job(path):
    result = json.loads(path.read_text(encoding='utf8'))
    # Workers cannot survive an application restart.
    if result.get('status') in ('queued', 'running'):
        result['status'] = 'interrupted'
        result['progress'] = '应用已重启，任务未完成'
    return result


class JobHistory:
    def __init__(self, token_pattern, capacity=2048):
        self.token_pattern = token_pattern
        self.capacity = capacity
        self.cache = OrderedDict()
        self.lock = threading.Lock()

    def records(self, folder, live):
        records = list(live.values())
        with self.lock:
            present = set()
            for path in folder.glob('*/job.json'):
                job = path.parent.name
                if not self.token_pattern.fullmatch(job) or job in live:
                    continue
                present.add(path)
                try:
                    stat = path.stat()
                    fingerprint = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                    cached = self.cache.get(path)
                    if cached is None or cached[0] != fingerprint:
                        item = summary(read_saved_job(path))
                        self.cache[path] = (fingerprint, item)
                    else:
                        item = cached[1]
                    self.cache.move_to_end(path)
                    records.append(dict(item))
                except (OSError, ValueError, TypeError, AttributeError):
                    self.cache.pop(path, None)
                while len(self.cache) > self.capacity:
                    self.cache.popitem(last=False)
            for path in list(self.cache):
                if path not in present:
                    del self.cache[path]
        return records
