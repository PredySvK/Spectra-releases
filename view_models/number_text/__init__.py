"""
view_models.number_text -- how a number a user typed is read.

Architecture:
- View-model floor (Floor 3): What number does a typed text stand for? One rule
  for every editor that takes a free number as text -- the ribbon's NumberEdit
  fields and a Workflow block's Properties (#1077) -- so the same text never
  reads as a number in one place and as a refusal in another.
- parse_number_text: a decimal comma is taken as a point; an empty text, or
  one that is not a finite number, is None.

What does NOT belong here: Qt widgets and validators (`gui/number_edit.py`
draws the field), or a list of numbers (`view_models.evaluation.parse_orders_text`).
"""

from ._number_text import parse_number_text

__all__ = ["parse_number_text"]
