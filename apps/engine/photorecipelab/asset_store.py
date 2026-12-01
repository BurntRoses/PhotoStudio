"""Private, content-addressed workspace library and durable ordered batches.

SQLite holds entries, never user supplied paths. Trash is a reversible index
state; blobs referenced by a run remain available. Connections are per operation.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException


def token():
    return uuid.uuid4().hex[:16]


class AssetStore:
    def __init__(self, root: Path):
        self.root = root / 'private' / 'assets'
        self.blobs = self.root / 'blobs'
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS assets (
                  id TEXT PRIMARY KEY, digest TEXT NOT NULL, suffix TEXT NOT NULL,
                  name TEXT NOT NULL, bytes INTEGER NOT NULL, created_at TEXT NOT NULL,
                  source TEXT NOT NULL, source_key TEXT UNIQUE, trashed INTEGER NOT NULL DEFAULT 0,
                  metadata TEXT);
                CREATE INDEX IF NOT EXISTS assets_digest ON assets(digest);
                CREATE INDEX IF NOT EXISTS assets_search ON assets(trashed, created_at);
                CREATE TABLE IF NOT EXISTS collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS members (
                  collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                  asset_id TEXT NOT NULL REFERENCES assets(id), PRIMARY KEY(collection_id,asset_id));
                CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, asset_ids TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS workspace_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            ''')
            db.execute("INSERT OR IGNORE INTO workspace_metadata VALUES ('id', ?)", (uuid.uuid4().hex,))
            self.workspace_id = db.execute("SELECT value FROM workspace_metadata WHERE key='id'").fetchone()[0]
            columns = {r[1] for r in db.execute('PRAGMA table_info(assets)')}
            for name, definition in [('rating','INTEGER NOT NULL DEFAULT 0'),
                                     ('flag',"TEXT NOT NULL DEFAULT ''"), ('tags',"TEXT NOT NULL DEFAULT '[]'")]:
                if name not in columns:
                    db.execute(f'ALTER TABLE assets ADD COLUMN {name} {definition}')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.root / 'library.sqlite3', timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def public(row):
        value = {k: row[k] for k in ('id', 'name', 'bytes', 'created_at', 'source', 'trashed')}
        value['type'] = row['suffix'].lstrip('.')
        value.update(rating=row['rating'], flag=row['flag'], tags=json.loads(row['tags']))
        value.update(json.loads(row['metadata'] or '{}'))
        return value

    def add(self, path: Path, name: str, source='import', source_key=None):
        with self.lock, self.connection() as db:
            if source_key:
                old = db.execute('SELECT * FROM assets WHERE source_key=?', (source_key,)).fetchone()
                if old:
                    return self.public(old)
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            checksum = digest.hexdigest()
            # Store identical bytes once, including imports with different names.
            existing = db.execute('SELECT suffix FROM assets WHERE digest=? LIMIT 1', (checksum,)).fetchone()
            suffix = existing['suffix'] if existing else path.suffix.lower()
            dest = self.blobs / (checksum + suffix)
            if not dest.exists():
                temp = dest.with_name(token() + '.tmp')
                try:
                    shutil.copyfile(path, temp)
                    temp.replace(dest)
                finally:
                    temp.unlink(missing_ok=True)
            asset_id = token()
            db.execute('INSERT INTO assets(id,digest,suffix,name,bytes,created_at,source,source_key) VALUES(?,?,?,?,?,?,?,?)',
                       (asset_id, checksum, suffix, name, path.stat().st_size,
                        datetime.now(timezone.utc).isoformat(), source, source_key))
            return self.public(db.execute('SELECT * FROM assets WHERE id=?', (asset_id,)).fetchone())

    def migrate(self, uploaded: Path, extensions):
        # The unique source key makes migration resumable and incremental.
        with self.connection() as db:
            known = {row[0] for row in db.execute('SELECT source_key FROM assets WHERE source_key IS NOT NULL')}
        for folder in uploaded.iterdir():
            if not folder.is_dir() or len(folder.name) != 16:
                continue
            for path in sorted(folder.iterdir()):
                if str(path.relative_to(uploaded)) not in known and path.is_file() and path.suffix.lower() in extensions:
                    self.add(path, path.name.split('_', 1)[-1], 'previous-import', str(path.relative_to(uploaded)))

    def get(self, asset_id):
        with self.connection() as db:
            row = db.execute('SELECT * FROM assets WHERE id=?', (asset_id,)).fetchone()
        if not row:
            raise HTTPException(404, '素材不存在')
        return row

    @staticmethod
    def _records(db, ids):
        records = {row['id']: row for row in db.execute(
            'SELECT * FROM assets WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids)}
        if any(asset_id not in records for asset_id in ids):
            raise HTTPException(404, '素材不存在')
        return records

    def path(self, asset_id):
        row = self.get(asset_id)
        path = self.blobs / (row['digest'] + row['suffix'])
        if not path.is_file():
            raise HTTPException(404, '素材文件缺失，请重新导入')
        return path

    def detail(self, asset_id, inspect):
        row = self.get(asset_id)
        if row['metadata'] is None:
            with self.connection() as db:
                shared = db.execute('SELECT metadata FROM assets WHERE digest=? AND suffix=? AND metadata IS NOT NULL LIMIT 1', (row['digest'], row['suffix'])).fetchone()
            meta = json.loads(shared['metadata']) if shared else inspect(self.path(asset_id))
            meta.pop('name', None)
            meta.pop('bytes', None)
            with self.connection() as db:
                db.execute('UPDATE assets SET metadata=? WHERE id=?', (json.dumps(meta), asset_id))
            row = self.get(asset_id)
        return self.public(row)

    def listing(self, q='', format='', collection='', trash=False, sort='newest', offset=0, limit=60, rating=0, flag='', tag='', direction=''):
        if not 1 <= limit <= 120 or offset < 0 or offset > 1_000_000:
            raise HTTPException(400, '分页范围无效')
        orders = {'newest':'created_at DESC, id', 'oldest':'created_at, id', 'name':'name COLLATE NOCASE, id', 'size':'bytes DESC, id', 'rating':'rating DESC, name COLLATE NOCASE, id'}
        if sort not in orders:
            raise HTTPException(400, '排序方式无效')
        if direction not in {'', 'asc', 'desc'}:
            raise HTTPException(400, '排序方向无效')
        order = orders[sort]
        if direction:
            field = {'newest':'created_at', 'oldest':'created_at', 'name':'name COLLATE NOCASE', 'size':'bytes', 'rating':'rating'}[sort]
            order = field + ' ' + direction.upper() + (', name COLLATE NOCASE, id' if sort == 'rating' else ', id')
        # Examples share durable storage and batch resolution, not the user's library.
        # Filtering in SQL keeps totals, pagination, search and trash consistent.
        where, args = ["trashed=?", "source NOT LIKE 'example:%'", "source NOT LIKE 'sample:%'"], [int(trash)]
        if q:
            where.append('instr(lower(name),lower(?))>0'); args.append(q[:200])
        if format:
            formats = list(dict.fromkeys(value.strip().lower().lstrip('.') for value in format.split(',') if value.strip()))
            if len(formats) > 32 or any(not re.fullmatch(r'[a-z0-9]{1,12}', value) for value in formats):
                raise HTTPException(400, '格式筛选无效')
            if formats:
                where.append('suffix IN (' + ','.join('?' for _ in formats) + ')')
                args.extend('.' + value for value in formats)
        if collection:
            self.require_collection(collection)
            where.append('id IN (SELECT asset_id FROM members WHERE collection_id=?)'); args.append(collection)
        if not 0 <= rating <= 5 or flag not in {'','pick','reject','none'}:
            raise HTTPException(400,'星级或标记无效')
        if rating:
            where.append('rating>=?');args.append(rating)
        if flag:
            where.append('flag=?');args.append('' if flag=='none' else flag)
        if tag:
            where.append('EXISTS (SELECT 1 FROM json_each(assets.tags) WHERE value=?)');args.append(tag[:40])
        clause = ' AND '.join(where)
        with self.connection() as db:
            total = db.execute('SELECT count(*) FROM assets WHERE ' + clause, args).fetchone()[0]
            rows = db.execute('SELECT * FROM assets WHERE ' + clause + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?', args + [limit, offset]).fetchall()
        return {'items':[self.public(row) for row in rows], 'total':total, 'offset':offset, 'limit':limit}

    def annotate(self, ids, changes):
        if not 1 <= len(ids) <= 600 or not changes or set(changes)-{'rating','flag','tags'}:
            raise HTTPException(400,'请选择素材和有效的标记字段')
        with self.connection() as db:
            self._records(db, ids)
            if 'rating' in changes and (type(changes['rating']) is not int or not 0 <= changes['rating'] <= 5):
                raise HTTPException(400,'星级需要 0–5 的整数')
            if 'flag' in changes and (not isinstance(changes['flag'],str) or changes['flag'] not in {'','pick','reject'}):
                raise HTTPException(400,'选片标记无效')
            if 'tags' in changes:
                tags=changes['tags']
                if not isinstance(tags,list) or len(tags)>20 or any(not isinstance(t,str) or not t.strip() or len(t)>40 for t in tags):
                    raise HTTPException(400,'最多 20 个标签，每个标签需要 1–40 个字符')
                changes={**changes,'tags':json.dumps(list(dict.fromkeys(t.strip() for t in tags)),ensure_ascii=False)}
            fields=', '.join(f'{key}=?' for key in changes)
            db.executemany('UPDATE assets SET '+fields+' WHERE id=?',[(*changes.values(),asset_id) for asset_id in ids])
            records = self._records(db, ids)
            return {'items':[self.public(records[i]) for i in ids]}

    def trash(self, ids, trashed):
        if not 1 <= len(ids) <= 600:
            raise HTTPException(400, '请选择 1–600 项素材')
        with self.connection() as db:
            self._records(db, ids)
            db.executemany('UPDATE assets SET trashed=? WHERE id=?', [(int(trashed), i) for i in ids])
        return {'updated':len(ids), 'trashed':trashed}

    def batch(self, ids):
        if not 1 <= len(ids) <= 600:
            raise HTTPException(400, '一批需要 1–600 张素材')
        # Preserve duplicates and ordering: entries are independent from blob identity.
        batch_id = token()
        with self.connection() as db:
            records = self._records(db, ids)
            if any(not (self.blobs/(r['digest']+r['suffix'])).is_file() for r in records.values()):
                raise HTTPException(404, '素材文件缺失，请重新导入')
            db.execute('INSERT INTO batches VALUES(?,?)', (batch_id, json.dumps(ids)))
        return self.resolve_batch(batch_id)

    def resolve_batch(self, batch_id):
        with self.connection() as db:
            row = db.execute('SELECT asset_ids FROM batches WHERE id=?', (batch_id,)).fetchone()
            if not row:
                return None
            ids = json.loads(row[0])
            indexed = self._records(db, ids)
        # Engine manifests and natural sorting retain original names. Hard links
        # share the content-addressed inode and introduce no second file copy.
        folder = self.root / 'batches' / batch_id
        folder.mkdir(parents=True, exist_ok=True)
        paths, records = [], []
        for index, asset_id in enumerate(ids):
            record = indexed.get(asset_id)
            if record is None:
                raise HTTPException(404, '素材不存在')
            source = self.blobs / (record['digest'] + record['suffix'])
            if not source.is_file():
                raise HTTPException(404, '素材文件缺失，请重新导入')
            records.append(self.public(record))
            original = Path(record['name'])
            name = re.sub(r'[^\w.\-]', '_', original.stem)[:100] + original.suffix.lower()
            target = folder / f'{index:04d}_{name}'
            with self.lock:
                if not target.exists():
                    target.hardlink_to(source)
            paths.append(target)
        return {'batch_id':batch_id, 'asset_ids':ids, 'names':[r['name'] for r in records],
                'annotations':[{k:r[k] for k in ('rating','flag','tags')} for r in records],
                'paths':paths, 'count':len(ids), 'kind':'assets'}

    def require_collection(self, collection_id):
        with self.connection() as db:
            row = db.execute('SELECT * FROM collections WHERE id=?', (collection_id,)).fetchone()
        if not row:
            raise HTTPException(404, '集合不存在')
        return row

    def collections(self):
        with self.connection() as db:
            return {'items':[dict(row) for row in db.execute('''SELECT c.*, count(a.id) AS count FROM collections c
                LEFT JOIN members m ON c.id=m.collection_id LEFT JOIN assets a ON a.id=m.asset_id AND a.trashed=0
                  AND a.source NOT LIKE 'example:%' AND a.source NOT LIKE 'sample:%'
                GROUP BY c.id ORDER BY c.name COLLATE NOCASE''')]}

    def collection(self, name, collection_id=None):
        name = name.strip()
        if not name or len(name) > 80:
            raise HTTPException(400, '集合名称需要 1–80 个字符')
        if collection_id:
            self.require_collection(collection_id)
        with self.connection() as db:
            collection_id = collection_id or token()
            db.execute('INSERT INTO collections VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name', (collection_id, name))
        return {'id':collection_id, 'name':name}

    def members(self, collection_id, ids, remove=False):
        self.require_collection(collection_id)
        if not 1 <= len(ids) <= 600:
            raise HTTPException(400, '请选择 1–600 项素材')
        with self.connection() as db:
            self._records(db, ids)
            db.executemany('DELETE FROM members WHERE collection_id=? AND asset_id=?' if remove else
                           'INSERT OR IGNORE INTO members VALUES(?,?)', [(collection_id, i) for i in ids])
        return {'updated':len(ids)}

    def delete_collection(self, collection_id):
        self.require_collection(collection_id)
        with self.connection() as db:
            db.execute('DELETE FROM collections WHERE id=?', (collection_id,))
        return {'deleted':collection_id}
