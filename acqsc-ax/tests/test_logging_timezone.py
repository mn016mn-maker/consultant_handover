"""공통 로그 시각이 서버 시간대와 무관하게 KST인지 검증한다."""

import logging
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from app.observability import _ReadableMultilineFormatter


class LoggingTimezoneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record = logging.LogRecord("test", logging.INFO, "", 0, "test", (), None)
        self.record.created = datetime(2026, 11, 6, 18, 30, tzinfo=timezone.utc).timestamp()
        self.record.msecs = 123
        self.formatter = _ReadableMultilineFormatter()

    def test_default_format_uses_kst_and_preserves_milliseconds(self) -> None:
        # UTC 서버에서도 기본 localtime 변환을 사용하지 않아야 한다.
        with patch("time.localtime", side_effect=AssertionError("server local time")):
            self.assertEqual(
                self.formatter.formatTime(self.record), "2026-11-07 03:30:00,123"
            )

    def test_custom_format_includes_kst_offset(self) -> None:
        self.assertEqual(
            self.formatter.formatTime(self.record, "%Y-%m-%d %H:%M:%S %z %Z"),
            "2026-11-07 03:30:00 +0900 KST",
        )
