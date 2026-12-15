"""
Report -- the slides of a Report as data, before any file (spec #1206).

What a Report shows, slide by slide, Qt-free and without python-pptx: the
Report template builds a `Report` (`core.report`) of slides,
`io_modules.report` writes it into the Slide master.

- `build_order_analysis_report`: the Order analysis Report template's slides
  (`ORDER_ANALYSIS_TITLE`) of one measurement on one date: the title slide,
  then from its `EvaluatedMaxima` the Overall Level summary and the Dominant
  orders table -- every number a Max of the Overall Level or of an order cut,
  in the user's units, one table per unit, rows in the measurement file's order.
  Then a slide per channel: its spectrogram and graph (`ChannelPictures`)
  and under the graph the maxima of the curves the graph holds
  (`build_channel_graph_pick`: its Dominant orders' order cuts and its
  Overall Level); pictures and picks are keyed by Channel name.
- `ORDER_ANALYSIS_LOOK` and `ORDER_ANALYSIS_LEGEND`: the Report graph look its
  graphs are drawn in and the legend that names their curves.
- `resolve_dominant_orders`: each channel's Dominant orders (at most
  `DOMINANT_ORDER_COUNT` are asked for), keyed by Channel name;
  `resolve_order_union`: every channel's orders once, the orders one
  order-cut Result set computes (both Report templates).

- `build_measurement_comparison_report`: the Measurement comparison Report
  template's slides (`MEASUREMENT_COMPARISON_TITLE`, spec #1228): the title
  slide with the orders (`ComparedOrders`: named, or each channel's own
  Dominant orders), the Overview -- tables of each channel's Dominant
  orders and of the fields every measurement shares -- a slide per
  channel comparing every measurement's Overall Level, a slide per channel
  and order whose graph (`ComparedGraph`) holds one curve per measurement,
  then a Max table per channel: a row per measurement led and sorted by the
  fields naming the curves, the Max and its X of each order and the Overall
  Level (`ComparedMax`, read off a Max Evaluation by
  `resolve_compared_maxima`). `resolve_compared_fields` splits a selection's
  metadata fields (`ComparedField`) into the shared ones and those naming
  the curves (`ComparedFields.naming_columns`, `ComparedFields.legend`); `resolve_field_to_fix` says which one to fix
  when a graph holds more than `MAX_COMPARED_CURVES` curves (`FieldToFix`);
  its graphs are drawn in `MEASUREMENT_COMPARISON_LOOK`, as wide as a slide. With an appendix
  (`per_measurement`, #1235) each measurement's channel slides follow, built
  by Order analysis's `build_channel_slide` from its `ChannelPictures` in `ORDER_ANALYSIS_LOOK`,
  keyed by `MeasurementChannel`.

What does NOT belong here: computing the analyses or running the Report
template's steps (`orchestration.agent_tools`), the Slide master and the
`.pptx` format (`io_modules.report`).
"""

from ._measurement_comparison import (
    MAX_COMPARED_CURVES,
    MEASUREMENT_COMPARISON_LOOK,
    MEASUREMENT_COMPARISON_TITLE,
    ComparedField,
    ComparedFields,
    ComparedGraph,
    ComparedMax,
    ComparedOrders,
    FieldToFix,
    MeasurementChannel,
    build_measurement_comparison_report,
    resolve_compared_fields,
    resolve_compared_maxima,
    resolve_field_to_fix,
)
from ._order_analysis import (
    DOMINANT_ORDER_COUNT,
    ORDER_ANALYSIS_LEGEND,
    ORDER_ANALYSIS_LOOK,
    ORDER_ANALYSIS_TITLE,
    ChannelPictures,
    EvaluatedMaxima,
    build_channel_graph_pick,
    build_order_analysis_report,
    resolve_dominant_orders,
    resolve_order_union,
)

__all__ = ["MAX_COMPARED_CURVES", "MEASUREMENT_COMPARISON_LOOK", "MEASUREMENT_COMPARISON_TITLE", "ComparedField", "ComparedFields",
           "ComparedGraph", "ComparedMax", "ComparedOrders", "FieldToFix", "MeasurementChannel", "build_measurement_comparison_report",
           "resolve_compared_fields", "resolve_compared_maxima", "resolve_field_to_fix",
           "DOMINANT_ORDER_COUNT", "ORDER_ANALYSIS_LEGEND", "ORDER_ANALYSIS_LOOK",
           "ORDER_ANALYSIS_TITLE", "ChannelPictures", "EvaluatedMaxima", "build_channel_graph_pick", "build_order_analysis_report",
           "resolve_dominant_orders", "resolve_order_union"]
