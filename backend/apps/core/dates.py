"""Egyptian date handling for the UI: dd/mm/yyyy in, ISO out.

Browsers format a native <input type="date"> by their own locale, which shows
12/28/2026 to an Arabic user. The screens therefore take dd/mm/yyyy as text and
keep an ISO hidden field, with the server accepting either form.
"""
import re
from datetime import date, datetime

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_SEPARATORS = re.compile(r"[/\-.]")


def parse_eg_date(value):
    """Parse '28/12/2026', '2026-12-28' or Arabic-Indic digits. Returns None if invalid."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip().translate(ARABIC_DIGITS)
    if not text:
        return None
    for candidate in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text, candidate).date()
        except ValueError:
            continue
    parts = _SEPARATORS.split(text)
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        day, month, year = (int(part) for part in parts)
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def format_eg_date(value, default=""):
    if not value:
        return default
    if isinstance(value, str):
        parsed = parse_eg_date(value)
        if parsed is None:
            return default
        value = parsed
    return value.strftime("%d/%m/%Y")
