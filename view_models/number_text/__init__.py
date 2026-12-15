"""
view_models.number_text -- how a number a user typed is read.

Architecture:
- View-model floor (Floor 3): What number does a typed text stand for? One rule
  for every editor that takes a free number as text -- the ribbon's NumberEdit
  fields and a Workflow block's Properties (#1077) -- so the same text never
  reads as a number in one place and as a refusal in another.
- parse_number_text: a decimal comma is taken as a point; an empty text, or
  one that is not a finite number, is None.
- parse_orders_text: a list of orders separated by commas or semicolons (a
  decimal point only) -- Target Orders of the ribbon and the Compute Result Set
  dialog, the Evaluation card's orders, a Workflow block's orders.

What does NOT belong here: Qt widgets and validators (`gui/number_edit.py`
draws the field).
"""

from ._number_text import parse_number_text
from ._orders_text import parse_orders_text

__all__ = ["parse_number_text", "parse_orders_text"]
