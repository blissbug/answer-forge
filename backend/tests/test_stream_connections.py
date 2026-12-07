from uuid import uuid4

import app.main as main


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
