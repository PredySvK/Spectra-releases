"""A paged tool's `page`, `page_size` and `total` checked into one PageWindow (mcp-tools §1.353 b.5)."""

from typing import Any, Mapping

from view_models.agent_tools import (
    DEFAULT_PAGE_SIZE,
    PageWindow,
    resolve_page_refusal,
)

from ._tool_call import build_invalid_argument


def resolve_page_window(arguments: Mapping[str, Any], total: int, *, project: str) -> PageWindow:
    """The page the Agent asked for out of `total` rows, or an `invalid_argument` saying why not."""
    page = arguments.get("page", 1)
    page_size = arguments.get("page_size", DEFAULT_PAGE_SIZE)
    seen_total = arguments.get("total")
    refusal = resolve_page_refusal(page, page_size, total, seen_total)
    if refusal is not None:
        message, next_step = refusal
        raise build_invalid_argument(project, message, next_step)
    return PageWindow(page, page_size, total, seen_total)
