"""CSV exports that are safe to open in a spreadsheet."""

import csv
from typing import Any, Iterable, TextIO

# A cell starting with one of these can run as a formula in Excel, Sheets or LibreOffice (CSV injection).
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(value: Any) -> Any:
    """Text that starts like a formula gets a leading apostrophe, so a spreadsheet shows it instead of running it.
    Numbers and empty cells are left alone."""
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return f"'{value}"
    return value


class SafeWriter:
    """csv.writer, with every cell passed through `cell`."""

    def __init__(self, out: TextIO, **options: Any) -> None:
        self.writer = csv.writer(out, **options)

    def writerow(self, row: Iterable[Any]) -> None:
        self.writer.writerow([cell(value) for value in row])


def writer(out: TextIO, **options: Any) -> SafeWriter:
    return SafeWriter(out, **options)
