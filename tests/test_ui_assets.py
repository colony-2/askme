"""Reloading a saved URL must pick up changed UI assets."""
import re

from fastapi.testclient import TestClient

from app import main


def test_asset_changes_get_new_urls_without_changing_session_url(tmp_path, monkeypatch):
    static = tmp_path / 'static'
    static.mkdir()
    (static / 'index.html').write_text('<link href="/static/style.css"><script src="/static/app.js"></script>')
    (static / 'style.css').write_text('body {color: black}')
    (static / 'app.js').write_text('void 0;')
    monkeypatch.setattr(main, 'STATIC', static)
    with TestClient(main.create_app(tmp_path / 'test.db')) as client:
        first = client.get('/?session=saved-session')
        old_url = re.search(r'href="([^"]+)"', first.text)[1]
        old_script = re.search(r'src="([^"]+)"', first.text)[1]
        assert first.headers['cache-control'] == 'no-cache'
        assert client.get(old_url).headers['cache-control'] == 'no-cache'
        (static / 'style.css').write_text('body {color: blue}')
        second = client.get('/?session=saved-session')
        new_url = re.search(r'href="([^"]+)"', second.text)[1]
        assert new_url != old_url
        assert re.search(r'src="([^"]+)"', second.text)[1] == old_script
        assert client.get(new_url).text == 'body {color: blue}'
        assert client.get('/api/sessions').json() == []
