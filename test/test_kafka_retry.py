import pytest

from utils.kafka_retry import KafkaRetryCounter


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.ttls = {}
        self.deleted = []

    def eval(self, _script, _numkeys, key, ttl):
        self.values[key] = self.values.get(key, 0) + 1
        self.ttls[key] = int(ttl)
        return self.values[key]

    def delete(self, key):
        self.deleted.append(key)
        self.values.pop(key, None)
        self.ttls.pop(key, None)


def test_increment_is_persistent_and_scoped_to_message():
    redis = FakeRedis()
    counter = KafkaRetryCounter("redis://unused", "retry", 3600, client=redis)

    assert counter.increment("group", "topic", 4, 162889) == 1
    assert counter.increment("group", "topic", 4, 162889) == 2
    assert counter.increment("group", "topic", 4, 162890) == 1
    assert redis.ttls["retry:group:topic:4:162889"] == 3600


def test_clear_removes_message_attempts():
    redis = FakeRedis()
    counter = KafkaRetryCounter("redis://unused", "retry", 3600, client=redis)

    counter.increment("group", "topic", 4, 162889)
    counter.clear("group", "topic", 4, 162889)

    assert "retry:group:topic:4:162889" not in redis.values
    assert redis.deleted == ["retry:group:topic:4:162889"]


def test_redis_errors_are_not_silently_replaced_by_memory_counter():
    class BrokenRedis:
        def eval(self, *_args):
            raise RuntimeError("redis unavailable")

    counter = KafkaRetryCounter("redis://unused", "retry", 3600, client=BrokenRedis())

    with pytest.raises(RuntimeError, match="redis unavailable"):
        counter.increment("group", "topic", 4, 162889)


def test_restart_continues_from_persisted_attempt():
    redis = FakeRedis()
    first_process = KafkaRetryCounter("redis://unused", "retry", 3600, client=redis)
    restarted_process = KafkaRetryCounter("redis://unused", "retry", 3600, client=redis)

    assert first_process.increment("group", "topic", 4, 162889) == 1
    assert restarted_process.increment("group", "topic", 4, 162889) == 2
