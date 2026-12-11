"""Commercial AS telephone split into STD code and number(s) (owner 2026-12-10)."""

import pytest

from bureau_core.formats.delimited.formatters import VALUE_FORMATTERS

split = VALUE_FORMATTERS["phone_part"]


@pytest.mark.parametrize(
    "value, area, number",
    [
        ("0674-3137080", "0674", "3137080"),
        ("0161-5122356,5122359", "0161", "5122356,5122359"),
        ("0674-3137080,0674-2303999", "0674", "3137080,2303999"),
        ("0674-42303999,43137080,0674-2303999", "0674", "42303999,43137080,2303999"),
        ("044-40774077,0422-2221551", "044", "40774077,0422-2221551"),
        ("9876543210", None, "9876543210"),
        (" ", None, None),
    ],
)
def test_phone_part(value, area, number):
    assert split(value, {}, {"part": "area"}) == area
    assert split(value, {}, {"part": "number"}) == number
