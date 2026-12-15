"""A Report into a `.pptx` -- see the component facade."""

import io
import math
import os
import zipfile
from typing import List, NamedTuple, Optional, Tuple, cast

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.exc import PythonPptxError
from pptx.opc.constants import CONTENT_TYPE
from pptx.presentation import Presentation as PptxPresentation
from pptx.slide import SlideLayout
from pptx.shapes.placeholder import SlidePlaceholder
from pptx.util import Emu, Inches, Length, Pt

from core.asset_paths import resource_path
from core.report import PicturesSlide, Report, SlideTable, TableSlide, TitleSlide

# The neutral built-in Slide master: no slides, its layouts carry the look.
BUILT_IN_SLIDE_MASTER = resource_path("resources", "report", "slide_master.pptx")
# The layouts a Report fills: by the type PowerPoint gives them whatever their name or place,
# else -- a layout added in PowerPoint is typed "cust" -- by PowerPoint's own name for it.
_TITLE_LAYOUT = ("title", "Title Slide")
_TITLE_ONLY_LAYOUT = ("titleOnly", "Title Only")
_TITLES = (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE)
# Where the title slide's lines go: its subtitle, or a body placeholder many company masters use.
_SUBTITLES = (PP_PLACEHOLDER.SUBTITLE, PP_PLACEHOLDER.BODY)
# What a user's file that is no Slide master a Report can use raises, opened or filled.
_UNUSABLE = (OSError, zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError, IndexError,
             PythonPptxError, SyntaxError)  # lxml's XMLSyntaxError is a SyntaxError
# A template (.potx) is a presentation under another content type; python-pptx opens only the latter.
_CONTENT_TYPES = "[Content_Types].xml"
# How a slide's text and tables are sized.
_LINE_HEIGHT = Inches(0.4)
_GAP = Inches(0.2)
_LINE_FONT = Pt(16)
_CELL_FONT = Pt(12)
# A table of more rows than this takes the smaller cell font to stay on the slide.
_SMALL_FONT_ROWS = 12
_SMALL_CELL_FONT = Pt(10)
_HEADER_LINES = 2
# A row is drawn as tall as its lines and its cell's top and bottom margins (PowerPoint's 0.05"
# each): PowerPoint grows a row set shorter, and a full slide's table would run past the body.
# A cell's text wraps at its column's width less the left and right margins (0.1" each); an
# average glyph of the cell font is about this wide, in ems.
_LINE_SPACING = 1.2
_CELL_MARGINS = Inches(0.1)
_CELL_SIDE_MARGINS = Inches(0.2)
_CELL_EM = 0.5
# A table's note: smaller than its cells, wrapped at the table's width.
_NOTE_FONT = Pt(10)
# How often a shrunk picture's tables are measured again at its narrower width: each pass
# only adds the lines the narrower width wraps to, so a few settle it.
_PICTURE_FIT_ATTEMPTS = 4
# The built-in Slide master's title size, the smallest a long title is set in, and the width of
# an average glyph of its bold Arial, in ems: a title wider than its placeholder is set smaller.
_TITLE_FONT = Pt(28)
_MIN_TITLE_FONT = Pt(16)
_TITLE_EM = 0.6


class SlideMasterUnreadable(Exception):
    """The user's Slide master cannot dress a Report; the message says why. Never leaves the module."""


class _Area(NamedTuple):
    left: Length
    top: Length
    width: Length
    height: Length


class _Master(NamedTuple):
    """An opened Slide master without slides: its two layouts, the title slide's subtitle
    placeholder and where content goes under a slide's title (its body placeholder)."""

    presentation: PptxPresentation
    title_layout: SlideLayout
    title_only_layout: SlideLayout
    subtitle: int
    area: _Area


class ReportPptx(NamedTuple):
    """The written presentation and how many `slides` it holds; `unused_master` is why the Slide
    master asked for could not dress it and the built-in one did instead, "" when it did (or none
    was asked for)."""

    data: bytes
    slides: int
    unused_master: str = ""


class _TablePage(NamedTuple):
    """What one slide of a table slide holds: its lines (the first slide's only) and its tables."""

    lines: Tuple[str, ...]
    tables: Tuple[SlideTable, ...]


def write_report_pptx(report: Report, slide_master: str = "") -> ReportPptx:
    """
    `report`'s slides as `.pptx` bytes on `slide_master` (a `.potx` or
    `.pptx`); on the built-in one when it is "", or when it is missing,
    unreadable, has no Title Slide or Title Only layout or fails while its
    slides are filled -- never an error for the user's file.
    """
    if slide_master:
        try:
            return _write(report, _open_master(slide_master))
        except SlideMasterUnreadable as error:
            return _write(report, _open_master(BUILT_IN_SLIDE_MASTER))._replace(unused_master=str(error))
        except _UNUSABLE as error:
            return _write(report, _open_master(BUILT_IN_SLIDE_MASTER))._replace(
                unused_master=f"its slides could not be filled ({type(error).__name__}: {error})")
    return _write(report, _open_master(BUILT_IN_SLIDE_MASTER))


def _write(report: Report, master: _Master) -> ReportPptx:
    for slide in report.slides:
        if isinstance(slide, TitleSlide):
            _add_title_slide(master, slide)
        elif isinstance(slide, PicturesSlide):
            _add_pictures_slide(master, slide)
        else:
            _add_table_slides(master, slide)
    buffer = io.BytesIO()
    master.presentation.save(buffer)
    return ReportPptx(buffer.getvalue(), len(master.presentation.slides))


def _open_master(path: str) -> _Master:
    """The Slide master at `path`, its own slides dropped, checked for what a Report fills."""
    if not os.path.isfile(path):
        raise SlideMasterUnreadable("the file does not exist")
    try:
        presentation = Presentation(_as_presentation(path))
    except _UNUSABLE as error:
        raise SlideMasterUnreadable(f"it is not a PowerPoint presentation or template ({error})") from error
    slides = presentation.slides._sldIdLst  # python-pptx has no public way to delete a slide
    for slide_id in list(slides):
        presentation.part.drop_rel(slide_id.rId)
        slides.remove(slide_id)
    title_layout = _layout(presentation, _TITLE_LAYOUT)
    title_only_layout = _layout(presentation, _TITLE_ONLY_LAYOUT)
    if title_layout is None or title_only_layout is None:
        raise SlideMasterUnreadable("it has no Title Slide or no Title Only layout (by PowerPoint's type "
                                    "or name)")
    subtitle = _placeholder(title_layout, _SUBTITLES)
    body = _placeholder(title_only_layout.slide_master, (PP_PLACEHOLDER.BODY,))
    if (_placeholder(title_layout, _TITLES) is None or _placeholder(title_only_layout, _TITLES) is None
            or subtitle is None or body is None):
        raise SlideMasterUnreadable("its Title Slide, Title Only layout or master lacks a title, "
                                    "subtitle or body placeholder")
    return _Master(presentation, title_layout, title_only_layout, subtitle.placeholder_format.idx,
                   _Area(body.left, body.top, body.width, body.height))


def _as_presentation(path: str) -> io.BytesIO:
    """The file at `path` as a presentation: a template's main part retyped, the rest as it is."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename == _CONTENT_TYPES:
                data = data.replace(CONTENT_TYPE.PML_TEMPLATE_MAIN.encode(),
                                    CONTENT_TYPE.PML_PRESENTATION_MAIN.encode())
            target.writestr(item, data)
    buffer.seek(0)
    return buffer


def _layout(presentation: PptxPresentation, kind) -> Optional[SlideLayout]:
    """The first layout of any of the presentation's masters of `kind`'s type, else of its name."""
    layouts = [layout for master in presentation.slide_masters for layout in master.slide_layouts]
    layout_type, name = kind
    return (next((layout for layout in layouts if layout.element.get("type") == layout_type), None)
            or next((layout for layout in layouts if layout.name == name), None))


def _placeholder(owner, types):
    """`owner`'s first placeholder of one of `types`, or None."""
    return next((shape for shape in owner.placeholders if shape.placeholder_format.type in types), None)


def _add_title_slide(master: _Master, slide: TitleSlide) -> None:
    added = master.presentation.slides.add_slide(master.title_layout)
    _title_of(added).text = slide.title
    cast(SlidePlaceholder, added.placeholders[master.subtitle]).text = "\n".join(slide.lines)


def _title_of(slide) -> SlidePlaceholder:
    """`slide`'s title placeholder; its layout was checked to have one."""
    title = slide.shapes.title
    if title is None:
        raise SlideMasterUnreadable("a slide on its layout has no title")
    return cast(SlidePlaceholder, title)


def _add_titled_slide(master: _Master, title: str):
    """A slide on the Title Only layout, `title` in its title placeholder, set smaller when it
    would not fit on one line at the Slide master's size."""
    added = master.presentation.slides.add_slide(master.title_only_layout)
    shape = _title_of(added)
    shape.text = title
    needed = len(title) * _TITLE_EM * _TITLE_FONT
    width = shape.width  # a placeholder takes its layout's width; None only when no layout gives one
    if width is not None and needed > width:
        size = Pt(max(_MIN_TITLE_FONT.pt, int(_TITLE_FONT.pt * width / needed)))
        for paragraph in shape.text_frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = size
    return added


def _add_table_slides(master: _Master, slide: TableSlide) -> None:
    """
    The title on the Title Only layout; the lines, then each table under the
    one before. Tables taller than the body leaves go on over further slides,
    each continued table under its header again, every slide's title
    numbered ("Max (2/3)").
    """
    pages = _table_pages(slide, master.area.height, master.area.width)
    for number, page in enumerate(pages, start=1):
        title = slide.title if len(pages) == 1 else f"{slide.title} ({number}/{len(pages)})"
        _add_table_page(master, title, page)


def _table_pages(slide: TableSlide, height: int, width: int) -> List[_TablePage]:
    """
    `slide`'s lines and tables over as many slides as a body `height` high
    and `width` wide takes: a table's rows fill what is left of a slide, the rest go on on
    the next one. A slide holds at least one row, however few fit.
    """
    pages: List[_TablePage] = []
    lines, tables = slide.lines, []
    room = height - (_lines_height(lines) + _GAP if lines else 0)
    for table in slide.tables:
        rows = table.rows
        while True:
            count = _fitting_rows(table, rows, room, width)
            if count == len(rows):
                tables.append(_table_part(table, rows, count))
                room -= _table_height(tables[-1], width) + _GAP
                break
            if count == 0 and not tables and not lines:
                count = 1
            if count:
                tables.append(_table_part(table, rows, count))
                rows = rows[count:]
                if not rows:  # a lone row taller than the body: the table ends on its slide
                    room -= _table_height(tables[-1], width) + _GAP
                    break
            pages.append(_TablePage(lines, tuple(tables)))
            lines, tables, room = (), [], height
    pages.append(_TablePage(lines, tuple(tables)))
    return pages


def _fitting_rows(table: SlideTable, rows: Tuple[Tuple[str, ...], ...], room: int, width: int) -> int:
    """How many of `rows` (the rest of `table`), from the first, fit `room` under its header in a table
    `width` wide (a longer table takes smaller rows); all of them only with the note under them."""
    return next((count for count in range(len(rows), 0, -1)
                 if _table_height(_table_part(table, rows, count), width) <= room), 0)


def _table_part(table: SlideTable, rows: Tuple[Tuple[str, ...], ...], count: int) -> SlideTable:
    """The first `count` of `rows` (the rest of `table`) under its header; the note goes with the last part."""
    return SlideTable(table.header, rows[:count], table.note if count == len(rows) else "")


def _lines_height(lines: Tuple[str, ...]) -> Length:
    return Emu(_LINE_HEIGHT * len(lines))


def _add_table_page(master: _Master, title: str, page: _TablePage) -> None:
    """One slide of a table slide: `title`, the page's lines, then each table under the one before."""
    added = _add_titled_slide(master, title)
    area = master.area
    top = area.top
    if page.lines:
        height = _lines_height(page.lines)
        frame = added.shapes.add_textbox(area.left, top, area.width, height).text_frame
        for index, line in enumerate(page.lines):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            run = paragraph.add_run()
            run.text = line
            run.font.size = _LINE_FONT
            run.font.bold = True
        top += height + _GAP
    for table in page.tables:
        top += _add_table(added, table, top, area.width, area.left) + _GAP


def _add_pictures_slide(master: _Master, slide: PicturesSlide) -> None:
    """
    The title on the Title Only layout; the pictures side by side in equal
    columns, top-aligned, each as large as fits its column and the height its
    tables leave; the tables under the last picture, as wide as it.
    """
    added = _add_titled_slide(master, slide.title)
    area = master.area
    columns = max(len(slide.pictures), 1)
    column = Emu((area.width - (columns - 1) * _GAP) // columns)
    lefts = [Emu(area.left + index * (column + _GAP)) for index in range(len(slide.pictures))]
    pictures = [added.shapes.add_picture(io.BytesIO(picture), left, area.top, width=column)
                for left, picture in zip(lefts, slide.pictures, strict=True)]
    room = _picture_room(slide.tables, area.height, column, pictures[-1].height if pictures else 0)
    for left, shape in zip(lefts, pictures, strict=True):
        if shape.height > room:
            shape.width = Emu(shape.width * room // shape.height)
            shape.height = room
        shape.left = Emu(left + (column - shape.width) // 2)
    last = pictures[-1] if pictures else None
    left, width, top = ((last.left, last.width, Emu(last.top + last.height + _GAP)) if last is not None
                        else (area.left, column, area.top))
    for table in slide.tables:
        top = Emu(top + _add_table(added, table, top, width, left) + _GAP)


def _picture_room(tables: Tuple[SlideTable, ...], height: int, column: int, picture_height: int) -> Emu:
    """
    The height the pictures may take over a body `height` high: what the
    `tables` leave under them at the width of the last picture -- `column`
    wide and `picture_height` high before it shrinks. A shrunk picture is
    narrower, so its tables wrap to more lines: the room is taken again at
    the narrower width until it holds.
    """
    width = column
    room = Emu(height)
    for _attempt in range(_PICTURE_FIT_ATTEMPTS):
        room = Emu(height - sum(_table_height(table, width) + _GAP for table in tables))
        fitted = column if picture_height <= room else int(column * room / picture_height)
        if fitted >= width:
            break
        width = fitted
    return room


def _row_heights(table: SlideTable, width: int) -> List[int]:
    """
    The heights of `table`'s rows over `width` in equal columns: each row
    as many lines as its longest cell wraps to, the header row at least two
    (a narrow column's header with its unit wraps), a long table in smaller rows.
    """
    font = _cell_font(table)
    column = width // max(len(table.header), 1)
    return [_row_height(font, max(_HEADER_LINES, _wrapped_lines(table.header, font, column))),
            *(_row_height(font, _wrapped_lines(row, font, column)) for row in table.rows)]


def _wrapped_lines(cells: Tuple[str, ...], font: Length, column: int) -> int:
    """How many lines the longest of `cells` wraps to in a `column` wide cell."""
    per_line = max(1, int((column - _CELL_SIDE_MARGINS) / (font * _CELL_EM)))
    return max((sum(max(1, math.ceil(len(part) / per_line)) for part in cell.split("\n")) for cell in cells),
               default=1)


def _cell_font(table: SlideTable) -> Length:
    return _SMALL_CELL_FONT if len(table.rows) + 1 > _SMALL_FONT_ROWS else _CELL_FONT


def _row_height(font: Length, lines: int) -> int:
    return Emu(int(font * _LINE_SPACING * lines) + _CELL_MARGINS)


def _table_height(table: SlideTable, width: int) -> int:
    """`table`'s rows over `width` and, with a note, the gap and the note under them."""
    return Emu(sum(_row_heights(table, width)) + (_GAP + _note_height(table.note, width) if table.note else 0))


def _note_height(note: str, width: int) -> int:
    """A note's height over `width`: the lines it wraps to, no margins (its text box has none)."""
    per_line = max(1, int(width / (_NOTE_FONT * _CELL_EM)))
    return Emu(int(_NOTE_FONT * _LINE_SPACING * max(1, math.ceil(len(note) / per_line))))


def _add_table(slide, table: SlideTable, top: int, width: int, left: int) -> int:
    """A native table of `table` at `left`, `top`, over `width`, its note under it; returns their height."""
    rows = [table.header, *table.rows]
    heights = _row_heights(table, width)
    font = _cell_font(table)
    height = Emu(sum(heights))
    note_height = 0
    if table.note:
        _add_note(slide, table.note, Emu(top + height + _GAP), width, left)
        note_height = _GAP + _note_height(table.note, width)
    shape = slide.shapes.add_table(len(rows), len(table.header), left, top, width, height)
    for row_index, row in enumerate(rows):
        shape.table.rows[row_index].height = Emu(heights[row_index])
        for column, text in enumerate(row):
            cell = shape.table.cell(row_index, column)
            cell.text = text
            for paragraph in cell.text_frame.paragraphs:
                for run in paragraph.runs:
                    run.font.size = font
    return Emu(height + note_height)


def _add_note(slide, note: str, top: int, width: int, left: int) -> None:
    """`note` in a text box at `left`, `top`, over `width`, wrapped, without margins."""
    frame = slide.shapes.add_textbox(left, top, width, _note_height(note, width)).text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    run = frame.paragraphs[0].add_run()
    run.text = note
    run.font.size = _NOTE_FONT
    run.font.italic = True
