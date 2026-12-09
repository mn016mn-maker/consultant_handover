"""Redis 연결 복구 정책. 쓰기는 완료 표식/기존 dedupe로 중복 실행을 방지한다."""
import asyncio
from uuid import uuid4

from redis.asyncio import from_url
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import AuthenticationError, AuthorizationError, ConnectionError, TimeoutError
from app.observability import logger


# 실행 완료 응답이 소실되어도 뒤늦은 재시도가 새 HITL 상태를 덮어쓰거나 지우지 않는다.
_WRITE_ONCE = """
local done = redis.call('GET', KEYS[2])
if done then return tonumber(done) end
local result = 1
if ARGV[1] == 'SET' then
    redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
else
    result = redis.call('DEL', KEYS[1])
end
redis.call('SET', KEYS[2], tostring(result), 'EX', 300)
return result
"""


class ResilientRedis:
    """이 앱에서 사용하는 명령만 제공한다. 연결 풀은 요청 간 공유한다."""
    def __init__(self, client):
        self._client = client

    async def _retry(self, command, *args, **kwargs):
        delays = (0.2, 0.5)
        for attempt in range(3):
            try:
                return await command(*args, **kwargs)
            except (AuthenticationError, AuthorizationError):
                raise
            except (ConnectionError, TimeoutError, ConnectionResetError, BrokenPipeError) as exc:
                if attempt == 2:
                    raise
                # redis-py는 명령 실패 시 해당 연결을 disconnect하고 다음 명령에서 재연결한다.
                # 다른 요청의 연결에 영향을 주는 전체 풀 disconnect는 하지 않는다.
                logger.warning("Redis 연결 복구 재시도 | 추가시도=%d | 대기초=%.1f | 오류유형=%s",
                               attempt + 1, delays[attempt], type(exc).__name__)
                await asyncio.sleep(delays[attempt])

    async def get(self, key):
        return await self._retry(self._client.get, key)

    async def lrange(self, key, start, end):
        return await self._retry(self._client.lrange, key, start, end)

    async def scan_iter(self, *, match):
        cursor = 0
        while True:
            cursor, keys = await self._retry(self._client.scan, cursor=cursor, match=match)
            for key in keys:
                yield key
            if int(cursor) == 0:
                break

    async def eval(self, script, numkeys, *args):
        # 현재 호출자는 message_id 중복 방지가 있는 대화이력 저장 스크립트뿐이다.
        return await self._retry(self._client.eval, script, numkeys, *args)

    async def set(self, key, value, *, ex):
        marker = f"{key}:retry:{uuid4().hex}"
        result = await self._retry(self._client.eval, _WRITE_ONCE, 2,
                                   key, marker, "SET", value, str(ex))
        return bool(result)

    async def delete(self, key):
        marker = f"{key}:retry:{uuid4().hex}"
        return await self._retry(self._client.eval, _WRITE_ONCE, 2,
                                 key, marker, "DEL", "", "0")

    async def aclose(self):
        await self._client.aclose()


def create_redis_client(redis_url: str) -> ResilientRedis:
    # URL 옵션이 있으면 redis-py의 URL 우선순위를 따른다.
    # SDK 내부 재시도는 꺼서 공통 재시도와 중첩되지 않게 한다.
    client = from_url(redis_url, decode_responses=True,
                      socket_connect_timeout=5, socket_timeout=5,
                      health_check_interval=30, socket_keepalive=True,
                      retry=Retry(NoBackoff(), 0))
    return ResilientRedis(client)
