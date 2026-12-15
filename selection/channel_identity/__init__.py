"""
Channel identity parsing for the selection floor.

Selection floor: which subset of curves or measurements is relevant?
Channel identity answers whether two curves or measurements refer to the same
physical sensor and direction regardless of reader label formatting, and
which channel of a file a drop or a curve means -- by index,
because same-named channels share everything else.

What does not belong here: reading from disk or file format parsing (io_modules/),
how curves are drawn or Qt widgets (view_models/, gui/), or cache layout logic
(io_modules/result_cache/).
"""

from ._channel_record import ChannelRecord
from ._channel_identity import (
    ChannelKey,
    build_channel_key,
    format_channel_identity,
    format_channel_name,
    is_channel_name_unique,
    resolve_channel_at_index,
    resolve_channel_label,
    split_channel_base_and_direction,
    strip_file_prefix,
    strip_order_overlay_prefix,
    strip_reader_label_prefix,
)

__all__ = [
    "ChannelKey",
    "ChannelRecord",
    "build_channel_key",
    "format_channel_identity",
    "format_channel_name",
    "is_channel_name_unique",
    "resolve_channel_at_index",
    "resolve_channel_label",
    "split_channel_base_and_direction",
    "strip_file_prefix",
    "strip_order_overlay_prefix",
    "strip_reader_label_prefix",
]
