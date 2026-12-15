"""
The curve pick: which curves of a Result set's channels to take -- per
channel, which order cuts and whether its Overall Level (spec #1206). One
rule for every tool that narrows its sources by it, so a graph and the table
under it hold the same curves.
"""

from ._curve_pick import (
    OVERALL_LEVEL_PICK,
    CurvePick,
    CurvePickRequest,
    PickableCurve,
    PickEntry,
    resolve_curve_pick,
)

__all__ = ["OVERALL_LEVEL_PICK", "CurvePick", "CurvePickRequest", "PickEntry", "PickableCurve",
           "resolve_curve_pick"]
