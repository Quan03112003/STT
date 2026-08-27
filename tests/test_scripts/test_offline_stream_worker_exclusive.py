from scripts import offline_stream_worker as worker


class FakeRedis:
    def __init__(self):
        self.generation = 0
        self.values = {}

    def eval(self, _script, _numkeys, generation_key, leader_key, consumer):
        self.generation += 1
        self.values[leader_key] = f"{self.generation}:{consumer}".encode()
        return self.generation

    def get(self, key):
        return self.values.get(key)


def test_newest_worker_supersedes_previous_leader(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(worker, "CONSUMER", "worker-old")
    old_token = worker.claim_exclusive_leadership(redis)
    monkeypatch.setattr(worker, "LEADER_TOKEN", old_token)
    assert worker.is_active_leader(redis)

    monkeypatch.setattr(worker, "CONSUMER", "worker-new")
    new_token = worker.claim_exclusive_leadership(redis)
    assert not worker.is_active_leader(redis)

    monkeypatch.setattr(worker, "LEADER_TOKEN", new_token)
    assert worker.is_active_leader(redis)


def test_pending_message_is_not_stolen_after_one_second():
    assert worker.PENDING_CLAIM_IDLE_MS >= 60_000
