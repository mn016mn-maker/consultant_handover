import asyncio
from contextlib import aclosing
import unittest
from unittest.mock import AsyncMock

from app.api import _guard_output_text
from app.guardrail import GuardrailContext, GuardrailDecision
from app.streaming import buffer_guardrail_segments


async def chunks(values):
    for value in values:
        yield value


class SentenceGuardrailStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, values, **kwargs):
        return [part async for part in buffer_guardrail_segments(chunks(values), **kwargs)]

    async def test_single_character_chunks_are_accumulated(self):
        text = "안녕하세요. 다음 안내입니다."
        parts = await self.collect(list(text))
        self.assertEqual("".join(parts), text)
        self.assertEqual([p.strip() for p in parts], ["안녕하세요.", "다음 안내입니다."])

    async def test_multiple_sentences_in_one_chunk_and_final_remainder(self):
        text = "가능해요? 가능합니다! 남은 안내"
        parts = await self.collect([text])
        self.assertEqual("".join(parts), text)
        self.assertEqual([p.strip() for p in parts], ["가능해요?", "가능합니다!", "남은 안내"])

    async def test_decimal_and_url_across_chunks_remain_intact(self):
        text = "비율은 3.5입니다. https://example.com/a?q=1.5 확인하세요."
        parts = await self.collect(list(text))
        self.assertEqual("".join(parts), text)
        self.assertTrue(any("3.5입니다." in p for p in parts))
        self.assertTrue(any("https://example.com/a?q=1.5" in p for p in parts))

    async def test_table_and_list_flush_at_newlines(self):
        text = "제목\n- 항목\n| 이름 | 값 |\n| 항목 | 3.5 |\n"
        self.assertEqual(await self.collect(list(text)), text.splitlines(keepends=True))

    async def test_long_unpunctuated_text_is_bounded(self):
        text = "가" * 1201
        parts = await self.collect([text])
        self.assertEqual([len(p) for p in parts], [500, 500, 201])
        self.assertEqual("".join(parts), text)

    async def test_no_output_before_boundary(self):
        release = asyncio.Event()
        async def source():
            yield "안"
            await release.wait()
            yield "녕하세요."
        stream = buffer_guardrail_segments(source())
        task = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        release.set()
        self.assertEqual(await task, "안녕하세요.")
        await stream.aclose()

    async def test_block_discards_blocked_sentence_and_remaining_buffer(self):
        client = AsyncMock()
        client.enabled = True
        client.process_text.side_effect = [GuardrailDecision("PASS", "첫 문장. ", True),
                                           GuardrailDecision("BLOCK", None, True)]
        sent = []
        async with aclosing(buffer_guardrail_segments(chunks(["첫 문장. 차단 문장. 나머지"]))) as stream:
            async for part in stream:
                allowed = await _guard_output_text(part, guardrail_client=client,
                    context=GuardrailContext(trace_id="t", session_id="s", user_id="u"))
                if allowed is None:
                    break
                sent.append(part)
        self.assertEqual(sent, ["첫 문장. "])
        self.assertEqual(client.process_text.await_count, 2)
        self.assertEqual(client.process_text.await_args_list[1].args[0], "차단 문장. ")

    async def test_empty_and_none_chunks(self):
        self.assertEqual(await self.collect([None, "", "남은 값"]), ["남은 값"])

    async def test_failure_does_not_release_unchecked_partial_text(self):
        async def source():
            yield "미완성"
            raise RuntimeError("generation failed")
        stream = buffer_guardrail_segments(source())
        with self.assertRaises(RuntimeError):
            await anext(stream)


if __name__ == "__main__":
    unittest.main()
