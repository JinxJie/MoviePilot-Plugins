import json
from types import SimpleNamespace

from app.plugins.siteinsights import api_sites


def test_api_errors_redact_secret_key(monkeypatch):
    key = "SUPER_SECRET_API_KEY_123"
    site = SimpleNamespace(
        url="https://www.colapt.com/",
        domain="colapt.com",
        apikey=key,
        token="",
        cookie="",
        ua="agent",
        proxy=False,
    )

    class Fake:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def get_res(self, **kwargs):
            return SimpleNamespace(
                status_code=403,
                text=json.dumps({"error": {"message": f"invalid key {key}"}}),
            )

    monkeypatch.setattr(api_sites, "RequestUtils", Fake)
    result = api_sites.read_api_user(site)
    assert result is not None and not result.ok
    dumped = result.model_dump_json()
    assert key not in dumped
    assert key not in result.error
    assert "已隐藏" in result.error
    assert "apikey" not in json.dumps(result.model_dump()).lower()
    assert "cookie" not in json.dumps(result.model_dump()).lower()


def test_api_connection_errors_do_not_echo_exception_secrets(monkeypatch):
    key = "SUPER_SECRET_API_KEY_456"
    site = SimpleNamespace(
        url="https://www.colapt.com/",
        domain="colapt.com",
        apikey=key,
        token="",
        cookie="",
        ua="agent",
        proxy=False,
    )

    class Fake:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def close(self):
            return None

        def get_res(self, **kwargs):
            raise RuntimeError(f"failed with {key} cookie=SECRET")

    monkeypatch.setattr(api_sites, "RequestUtils", Fake)
    result = api_sites.read_api_user(site)
    assert result is not None and not result.ok
    dumped = result.model_dump_json()
    assert key not in dumped and "SECRET" not in dumped
    assert result.error in ("无法连接站点 API", "API 响应解析失败")
