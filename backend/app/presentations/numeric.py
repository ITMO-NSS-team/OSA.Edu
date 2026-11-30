"""Descriptive arithmetic on source-linked transcriptions, never final verdicts.

VLM transcription remains fallible. Preserve every value and source alongside
computed means/win counts so the semantic reviewer can inspect assumptions.
"""
from __future__ import annotations

import math
from statistics import mean

from .models import NumericTable


def audit_numeric_table(table: NumericTable):
    columns = table.columns
    if len(set(columns)) != len(columns) or len({row.label for row in table.rows}) != len(table.rows):
        return None
    if any(len(row.values) != len(columns) for row in table.rows):
        return None
    complete = [row for row in table.rows if all(value is not None for value in row.values)]
    if not complete:
        return None
    means = {column: mean(row.values[index] for row in complete) for index, column in enumerate(columns)}
    wins = dict.fromkeys(columns, 0)
    for row in complete:
        best = (max if table.higherIsBetter else min)(row.values)
        for column, value in zip(columns, row.values):
            if math.isclose(value, best, rel_tol=1e-12, abs_tol=1e-12):
                wins[column] += 1
    return {**table.model_dump(), 'completeRows': [row.label for row in complete],
            'excludedRows': [row.label for row in table.rows if row not in complete],
            'means': means, 'wins': wins}
