from src.observability.langfuse_tracing import with_langfuse_config


class FakeRunnable:
    pass


def test_langfuse_is_noop_without_credentials(monkeypatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    runnable = FakeRunnable()
    assert with_langfuse_config(runnable, component="Critic") is runnable
