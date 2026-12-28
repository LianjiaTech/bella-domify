from redis import Redis


class KafkaRetryCounter:
    """Persist Kafka message processing attempts in Redis."""

    _INCREMENT_SCRIPT = """
    local attempts = redis.call('INCR', KEYS[1])
    redis.call('EXPIRE', KEYS[1], ARGV[1])
    return attempts
    """

    def __init__(self, redis_url, key_prefix, ttl_seconds, client=None):
        self.client = client or Redis.from_url(redis_url, decode_responses=True)
        self.key_prefix = key_prefix.rstrip(":")
        self.ttl_seconds = int(ttl_seconds)

    def _key(self, group_id, topic, partition, offset):
        return f"{self.key_prefix}:{group_id}:{topic}:{partition}:{offset}"

    def increment(self, group_id, topic, partition, offset):
        return int(self.client.eval(
            self._INCREMENT_SCRIPT,
            1,
            self._key(group_id, topic, partition, offset),
            self.ttl_seconds,
        ))

    def clear(self, group_id, topic, partition, offset):
        self.client.delete(self._key(group_id, topic, partition, offset))
