"""Spreadsheet exports (CSV, XLSX) that ExCon opens in Excel: a cell a participant wrote (an
event's title, a file's name, a subject) that starts like a formula is written as text, so
opening the export never runs it."""

import csv

FORMULA = ("=", "+", "-", "@", "\t", "\r")


def cell(v):
    return "'" + v if isinstance(v, str) and v.startswith(FORMULA) else v


def safe(row):
    return [cell(v) for v in row]


class _Writer:
    def __init__(self, f, **kw):
        self._w = csv.writer(f, **kw)

    def writerow(self, row):
        return self._w.writerow(safe(row))

    def writerows(self, rows):
        for r in rows:
            self.writerow(r)


def writer(f, **kw):
    """csv.writer, with every cell made safe."""
    return _Writer(f, **kw)
