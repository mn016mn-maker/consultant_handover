import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError, TimeoutError, ResponseError
from app.redis_connection import ResilientRedis, create_redis_client


class RedisConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_factory_settings_and_both_stores(self):
        from app.history import RedisChatHistoryStore
        from app.hitl_store import RedisHitlStateStore
        with patch("app.redis_connection.from_url", return_value=AsyncMock()) as factory:
            history = RedisChatHistoryStore("redis://localhost", "history", 3600)
            hitl = RedisHitlStateStore("redis://localhost", "hitl", 3600)
        self.assertIsInstance(history._client, ResilientRedis)
        self.assertIsInstance(hitl._client, ResilientRedis)
        self.assertEqual(factory.call_count, 2)
        for call in factory.call_args_list:
            self.assertEqual(call.kwargs["health_check_interval"], 30)
            self.assertEqual(call.kwargs["socket_timeout"], 5)
            self.assertEqual(call.kwargs["retry"].get_retries(), 0)

    async def test_read_retry_and_exhaustion(self):
        wire = AsyncMock()
        wire.lrange.side_effect = [TimeoutError("slow"), ["entry"]]
        client = ResilientRedis(wire)
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock):
            self.assertEqual(await client.lrange("key", 0, -1), ["entry"])
            wire.get.side_effect = ConnectionError("closed")
            with self.assertRaises(ConnectionError):
                await client.get("key")
        self.assertEqual(wire.get.await_count, 3)

    async def test_scan_retries_current_cursor_without_restarting(self):
        wire = AsyncMock()
        wire.scan.side_effect = [(7, ["a"]), ConnectionError("closed"), (0, ["b"])]
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock):
            values = [x async for x in ResilientRedis(wire).scan_iter(match="scope:*")]
        self.assertEqual(values, ["a", "b"])
        self.assertEqual([c.kwargs["cursor"] for c in wire.scan.await_args_list], [0, 7, 7])

    async def test_writes_retry_same_operation_marker(self):
        for command in ("set", "delete"):
            with self.subTest(command=command):
                wire = AsyncMock()
                wire.eval.side_effect = [ConnectionError("reply lost"), 1, 1]
                client = ResilientRedis(wire)
                async def write():
                    if command == "set":
                        return await client.set("key", "value", ex=3600)
                    return await client.delete("key")
                with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock):
                    await write()
                    await write()
                calls = wire.eval.await_args_list
                self.assertEqual(calls[0], calls[1])
                self.assertNotEqual(calls[1].args[3], calls[2].args[3])
                self.assertIn("if done then return", calls[0].args[0])
                wire.aclose.assert_not_awaited()

    async def test_history_eval_reuses_dedupe_arguments(self):
        wire = AsyncMock()
        wire.eval.side_effect = [ConnectionError("reply lost"), 0]
        with patch("app.redis_connection.asyncio.sleep", new_callable=AsyncMock):
            result = await ResilientRedis(wire).eval("dedupe-script", 2, "history", "message-id", "body")
        self.assertEqual(result, 0)
        self.assertEqual(wire.eval.await_args_list[0], wire.eval.await_args_list[1])

    async def test_wrongtype_not_retried(self):
        wire = AsyncMock()
        wire.get.side_effect = ResponseError("WRONGTYPE")
        with self.assertRaises(ResponseError):
            await ResilientRedis(wire).get("key")
        self.assertEqual(wire.get.await_count, 1)

    async def test_actual_socket_close_reconnects(self):
        connections = 0
        gets = 0
        writers = []
        async def serve(reader, writer):
            nonlocal connections, gets
            connections += 1
            writers.append(writer)
            try:
                while line := await reader.readline():
                    count = int(line[1:])
                    parts = []
                    for _ in range(count):
                        size = int((await reader.readline())[1:])
                        parts.append(await reader.readexactly(size))
                        await reader.readexactly(2)
                    if parts[0].upper() == b"GET":
                        gets += 1
                        if gets == 1:
                            writer.close()
                            break
                        writer.write(b"$2\r\nok\r\n")
                    else:
                        writer.write(b"+OK\r\n")
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        wire = Redis(host="127.0.0.1", port=port, protocol=2, decode_responses=True,
                     retry=Retry(NoBackoff(), 0), socket_timeout=1)
        try:
            self.assertEqual(await ResilientRedis(wire).get("key"), "ok")
            self.assertGreaterEqual(connections, 2)
            self.assertEqual(gets, 2)
        finally:
            await wire.aclose()
            server.close()
            await server.wait_closed()
            for writer in writers:
                writer.close()
