import json
import logging
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

_redis_client = None


def get_redis():
    global _redis_client
    if _redis_client is not None:
        return _redis_client
    if "LocMemCache" in settings.CACHES["default"]["BACKEND"]:
        return None
    try:
        import redis

        _redis_client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        return _redis_client
    except Exception as exc:
        logger.warning("Redis client unavailable, using Django cache fallback: %s", exc)
        return None


def _state_key(session_id) -> str:
    return f"qs:{session_id}:state"


def _question_key(session_id, q_index: int) -> str:
    return f"qs:{session_id}:q:{q_index}"


def _online_key(session_id) -> str:
    return f"qs:{session_id}:online"


def _dist_key(session_id, question_id: int) -> str:
    return f"qs:{session_id}:q:{question_id}:dist"


def _answered_key(session_id, question_id: int) -> str:
    return f"qs:{session_id}:q:{question_id}:answered"


def _lb_key(session_id) -> str:
    return f"qs:{session_id}:lb"


def set_session_state(session_id, state: dict, ttl=7200):
    cache.set(_state_key(session_id), state, timeout=ttl)


def get_session_state(session_id) -> dict | None:
    return cache.get(_state_key(session_id))


def set_cached_question_payload(session_id, q_index: int, payload: dict, ttl=7200):
    cache.set(_question_key(session_id, q_index), payload, timeout=ttl)


def get_cached_question_payload(session_id, q_index: int) -> dict | None:
    return cache.get(_question_key(session_id, q_index))


def mark_user_online(session_id, user_id: int) -> int:
    r = get_redis()
    key = _online_key(session_id)
    if r is not None:
        r.sadd(key, str(user_id))
        r.expire(key, 7200)
        return r.scard(key)
    online = set(cache.get(key) or [])
    online.add(user_id)
    cache.set(key, list(online), timeout=7200)
    return len(online)


def mark_user_offline(session_id, user_id: int) -> int:
    r = get_redis()
    key = _online_key(session_id)
    if r is not None:
        r.srem(key, str(user_id))
        return r.scard(key)
    online = set(cache.get(key) or [])
    online.discard(user_id)
    cache.set(key, list(online), timeout=7200)
    return len(online)


def get_online_count(session_id) -> int:
    r = get_redis()
    key = _online_key(session_id)
    if r is not None:
        return r.scard(key)
    return len(cache.get(key) or [])


def record_answer_metrics(session_id, question_id: int, user_id: int, option_ids: list[int], is_text: bool = False):
    r = get_redis()
    ans_key = _answered_key(session_id, question_id)
    dist_key = _dist_key(session_id, question_id)
    if r is not None:
        pipe = r.pipeline()
        pipe.sadd(ans_key, str(user_id))
        pipe.expire(ans_key, 7200)
        if is_text:
            pipe.hincrby(dist_key, "text_submitted", 1)
        else:
            for oid in option_ids:
                pipe.hincrby(dist_key, str(oid), 1)
        pipe.expire(dist_key, 7200)
        res = pipe.execute()
        return r.scard(ans_key), r.hgetall(dist_key)

    answered = set(cache.get(ans_key) or [])
    answered.add(user_id)
    cache.set(ans_key, list(answered), timeout=7200)
    dist = cache.get(dist_key) or {}
    if is_text:
        dist["text_submitted"] = dist.get("text_submitted", 0) + 1
    else:
        for oid in option_ids:
            dist[str(oid)] = dist.get(str(oid), 0) + 1
    cache.set(dist_key, dist, timeout=7200)
    return len(answered), dist


def get_answer_metrics(session_id, question_id: int) -> tuple[int, dict]:
    r = get_redis()
    ans_key = _answered_key(session_id, question_id)
    dist_key = _dist_key(session_id, question_id)
    if r is not None:
        return r.scard(ans_key), r.hgetall(dist_key)
    return len(cache.get(ans_key) or []), cache.get(dist_key) or {}


def reset_question_metrics(session_id, question_ids: list[int]):
    r = get_redis()
    for qid in question_ids:
        if r is not None:
            r.delete(_answered_key(session_id, qid), _dist_key(session_id, qid))
        else:
            cache.delete(_answered_key(session_id, qid))
            cache.delete(_dist_key(session_id, qid))
    if r is not None:
        r.delete(_lb_key(session_id))
    else:
        cache.delete(_lb_key(session_id))


def update_live_leaderboard_score(session_id, user_id: int, score: float, total_time_ms: int):
    """Store deterministic tie-broken score in Redis ZSET: higher score wins, lower time breaks ties."""
    r = get_redis()
    if r is not None:
        composite = float(score) * 1_000_000_000.0 - float(total_time_ms)
        r.zadd(_lb_key(session_id), {str(user_id): composite})
        r.expire(_lb_key(session_id), 7200)


def should_broadcast_throttled(session_id, event_name: str, interval_seconds: int = 1) -> bool:
    """Rate-limit high-frequency broadcasts (e.g. 500 rapid joins/answers) to once per second."""
    key = f"qs:{session_id}:throttle:{event_name}"
    return cache.add(key, 1, timeout=interval_seconds)
