import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from redis.exceptions import AuthenticationError, AuthorizationError, ConnectionError, ResponseError
from app.redis_connection import ResilientRedis
from app.hitl_store import RedisHitlStateStore, HitlStateStoreUnavailableError


class HitlConnectionRetryTests(unittest.IsolatedAsyncioTestCase):
    def store(self, effects):
        store = object.__new__(RedisHitlStateStore)
        store._wire = AsyncMock()
        store._wire.get.side_effect = effects
        store._client = ResilientRedis(store._wire)
        store._key_prefix = "hitl:state"
        store._project_code = "test"
        return store

    async def test_closed_connection_retries_same_key_and_returns_missing(self):
        store = self.store([ConnectionError("Connection closed by server"), None])
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertIsNone(await store.get("new-thread"))
        self.assertEqual(store._wire.get.await_count, 2)
        self.assertEqual(store._wire.get.await_args_list[0], store._wire.get.await_args_list[1])
        sleep.assert_awaited_once_with(0.2)
        store._wire.aclose.assert_not_awaited()

    async def test_pointer_recovers_after_two_errors(self):
        store = self.store([ConnectionError("closed"), ConnectionError("closed"), "saved-thread"])
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock) as sleep:
            value = await store.get_rp_apartment_pending(employee_id="user", session_id="session")
        self.assertEqual(value, "saved-thread")
        self.assertEqual([c.args[0] for c in sleep.await_args_list], [0.2, 0.5])

    async def test_exhaustion_preserves_unavailable_and_cause(self):
        original = ConnectionError("closed")
        store = self.store([original, original, original])
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock):
            with self.assertRaises(HitlStateStoreUnavailableError) as raised:
                await store.get("thread")
        self.assertIs(raised.exception.__cause__, original)
        self.assertEqual(store._wire.get.await_count, 3)

    async def test_auth_permission_and_wrong_type_not_retried(self):
        for error in [AuthenticationError("auth"), AuthorizationError("permission"), ResponseError("WRONGTYPE")]:
            with self.subTest(error=type(error).__name__):
                store = self.store([error])
                with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock) as sleep:
                    with self.assertRaises(HitlStateStoreUnavailableError):
                        await store.get("thread")
                self.assertEqual(store._wire.get.await_count, 1)
                sleep.assert_not_awaited()

    async def test_cancel_is_not_retried(self):
        store = self.store([asyncio.CancelledError()])
        with self.assertRaises(asyncio.CancelledError):
            await store.get("thread")
        self.assertEqual(store._wire.get.await_count, 1)
