from concurrent.futures import ThreadPoolExecutor
from threading import Event
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv('API_TOKEN', raising=False)
    monkeypatch.delenv('QWEN_BASE_URL', raising=False)
    with TestClient(create_app(tmp_path), base_url="http://localhost") as c: yield c


def upload(client, body=b'name,amount\n Alice ,"$1,200"\n', name='input.csv'):
    result = client.post('/api/datasets', files={'file': (name, body, 'text/csv')})
    assert result.status_code == 201, result.text
    return result.json()


def test_full_workflow_and_persistence(client, tmp_path):
    data = upload(client); source = tmp_path / (data['id'] + '.csv'); original = source.read_bytes()
    result = client.post(f"/api/datasets/{data['id']}/runs", json={'columns': [{'column': 'name'}, {'column': 'amount', 'kind': 'number'}]})
    assert result.status_code == 201, result.text
    run = result.json(); downloaded = client.get(f"/api/runs/{run['id']}/download")
    assert downloaded.status_code == 200 and 'Alice,1200' in downloaded.text
    report = client.get(f"/api/runs/{run['id']}/report").json()
    assert report['source_sha256'] == data['sha256'] and report['input_rows'] == report['output_rows'] == 1
    assert source.read_bytes() == original
    with TestClient(create_app(tmp_path), base_url="http://localhost") as reopened:
        assert len(reopened.get('/api/datasets').json()) == 1
        assert reopened.get('/api/runs').json()[0]['status'] == 'completed'
        assert reopened.get(f"/api/runs/{run['id']}/download").content == downloaded.content


def test_entry_and_template_workflows(client):
    data = client.post('/api/entries', json={'records': [{'id': '0012', 'name': 'Mira'}, {'id': '0013', 'name': 'Sam'}]})
    assert data.status_code == 201 and data.json()['profile']['rows'] == 2
    assert data.json()['profile']['preview'][0][0] == '0012'
    assert client.post('/api/entries', json={'records': [{'x': '1'}, {'y': '2'}]}).status_code == 422
    draft = client.post('/api/drafts', json={'template': 'Hello {name}. About {topic}.', 'values': {'name': 'Mira', 'topic': 'data'}})
    assert draft.status_code == 200 and draft.json()['body'] == 'Hello Mira. About data.'
    assert draft.json()['status'] == 'draft_for_review' and len(client.get('/api/actions').json()) == 2
    for template in ['{missing}', '{name.__class__}', '{name!r}', '{name:1000000}', '{']:
        assert client.post('/api/drafts', json={'template': template, 'values': {'name': 'Mira'}}).status_code == 422
    assert client.post('/api/drafts', json={'mode': 'qwen', 'template': 'Hello'}).status_code == 503


def test_calendar_timezone_escaping_and_folding(client):
    response = client.post('/api/events', json={'title': 'Review\nATTENDEE:evil', 'start': '2026-11-15T10:00:00+03:30', 'end': '2026-11-15T11:00:00+03:30', 'description': 'مراجعه ' * 100})
    assert response.status_code == 201
    calendar = client.get(f"/api/events/{response.json()['id']}/download").text
    assert 'DTSTART:20261115T063000Z' in calendar and 'SUMMARY:Review\\nATTENDEE:evil' in calendar
    assert '\r\nATTENDEE:' not in calendar
    assert all(len(line.encode()) <= 75 for line in calendar.split('\r\n'))
    for start, end in [('2026-01-01T10:00:00', '2026-01-01T11:00:00'), ('2026-01-01T12:00:00Z', '2026-01-01T11:00:00Z')]:
        assert client.post('/api/events', json={'title': 'x', 'start': start, 'end': end}).status_code == 422


def test_invalid_uploads_and_traversal(client, tmp_path):
    for body in [b'a,a\n1,2', b'a,b\n1', b'\xff\xff', b'']:
        assert client.post('/api/datasets', files={'file': ('bad.csv', body)}).status_code == 422
    assert client.post('/api/datasets', files={'file': ('bad.exe', b'x')}).status_code == 415
    assert not list(tmp_path.glob('*.csv'))
    assert upload(client, name='../../escape.csv')['name'] == 'escape.csv'
    assert client.get('/api/datasets/not-a-uuid').status_code == 404
    assert client.get('/api/runs/not-a-uuid/download').status_code == 404
    assert client.get('/api/datasets/00000000-0000-0000-0000-000000000000').status_code == 404


def test_failed_run_is_audited_without_output(client, tmp_path):
    data = upload(client, b'a\nbad\n')
    assert client.post(f"/api/datasets/{data['id']}/runs", json={'columns': [{'column': 'a', 'kind': 'number', 'invalid': 'reject'}]}).status_code == 422
    run = client.get('/api/runs').json()[0]
    assert run['status'] == 'failed' and 'Invalid numeric' in run['report']['error']
    assert client.get(f"/api/runs/{run['id']}/download").status_code == 409
    assert not list(tmp_path.glob('*.partial')) and not list(tmp_path.glob('*.dedup.sqlite'))
    assert client.post(f"/api/datasets/{data['id']}/runs", json={}).status_code == 201


def test_token_origin_and_security_headers(tmp_path, monkeypatch):
    monkeypatch.setenv('API_TOKEN', 'test-secret')
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.get('/api/health').status_code == 200 and client.get('/api/datasets').status_code == 401
        headers = {'Authorization': 'Bearer test-secret'}
        assert client.get('/api/datasets', headers=headers).status_code == 200
        assert client.post('/api/entries', headers={**headers, 'Origin': 'https://attacker.example'}, json={'records': [{'a': 'x'}]}).status_code == 403
        response = client.get('/')
        assert response.status_code == 200 and "script-src 'self'" in response.headers['content-security-policy']
        assert response.headers['x-content-type-options'] == 'nosniff'
        assert client.get('/api/health', headers={'Host': 'attacker.example'}).status_code == 400


def test_upload_resource_limit(tmp_path, monkeypatch):
    monkeypatch.setenv('MAX_UPLOAD_MB', '1')
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        assert client.post('/api/datasets', files={'file': ('big.csv', b'x\n' + b'a\n' * 600000)}).status_code == 413
        assert not list(tmp_path.glob('*.csv'))
        assert client.post('/api/entries', content=b'{}', headers={'Content-Length': str(3 * 1024 * 1024), 'Content-Type': 'application/json'}).status_code == 413
        # A missing Content-Length must not bypass the streaming body bound.
        result = client.post('/api/entries', content=iter([b'x' * 1048576] * 3), headers={'Content-Type': 'application/json'})
        assert result.status_code in (400, 413)
        assert client.get('/api/health').status_code == 200


def test_busy_processing_is_bounded(client, monkeypatch):
    import app.main as main
    data = upload(client); entered, release = Event(), Event(); original = main.clean
    def slow(*args):
        entered.set(); assert release.wait(5); return original(*args)
    monkeypatch.setattr(main, 'clean', slow)
    with ThreadPoolExecutor(2) as executor:
        first = executor.submit(client.post, f"/api/datasets/{data['id']}/runs", json={})
        try:
            assert entered.wait(5)
            assert client.post(f"/api/datasets/{data['id']}/runs", json={}).status_code == 409
        finally: release.set()
        assert first.result().status_code == 201


def test_ai_adapter_contract_and_error(client, monkeypatch):
    monkeypatch.setenv('QWEN_BASE_URL', 'http://inference.local/v1')
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return payload
    payload = {'model': 'Qwen/Qwen3.6-27B', 'choices': [{'message': {'content': 'Review this draft.'}}]}
    async def fake_post(self, url, **kwargs):
        assert url == 'http://inference.local/v1/chat/completions'
        assert kwargs['json']['model'] == 'Qwen/Qwen3.6-27B'
        return FakeResponse()
    monkeypatch.setattr(httpx.AsyncClient, 'post', fake_post)
    result = client.post('/api/drafts', json={'mode': 'qwen', 'template': 'Write a reply'})
    assert result.status_code == 200 and result.json()['body'] == 'Review this draft.'
    payload['model'] = 'unapproved-model'
    assert client.post('/api/drafts', json={'mode': 'qwen', 'template': 'Write'}).status_code == 502
    payload['model'] = 'Qwen/Qwen3.6-27B'; payload['choices'] = []
    assert client.post('/api/drafts', json={'mode': 'qwen', 'template': 'Write'}).status_code == 502
    assert len(client.get('/api/actions').json()) == 1


def test_recovery_records_interruption(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.delenv('API_TOKEN', raising=False)
    create_app(tmp_path)
    with sqlite3.connect(tmp_path / 'workbench.sqlite') as conn:
        conn.execute("INSERT INTO runs VALUES('interrupted','dataset','now','running','{}')")
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        run = client.get('/api/runs').json()[0]
        assert run['status'] == 'failed' and 'interrupted' in run['report']['error']
