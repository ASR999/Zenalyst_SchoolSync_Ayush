"""How raw text values are read: what counts as empty, and what converts to each type.

These definitions are the single source for both checks and builds. The database layer
compiles them into SQL; the patterns are POSIX-compatible so PostgreSQL and Python read them
the same way.
"""
from __future__ import annotations

from dataclasses import dataclass

# Characters trimmed from both ends of every value: exactly the characters Python's
# str.strip() removes, so "surrounding whitespace" means the same thing everywhere.
WHITESPACE = (
    "\x09\x0a\x0b\x0c\x0d\x1c\x1d\x1e\x1f \x85\xa0"
    "\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)

# integer: optional sign then digits, e.g. -12, 0078. No commas, no decimal point.
INTEGER_PATTERN = r"^[+-]?[0-9]+$"
# decimal: optional sign then digits with an optional fractional part, e.g. 78.5, .5, 100.
DECIMAL_PATTERN = r"^[+-]?([0-9]+(\.[0-9]+)?|\.[0-9]+)$"
# A leading zero followed by a digit: 000123 and 07.5 have one; 0 and 0.5 do not.
LEADING_ZERO_PATTERN = r"^[+-]?0[0-9]"

# boolean, compared case-insensitively.
BOOLEAN_TRUE = ("y", "yes", "true", "t", "1")
BOOLEAN_FALSE = ("n", "no", "false", "f", "0")

MONTH_ABBREVIATIONS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True)
class DateFormat:
    """A date format. Every format has a fixed width, so each part sits at a fixed position."""

    layout: str   # e.g. "DD/MM/YYYY": DD is the day, MM or Mon the month, YYYY the year
    pattern: str  # the exact shape a value must have
    # Day and month are both two-digit numbers, so a value may also be a date read the other way.
    may_be_ambiguous: bool = False

    @property
    def month_by_name(self) -> bool:
        return "Mon" in self.layout

    def position(self, part: str) -> tuple[int, int]:
        """1-based start and length of "day", "month" or "year" in a value of this format."""
        token = {"day": "DD", "year": "YYYY", "month": "Mon" if self.month_by_name else "MM"}[part]
        return self.layout.index(token) + 1, len(token)


_MONTH_NAMES = "|".join(MONTH_ABBREVIATIONS)

# A value must match its format exactly (two-digit day and month, four-digit year) and be a
# real calendar date.
DATE_FORMATS: dict[str, DateFormat] = {f.layout: f for f in (
    DateFormat("DD/MM/YYYY", r"^[0-9]{2}/[0-9]{2}/[0-9]{4}$", may_be_ambiguous=True),
    DateFormat("MM/DD/YYYY", r"^[0-9]{2}/[0-9]{2}/[0-9]{4}$", may_be_ambiguous=True),
    DateFormat("DD-MM-YYYY", r"^[0-9]{2}-[0-9]{2}-[0-9]{4}$", may_be_ambiguous=True),
    DateFormat("MM-DD-YYYY", r"^[0-9]{2}-[0-9]{2}-[0-9]{4}$", may_be_ambiguous=True),
    DateFormat("YYYY-MM-DD", r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    DateFormat("DD-Mon-YYYY", rf"^[0-9]{{2}}-({_MONTH_NAMES})-[0-9]{{4}}$"),
)}
