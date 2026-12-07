from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.main as main


def test_rate_limit_returns_429(monkeypatch):
    monkeypatch.setattr(main, "cleanup_expired", lambda: None)
    monkeypatch.setattr(main.Redis, "from_url", lambda *args, **kwargs: SimpleNamespace(eval=lambda *args: 121))
    with TestClient(main.app) as client:
        response = client.get("/auth/status")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"


def test_cleanup_removes_expired_records_and_files(monkeypatch, tmp_path):
    removed = []
    questionnaire = SimpleNamespace(storage_path="questionnaire.csv")
    document = SimpleNamespace(id=1, storage_path="document.pdf")

    class Database:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, statement): pass
        def scalars(self, statement):
            model = statement.column_descriptions[0]["entity"]
            return SimpleNamespace(all=lambda: [questionnaire] if model is main.Questionnaire else [document])
        def delete(self, record): removed.append(record)
        def flush(self): pass
        def commit(self): pass

    monkeypatch.setattr(main, "SessionLocal", Database)
    monkeypatch.setattr(main, "get_storage", lambda: SimpleNamespace(delete=lambda path: removed.append(path)))
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(storage_path=tmp_path))
    main.cleanup_expired()
    assert removed == ["questionnaire.csv", questionnaire, "document.pdf", document]
