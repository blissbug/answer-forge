from uuid import uuid4

import app.main as main
import pytest


def test_stream_validation_releases_database_session(monkeypatch):
    sessions = []

    class FakeSession:
        def __enter__(self):
            sessions.append(self)
            self.closed = False
            return self

        def __exit__(self, *_args):
            self.closed = True

        def get(self, *_args):
            return object()

    monkeypatch.setattr(main, "SessionLocal", FakeSession)
    monkeypatch.setattr(main, "get_questionnaire_or_404", lambda *_args: None)
    monkeypatch.setattr(main, "get_workspace_or_404", lambda *_args: None)

    for endpoint in (main.stream_question_events, main.stream_questionnaire_events, main.stream_document_events):
        endpoint(uuid4(), None)
        assert sessions[-1].closed


@pytest.mark.asyncio
async def test_run_stream_sends_only_changed_runs(monkeypatch):
    snapshots = [
        [{"id": "one", "status": "RUNNING", "updated_at": "1"}, {"id": "two", "status": "RUNNING", "updated_at": "1"}],
        [{"id": "one", "status": "SUCCEEDED", "updated_at": "2"}, {"id": "two", "status": "RUNNING", "updated_at": "1"}],
    ]

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def get(self, *_args): return type("Questionnaire", (), {"workspace_id": uuid4()})()
        def scalars(self, *_args): return snapshots.pop(0)

    class FakeRequest:
        async def is_disconnected(self): return not snapshots

    async def no_sleep(_seconds): pass

    monkeypatch.setattr(main, "SessionLocal", FakeSession)
    monkeypatch.setattr(main, "stream_authorized", lambda *_args: True)
    monkeypatch.setattr(main, "_run_payload", lambda run: run)
    monkeypatch.setattr(main.asyncio, "sleep", no_sleep)
    response = main._sse_runs(FakeRequest(), questionnaire_id=uuid4())
    events = [event async for event in response.body_iterator if event.startswith("event:")]
    assert len(events) == 3
    assert events[-1].startswith("event: run.completed\n")
