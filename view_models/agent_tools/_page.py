"""
The one way a paged Agent tool pages its rows (mcp-tools §1.353 b.5): `page`
from 1, `page_size` (default 50, at most 200), and every paged result carries
`page`, `page_size`, `total` and a `next` naming the next page.

The server keeps no state between calls (mcp-project §1.356): the Agent sends
back the `total` the previous page returned, and a page whose total differs
says so, so the Agent starts again from page 1.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

# The schema properties every paged tool shares, under the same names.
PAGE_ARGUMENTS: Dict[str, Dict[str, Any]] = {
    "page": {"type": "integer", "minimum": 1, "description": "Page number (default 1)."},
    "page_size": {
        "type": "integer",
        "minimum": 1,
        "maximum": MAX_PAGE_SIZE,
        "description": f"Rows per page (default {DEFAULT_PAGE_SIZE}).",
    },
    "total": {
        "type": "integer",
        "description": "The `total` the previous page returned.",
    },
}


@dataclass(frozen=True)
class PageWindow:
    """Which rows of `total` one page shows; `seen_total` is the total the Agent sent back."""

    page: int
    page_size: int
    total: int
    seen_total: Optional[int] = None

    @property
    def start(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def stop(self) -> int:
        return min(self.start + self.page_size, self.total)

    @property
    def last_page(self) -> int:
        return max(1, -(-self.total // self.page_size))

    @property
    def has_next(self) -> bool:
        return self.page < self.last_page

    @property
    def total_changed(self) -> bool:
        return self.seen_total is not None and self.seen_total != self.total

    def resolve_rows(self, rows: Sequence[Any]) -> List[Any]:
        """The rows of this page out of every row, in the order the core gave them."""
        return list(rows[self.start:self.stop])


def resolve_page_refusal(page: int, page_size: int, total: int,
                         seen_total: Optional[int] = None) -> Optional[Tuple[str, str]]:
    """
    Why `page` and `page_size` cannot page `total` rows, as (message, next),
    or None when they can. A page past the last one is refused too: the Agent
    learns the last page instead of reading an empty one as "no more rows";
    when the rows shrank under it since `seen_total`, it is told to start over.
    `page` and `page_size` are within PAGE_ARGUMENTS' bounds: the common
    argument check refused any other (mcp-tools §1.352 b.9).
    """
    window = PageWindow(page, page_size, total, seen_total)
    if page > window.last_page and window.total_changed:
        return (f"There is no page {page} any more: the total changed from {seen_total} to "
                f"{total} since the previous page.",
                f"Call again with page=1 and total={total}.")
    if page > window.last_page:
        return (f"There is no page {page}: {total} row(s) make {window.last_page} page(s) "
                f"of {page_size}.",
                f"Call again with page={window.last_page} or less.")
    return None


def build_page_fields(window: PageWindow) -> Dict[str, Any]:
    """`page`, `page_size` and `total`, as every paged result carries them."""
    return {"page": window.page, "page_size": window.page_size, "total": window.total}


def build_page_warnings(window: PageWindow) -> List[str]:
    """The warning a page carries when the total moved under the Agent's feet."""
    if not window.total_changed:
        return []
    return [f"The total changed from {window.seen_total} to {window.total} since the previous "
            f"page, so rows may have moved between pages; start again from page 1."]


def build_next_page_step(window: PageWindow, call: str, otherwise: str) -> str:
    """
    `next` of a paged result: start over when the total changed, the next
    page when there is one, else `otherwise` ("" when there is no step).
    `call` is the tool call to repeat, written as the Agent would write it.
    """
    if window.total_changed:
        return f"Call {call} again with page=1 and total={window.total}."
    if window.has_next:
        return (f"This is page {window.page} of {window.last_page}; for the next one call {call} "
                f"with page={window.page + 1} and total={window.total}. {otherwise}").rstrip()
    return otherwise
