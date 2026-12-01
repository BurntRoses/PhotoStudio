"""Persistent assets, ordered snapshots, trash and local API validation."""
import importlib
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from photorecipelab.asset_store import AssetStore


@pytest.fixture
def library(tmp_path, monkeypatch):
    module = importlib.import_module('photorecipelab.app')
    store = AssetStore(tmp_path)
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    monkeypatch.setattr(module, 'ASSETS', store)
    monkeypatch.setattr(module, 'UPLOADED', uploads)
    monkeypatch.setattr(module, 'SETS', {})
    return store, TestClient(module.app), module


def photos():
    stream = io.BytesIO()
    Image.new('RGB', (64, 48), (40, 80, 120)).save(stream, format='PNG')
    return [('files', ('first.png', stream.getvalue(), 'image/png')),
            ('files', ('second.png', stream.getvalue(), 'image/png'))]


def test_dedupe_preserves_entries_names_and_metadata(library):
    store, client, _ = library
    result = client.post('/api/assets/import', files=photos())
    assert result.status_code == 200, result.text
    items = result.json()['items']
    assert items[0]['id'] != items[1]['id']
    assert len(list(store.blobs.iterdir())) == 1
    assert client.get('/api/assets', params={'q':'second','format':'png'}).json()['total'] == 1
    detail = client.get('/api/assets/' + items[0]['id']).json()
    assert (detail['width'], detail['height'], detail['source_bit_depth']) == (64, 48, 8)
    assert detail['name'] == 'first.png'
    assert client.get('/api/assets/' + items[0]['id'] + '/preview?edge=160').status_code == 200
    assert 'digest' not in detail and 'source_key' not in detail
    assert client.get('/library/library.sqlite3').status_code == 404


def test_ordered_snapshot_survives_trash_restart_and_reimport(library):
    store, client, module = library
    items = client.post('/api/assets/import', files=photos()).json()['items']
    ids = [i['id'] for i in items]
    batch = client.post('/api/assets/batches', json={'asset_ids':ids[::-1]+ids[:1]}).json()
    assert batch['names'] == ['second.png','first.png','first.png']
    assert client.patch('/api/assets', json={'asset_ids':ids,'trashed':True}).status_code == 200
    assert client.get('/api/assets').json()['total'] == 0
    assert client.get('/api/assets?trash=true').json()['total'] == 2
    module.SETS.clear()
    module.ASSETS = AssetStore(store.root.parents[1])
    restored = client.get('/api/import/' + batch['batch_id']).json()
    assert restored['asset_ids'] == ids[::-1]+ids[:1]
    assert client.get('/api/import/' + batch['batch_id'] + '/preview/0?edge=160').status_code == 200
    assert client.patch('/api/assets', json={'asset_ids':ids,'trashed':False}).status_code == 200
    assert client.get('/api/assets').json()['total'] == 2


def test_collections_search_pagination_and_atomic_validation(library):
    _, client, _ = library
    ids = [i['id'] for i in client.post('/api/assets/import', files=photos()).json()['items']]
    collection = client.post('/api/collections', json={'name':'Travel'}).json()['id']
    assert client.post(f'/api/collections/{collection}/members', json={'asset_ids':ids}).status_code == 200
    assert client.get('/api/assets', params={'collection':collection,'limit':1,'sort':'name','offset':1}).json()['items'][0]['name'] == 'second.png'
    response = client.request('DELETE', f'/api/collections/{collection}/members', json={'asset_ids':ids[:1]})
    assert response.status_code == 200
    assert client.get('/api/assets', params={'collection':collection}).json()['total'] == 1
    assert client.patch('/api/assets', json={'asset_ids':ids+['bad'],'trashed':True}).status_code == 404
    assert client.get('/api/assets').json()['total'] == 2
    assert client.patch(f'/api/collections/{collection}', json={'name':'Renamed'}).status_code == 200
    assert client.delete(f'/api/collections/{collection}').status_code == 200
    assert client.get('/api/assets').json()['total'] == 2


@pytest.mark.parametrize('path', ['/api/assets?limit=121','/api/assets?offset=-1', '/api/assets?sort=path',
                                  '/api/assets/not-a-token','/api/assets/0000000000000000/preview?edge=1'])
def test_invalid_queries(library, path):
    assert library[1].get(path).status_code in {400,404}


def test_import_rejects_unsupported_or_empty_without_partial_entries(library):
    _, client, _ = library
    assert client.post('/api/assets/import', files=photos()+[('files',('bad.exe',b'x'))]).status_code == 400
    assert client.get('/api/assets').json()['total'] == 0
    assert client.post('/api/assets/import', files=[('files',('empty.png',b''))]).status_code == 400
    assert client.post('/api/assets/import', files=photos(), headers={'origin':'https://unrelated.example'}).status_code == 403
    assert client.post('/api/assets/batches', json={'asset_ids':[]}).status_code == 400
    assert client.post('/api/collections', json={'name':'   '}).status_code == 400


def test_incremental_legacy_migration_is_idempotent(library):
    store, client, module = library
    folder = module.UPLOADED / '1234567890abcdef'
    folder.mkdir()
    (folder / '0000_first.png').write_bytes(photos()[0][1][1])
    first = client.get('/api/assets').json()
    assert first['total'] == 1
    assert client.get('/api/assets').json()['items'][0]['id'] == first['items'][0]['id']
    batch = client.get('/api/import/1234567890abcdef').json()
    assert batch['asset_ids'] == [first['items'][0]['id']]
    assert batch['names'] == ['first.png']


def test_batch_retains_natural_names_and_job_context(library):
    import time
    from photorecipelab.geometry_quality import natural_key
    store, client, module = library
    files = [('files', (name, photos()[0][1][1], 'image/png')) for name in ['view_10.png','view_2.png']]
    ids = [i['id'] for i in client.post('/api/assets/import', files=files).json()['items']]
    batch = client.post('/api/assets/batches', json={'asset_ids':ids}).json()
    resolved = module._get_batch(batch['batch_id'])
    assert [p.name.split('_',1)[1] for p in sorted(resolved['paths'],key=natural_key)] == ['view_2.png','view_10.png']
    job = client.post('/api/run', json={'batch_id':batch['batch_id'],'method':'max',
        'max_edge':1600,'client_task_id':'task-A','task_name':'Travel','run_number':2}).json()['job_id']
    for _ in range(200):
        record = client.get('/api/jobs/'+job).json()
        if record['status'] not in {'queued','running'}:
            break
        time.sleep(.01)
    assert record['status'] == 'finished', record
    assert record['client_task_id'] == 'task-A' and record['run_number'] == 2
    assert 'client_task_id' not in record['settings']
    assert client.get('/api/jobs?limit=200').json()['items'][0]['task_name'] == 'Travel'


def test_import_inspects_once_and_reports_corrupt_file(library, monkeypatch):
    store, client, module = library
    inspect = module._inspect_one
    calls = []
    def tracked(path):
        calls.append(path)
        return inspect(path)
    monkeypatch.setattr(module, '_inspect_one', tracked)
    result = client.post('/api/assets/import', files=photos()+[('files', ('broken.png', b'not an image', 'image/png'))]).json()
    assert result['items'][0]['width'] == 64
    assert result['items'][-1]['invalid'] is True
    count = len(calls)
    ids = [a['id'] for a in result['items'][:2]]
    batch = client.post('/api/assets/batches', json={'asset_ids':ids}).json()['batch_id']
    assert client.get(f'/api/import/{batch}/check?method=average').status_code == 200
    client.get('/api/assets/'+ids[0])
    assert len(calls) == count


def test_asset_annotations_validate_persist_and_follow_order(library):
    store, client, module = library
    ids = [i['id'] for i in client.post('/api/assets/import', files=photos()).json()['items']]
    payload = {'asset_ids':ids[:1], 'changes':{'rating':4,'flag':'pick','tags':['星空','冬季']}}
    response = client.patch('/api/assets/annotations', json=payload)
    assert response.status_code == 200, response.text
    assert client.get('/api/assets?rating=3&flag=pick&tag=星空').json()['total'] == 1
    batch = client.post('/api/assets/batches', json={'asset_ids':ids[::-1]}).json()
    assert batch['annotations'][0]['rating'] == 0
    assert batch['annotations'][1] == payload['changes']
    module.ASSETS = AssetStore(store.root.parents[1])
    assert client.get('/api/import/'+batch['batch_id']).json()['annotations'] == batch['annotations']
    for change in [{'rating':6},{'rating':2.5},{'flag':'bad'},{'tags':['x'*81]},{'name':'escape'}]:
        assert client.patch('/api/assets/annotations', json={'asset_ids':ids,'changes':change}).status_code == 400
    assert client.patch('/api/assets/annotations',json=payload,headers={'Origin':'https://unrelated.example'}).status_code == 403
    assert client.get('/api/assets/'+ids[0]).json()['rating'] == 4


def test_bulk_annotations_preserve_duplicates_fields_and_atomic_validation(library):
    store, client, _ = library
    ids = [item['id'] for item in client.post('/api/assets/import', files=photos()).json()['items']]
    store.annotate(ids[:1], {'flag': 'pick', 'tags': ['原有']})
    ordered = [ids[1], ids[0]] * 300
    response = client.patch('/api/assets/annotations', json={'asset_ids': ordered, 'changes': {'rating': 3}})
    assert response.status_code == 200, response.text
    items = response.json()['items']
    assert [item['id'] for item in items] == ordered
    assert items[1]['flag'] == 'pick' and items[1]['tags'] == ['原有']
    assert all(item['rating'] == 3 for item in items)
    assert client.patch('/api/assets/annotations', json={
        'asset_ids': ids + ['0000000000000000'], 'changes': {'rating': 5}}).status_code == 404
    assert all(store.get(asset_id)['rating'] == 3 for asset_id in ids)
    collection = store.collection('原子检查')['id']
    assert client.post(f'/api/collections/{collection}/members', json={
        'asset_ids': ids + ['0000000000000000']}).status_code == 404
    assert store.listing(collection=collection)['total'] == 0


def test_bulk_annotation_database_failure_rolls_back_every_row(library):
    import sqlite3
    store, client, _ = library
    ids = [item['id'] for item in client.post('/api/assets/import', files=photos()).json()['items']]
    with store.connection() as db:
        db.execute("""CREATE TRIGGER reject_second BEFORE UPDATE OF rating ON assets
                      WHEN NEW.name = 'second.png' BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='fixture failure'):
        store.annotate(ids, {'rating': 4})
    assert all(store.get(asset_id)['rating'] == 0 for asset_id in ids)


def test_examples_stay_outside_user_library_search_trash_and_counts(library):
    store, client, _ = library
    photo = client.post('/api/assets/import', files=photos()).json()['items'][0]
    example = store.add(store.path(photo['id']), 'example.png', 'example:portrait', 'example:portrait')
    sequence = store.add(store.path(photo['id']), 'sample.png', 'sample:sequence', 'sample:sequence:1')
    collection = client.post('/api/collections', json={'name':'Review'}).json()['id']
    client.post(f'/api/collections/{collection}/members', json={'asset_ids':[photo['id'],example['id'],sequence['id']]})
    assert client.get('/api/assets').json()['total'] == 2
    assert client.get('/api/assets?q=example').json()['total'] == 0
    assert client.get('/api/collections').json()['items'][0]['count'] == 1
    assert client.get('/api/assets',params={'collection':collection}).json()['total'] == 1
    store.trash([example['id'],sequence['id']], True)
    assert client.get('/api/assets?trash=true').json()['total'] == 0
    assert store.resolve_batch(store.batch([sequence['id'],example['id']])['batch_id'])['count'] == 2


def sortable_photos(client, store):
    files = []
    for index, (name, format) in enumerate([
        ('Alpha.png', 'PNG'), ('beta.jpg', 'JPEG'), ('gamma.tif', 'TIFF'),
        ('zeta.png', 'PNG'), ('Alpha.png', 'PNG'),
    ]):
        stream = io.BytesIO()
        Image.new('RGB', (64, 48), (index * 20, 80, 120)).save(stream, format=format)
        files.append(('files', (name, stream.getvalue())))
    response = client.post('/api/assets/import', files=files)
    assert response.status_code == 200, response.text
    items = response.json()['items']
    with store.connection() as db:
        for item, day, size, rating in zip(items, [3, 1, 2, 4, 3], [10, 20, 30, 40, 10], [4, 2, 0, 3, 4]):
            db.execute('UPDATE assets SET created_at=?, bytes=?, rating=? WHERE id=?',
                       (f'2026-01-{day:02d}T00:00:00+00:00', size, rating, item['id']))
    return items


@pytest.mark.parametrize(('sort', 'field', 'legacy_direction'), [
    ('newest', 'created_at', 'desc'), ('oldest', 'created_at', 'asc'),
    ('name', 'name', 'asc'), ('size', 'bytes', 'desc'), ('rating', 'rating', 'desc'),
])
def test_asset_sort_direction_and_stable_pagination(library, sort, field, legacy_direction):
    store, client, _ = library
    sortable_photos(client, store)
    legacy = client.get('/api/assets', params={'sort': sort}).json()['items']
    explicit = client.get('/api/assets', params={'sort': sort, 'direction': legacy_direction}).json()['items']
    assert [item['id'] for item in legacy] == [item['id'] for item in explicit]
    for direction in ('asc', 'desc'):
        query = {'sort': sort, 'direction': direction}
        full = client.get('/api/assets', params=query).json()['items']
        values = [item[field].lower() if field == 'name' else item[field] for item in full]
        assert values == sorted(values, reverse=direction == 'desc')
        pages = [client.get('/api/assets', params={**query, 'offset': offset, 'limit': 2}).json()
                 for offset in range(0, len(full), 2)]
        assert all(page['total'] == len(full) for page in pages)
        assert [item['id'] for page in pages for item in page['items']] == [item['id'] for item in full]
        # Equal keys have a fixed ID tie-breaker across repeated queries and pages.
        duplicates = [item['id'] for item in full if item['name'] == 'Alpha.png']
        assert duplicates == sorted(duplicates)


def test_multiple_asset_formats_share_search_collection_trash_and_pagination(library):
    store, client, _ = library
    items = sortable_photos(client, store)
    first = client.get('/api/assets', params={'format': '.PNG, jpg,PNG', 'sort': 'name', 'direction': 'desc', 'limit': 2}).json()
    assert first['total'] == 4
    assert [item['name'] for item in first['items']] == ['zeta.png', 'beta.jpg']
    second = client.get('/api/assets', params={'format': 'png,jpg', 'sort': 'name', 'direction': 'desc', 'limit': 2, 'offset': 2}).json()
    assert len({item['id'] for item in first['items'] + second['items']}) == 4
    assert client.get('/api/assets', params={'format': 'jpg'}).json()['total'] == 1
    assert client.get('/api/assets', params={'format': ''}).json()['total'] == 5
    collection = store.collection('Mixed')['id']
    store.members(collection, [item['id'] for item in items[:3]])
    query = {'format': 'png,jpg', 'collection': collection, 'q': 'a'}
    assert client.get('/api/assets', params=query).json()['total'] == 2
    store.trash([items[0]['id']], True)
    active = client.get('/api/assets', params=query).json()
    trashed = client.get('/api/assets', params={**query, 'trash': 'true'}).json()
    assert active['total'] == 1 and active['items'][0]['name'] == 'beta.jpg'
    assert trashed['total'] == 1 and trashed['items'][0]['id'] == items[0]['id']


@pytest.mark.parametrize('query', [
    {'direction': 'sideways'}, {'direction': 'desc; DROP TABLE assets'},
    {'format': "png'); DROP TABLE assets;--"}, {'format': ','.join('x' + str(i) for i in range(33))},
])
def test_asset_sort_and_format_queries_reject_invalid_values(library, query):
    _, client, _ = library
    assert client.get('/api/assets', params=query).status_code == 400
    assert client.get('/api/assets').status_code == 200
