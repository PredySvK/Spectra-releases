"""
Report -- a Report's slides into a `.pptx` dressed in the Slide master (spec #1206).

- `write_report_pptx(report, slide_master)`: `ReportPptx`, the bytes of the
  presentation file holding `report`'s slides, on the Title Slide and Title
  Only layouts of the user's Slide master (a `.potx` or `.pptx`; the first of
  any of its masters by PowerPoint's type, else by PowerPoint's name) and in
  its slide size, or of the built-in neutral one, and how many slides it
  holds. The master's own slides are dropped. A table slide whose tables do
  not fit the master's body goes on over further slides, each continued
  table under its header again, their titles numbered ("(2/3)"). A user's
  master that is missing, unreadable, lacks those layouts or fails while
  filled gives the built-in one and `ReportPptx.unused_master`
  says why -- never an error. The look -- title style, footer band,
  slide number, logo -- lives on the master and its layouts; the Report only
  fills their placeholders.
- `BUILT_IN_SLIDE_MASTER`: where the built-in Slide master lies.

What does NOT belong here: which slides a Report has and what is on them
(`view_models.report`; their shape is `core.report`), where the file goes (the caller's atomic write).
"""

from ._pptx import BUILT_IN_SLIDE_MASTER, ReportPptx, write_report_pptx

__all__ = ["BUILT_IN_SLIDE_MASTER", "ReportPptx", "write_report_pptx"]
