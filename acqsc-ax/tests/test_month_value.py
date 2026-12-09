"""MCP 기준년월 추출값 검증과 기존 월 기본값을 검증한다."""

import unittest
from datetime import date

from app.mcp.scenarios.helpers import month_and_reference_date, month_value


class MonthValueTests(unittest.TestCase):
    def test_invalid_values_use_each_existing_default(self) -> None:
        invalid_values = (
            None, "", "   ", "null", "None", "NULL", "undefined",
            "202600", "202613", "000001", "20261", "2026011",
            "2026-01", "2026년 1월", "２０２６０１", True, [], {},
        )
        for value in invalid_values:
            for default, expected in (("CURRENT", "202601"), ("PREVIOUS", "202512")):
                with self.subTest(value=value, default=default):
                    self.assertEqual(
                        month_value(
                            {"closing_year_month": value},
                            today=date(2026, 1, 9),
                            default_month=default,
                        ),
                        expected,
                    )

    def test_missing_value_uses_default(self) -> None:
        self.assertEqual(
            month_value({}, today=date(2026, 11, 9), default_month="CURRENT"),
            "202611",
        )

    def test_valid_values_are_preserved(self) -> None:
        for value in ("202601", " 202601 ", 202601):
            with self.subTest(value=value):
                self.assertEqual(
                    month_value(
                        {"closing_year_month": value},
                        today=date(2026, 11, 9),
                        default_month="PREVIOUS",
                    ),
                    "202601",
                )

    def test_reference_date_path_is_unchanged(self) -> None:
        self.assertEqual(
            month_and_reference_date(
                {"reference_date": "20261101"},
                today=date(2026, 11, 9),
                default_month="CURRENT",
            ),
            ("", "20261101"),
        )

    def test_invalid_default_still_raises(self) -> None:
        with self.assertRaises(ValueError):
            month_value({}, today=date(2026, 11, 9), default_month="UNKNOWN")
