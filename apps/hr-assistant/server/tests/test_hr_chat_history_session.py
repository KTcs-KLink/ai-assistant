import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import benefits_api


def test_history_key_follows_only_the_current_login(monkeypatch):
    monkeypatch.setattr(benefits_api, 'SESSIONS', {})
    app = FastAPI()
    app.include_router(benefits_api.router)
    with TestClient(app) as client:
        started = client.post('/api/benefits/session/reference')
        first = started.json()
        assert re.fullmatch('[a-f0-9]{64}', first['chat_history_key'])
        refreshed = client.get('/api/benefits/session')
        assert refreshed.json()['chat_history_key'] == first['chat_history_key']
        assert refreshed.json()['chat_history_expires_at'] == first['chat_history_expires_at']
        assert refreshed.headers['cache-control'] == started.headers['cache-control'] == 'no-store'
        assert client.delete('/api/benefits/session').status_code == 204
        assert client.get('/api/benefits/session').status_code == 401
        second = client.post('/api/benefits/session/reference').json()
        assert second['chat_history_key'] != first['chat_history_key']
