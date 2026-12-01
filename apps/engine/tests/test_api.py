from fastapi.testclient import TestClient
from photorecipelab.app import app


def test_info():
    client=TestClient(app)
    response=client.get('/api/workflows')
    assert response.status_code == 200
    assert any(row['id']=='colmap3d' for row in response.json())
    assert client.get('/').status_code==200


def test_no_job():
    client=TestClient(app)
    assert client.get('/api/jobs/invalid').status_code == 404


def test_job_end_to_end(tmp_path):
    import io, time
    import numpy as np
    from PIL import Image
    client=TestClient(app)
    files=[]
    for i in range(3):
        array=np.full((84,96,3), 40+i*20, np.uint8)
        buff=io.BytesIO()
        Image.fromarray(array).save(buff, format='PNG')
        files.append(('files',(f'{i:03}.png', buff.getvalue(), 'image/png')))
    response=client.post('/api/jobs', data={'method':'max', 'max_edge':'3200','fps':'24'}, files=files)
    assert response.status_code==200, response.text
    job=response.json()['job_id']
    for _ in range(250):
        response=client.get('/api/jobs/'+job)
        state=response.json()
        if state['status'] in ('finished','failed'):
            break
        time.sleep(.03)
    assert state['status']=='finished',state
    output_url=state['result']['outputs'][0]['url']
    assert client.get(output_url).status_code==200


def test_workspace_identity_is_persistent_private_and_independent(tmp_path):
    from photorecipelab.asset_store import AssetStore
    import re
    first = AssetStore(tmp_path / 'first')
    restarted = AssetStore(tmp_path / 'first')
    other = AssetStore(tmp_path / 'other')
    assert re.fullmatch(r'[a-f0-9]{32}', first.workspace_id)
    assert first.workspace_id == restarted.workspace_id
    assert first.workspace_id != other.workspace_id
    response = TestClient(app).get('/api/system').json()
    assert re.fullmatch(r'[a-f0-9]{32}', response['workspace_id'])
    assert response['workspace_id'] == TestClient(app).get('/api/system').json()['workspace_id']
