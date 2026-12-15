"""The Report graph look: how a graph is drawn for a slide rather than for the window."""

from dataclasses import dataclass

from core.theme import GraphLook


@dataclass(frozen=True)
class ReportGraphLook:
    """
    A graph drawn to be read on a white slide scaled to half its width (spec
    #1206): in `graph_look`'s Graph theme whatever the user chose, its title,
    axis labels and tick values `font_scale` times the app font, its title
    centred and in `text_colour`. Its curves `curve_width` px wide. Its legend
    beside the plot rather than over the curves (#1239): `legend_font_scale`
    times the app font in `text_colour`, each sample a `legend_sample_length`
    px line in its curve's pen so a dashed curve reads dashed. An input of the
    one renderer, never a second drawing path; the window and a plain export
    draw without one. Drawn `width` x `height` px: a slide's picture takes
    their proportions, and its text is the larger the fewer px it is drawn in.
    """

    graph_look: GraphLook = GraphLook.LIGHT
    font_scale: float = 2.5
    legend_font_scale: float = 1.5
    curve_width: float = 2.5
    legend_sample_length: int = 40
    text_colour: str = "#000000"
    width: int = 1200
    height: int = 800
