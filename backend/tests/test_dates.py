"""Egyptian date parsing used by every form."""
from datetime import date

from django.test import SimpleTestCase

from apps.core.dates import format_eg_date, parse_eg_date


class EgyptianDateTests(SimpleTestCase):
    def test_accepts_egyptian_and_iso_forms(self):
        self.assertEqual(parse_eg_date("28/12/2026"), date(2026, 12, 28))
        self.assertEqual(parse_eg_date("2026-12-28"), date(2026, 12, 28))
        self.assertEqual(parse_eg_date("28-12-2026"), date(2026, 12, 28))
        self.assertEqual(parse_eg_date("28.12.2026"), date(2026, 12, 28))
        self.assertEqual(parse_eg_date("٢٨/١٢/٢٠٢٦"), date(2026, 12, 28))

    def test_rejects_impossible_dates(self):
        self.assertIsNone(parse_eg_date("31/02/2026"))
        self.assertIsNone(parse_eg_date("2026-13-01"))
        self.assertIsNone(parse_eg_date("غدًا"))
        self.assertIsNone(parse_eg_date(""))

    def test_formats_for_display(self):
        self.assertEqual(format_eg_date(date(2026, 1, 5)), "05/01/2026")
        self.assertEqual(format_eg_date("2026-12-28"), "28/12/2026")
        self.assertEqual(format_eg_date(None), "")
