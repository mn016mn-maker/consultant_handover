import unittest
from unittest.mock import Mock

from app.observability import finish_langfuse_trace, sanitize_log_text


class LangfuseFullAnswerTests(unittest.TestCase):
    def test_long_final_answer_keeps_tail_and_masks_secrets(self):
        observation = Mock()
        answer = "긴 답변입니다. " * 300 + "Bearer test-secret-token 마지막 문장"
        finish_langfuse_trace(
            observation, status="PASS", duration_seconds=1,
            business_metadata={"finalAnswer": answer, "other": "x" * 1000},
        )
        metadata = observation.update.call_args.kwargs["metadata"]
        self.assertEqual(metadata["finalAnswer"], sanitize_log_text(answer, truncate=False))
        self.assertTrue(metadata["finalAnswer"].endswith("마지막 문장"))
        self.assertNotIn("<잘림", metadata["finalAnswer"])
        self.assertNotIn("test-secret-token", metadata["finalAnswer"])
        self.assertIn("<잘림", metadata["other"])


if __name__ == "__main__":
    unittest.main()
