"""
Internal implementation of channel identity parsing.
"""
import re
from typing import Any, Iterable, Mapping, Optional, Tuple

_LEADING_TAG_RE = re.compile(r"^(Set|Col)\s*#\d+(\s*\[[^\]]*\])?:\s*", re.IGNORECASE)
# The file's own words before a channel's name ("Time for Inverter_Cover:+Z"): the one list,
# a prefix a real measurement brings is one more entry here.
_CHANNEL_NAME_PREFIXES = ("Time for", "Signal for")
_CHANNEL_NAME_PREFIX_RE = re.compile(
    r"^(?:%s)\s+" % "|".join(r"\s+".join(map(re.escape, prefix.split())) for prefix in _CHANNEL_NAME_PREFIXES),
    re.IGNORECASE)
# ":+X", "_Y", and the HEADlab form "LFMAS +Y" (a space needs its sign, so "Channel X" is not a direction)
_DIRECTION_SUFFIX_RE = re.compile(r"(?:[:_]\s*[+-]?|\s+[+-])([XYZxyz])$")
_ORDER_OVERLAY_PREFIX_RE = re.compile(r"^(O:[^\s]+\s+)+", re.IGNORECASE)


def split_channel_base_and_direction(raw_label: str) -> Tuple[str, Optional[str]]:
    """
    Strips a reader's bookkeeping prefix ("Set #5: Time for ", "Col #2
    [ACCELEROMETER]: ") and, if the label ends in a direction marker
    (":+X", "_Y", ...), splits it off. A label with no recognisable marker
    (every ASC channel, e.g. "Channel_1") comes back with direction=None --
    that is not a parse failure, ASC just does not encode direction.
    """
    label = str(raw_label).strip()
    label = _LEADING_TAG_RE.sub("", label)
    label = _CHANNEL_NAME_PREFIX_RE.sub("", label).strip()

    match = _DIRECTION_SUFFIX_RE.search(label)
    if match:
        base = label[:match.start()].strip()
        # A label that is only a marker ("_X") is the channel's name: splitting
        # it would leave a channel with no name (#1160).
        if base:
            return base, match.group(1).upper()

    return label, None


def format_channel_identity(identity: Tuple[str, Optional[str]]) -> str:
    """The Channel name of a parsed identity: sensor and direction joined by a colon, no sign (`ACC1:1:X`)."""
    base, direction = identity
    return f"{base}:{direction}" if direction else base


def format_channel_name(raw_label: str) -> str:
    """
    The Channel name of a channel the file or a graph names `raw_label`:
    sensor and direction joined by a colon, without the direction's sign or
    the file's own prefixes ("Set #5: Time for Inverter_Cover:+Z" is
    "Inverter_Cover:Z"); a channel with no direction is its bare name.
    """
    return format_channel_identity(split_channel_base_and_direction(raw_label))


def strip_file_prefix(raw_name: str) -> str:
    """
    `raw_name` without the file's leading "Time for "/"Signal for ", its
    direction as the file wrote it (sign included): the name a curve carries
    and an exported file is named by -- not the Channel name, which
    `format_channel_name` makes.
    """
    if not raw_name:
        return ""
    return _CHANNEL_NAME_PREFIX_RE.sub("", str(raw_name).strip())


def strip_order_overlay_prefix(label: str) -> str:
    """
    Peels the "O:1 " tag (or a stack of them, "O:2 O:1 Time for X...") off a
    channel name read back from disk. An order overlay used to stamp it onto
    the channel's shared ChannelMetadata.name; nothing writes it any more
    (#160), so only saved data can still carry one -- call this where such
    data is read, not on a name held in memory.
    """
    return _ORDER_OVERLAY_PREFIX_RE.sub("", str(label))


def strip_reader_label_prefix(label: str) -> str:
    """
    Strips the reader's bookkeeping prefix ("Set #5: ", "Col #2 [ACCELEROMETER]: ").
    """
    return _LEADING_TAG_RE.sub("", str(label).strip()).strip()


def _stripped_identity_matches(label: str, name: str, clean_target: str) -> bool:
    return (strip_reader_label_prefix(label) == clean_target
            or bool(name) and strip_reader_label_prefix(name) == clean_target)


def is_channel_name_unique(clean_target: str,
                            channel_identities: Iterable[Tuple[str, str]]) -> bool:
    """
    Whether at most one channel among `channel_identities` (label, name pairs,
    one per physical channel) shares `clean_target` as its stripped identity.

    A file can hold two channels with the same name (two "Mic" columns in one
    ASC export). When that happens, a stripped-name fallback must not fire --
    it cannot tell the columns apart, so a name meant for one column's
    exact reader label would otherwise land on the other (#423). Unknown
    (no channels supplied) is treated as unique: nothing here contradicts it.
    """
    matches = sum(
        1 for label, name in channel_identities
        if _stripped_identity_matches(label, name, clean_target)
    )
    return matches <= 1


def resolve_channel_label(channel_label: str,
                          channel_identities: Iterable[Tuple[str, str]]) -> Optional[str]:
    """
    Which channel (by its key in `channel_identities`) `channel_label` names,
    or None if it names none of them.

    An exact key match always wins. Failing that, the stripped-name fallback
    (a plain name while the channel is keyed by the reader's "Set #N: " /
    "Col #N: " label, or vice versa) only fires when exactly one channel in
    `channel_identities` shares that stripped identity -- a plain name must
    not pick one of two same-named channels (#423).
    """
    identities = list(channel_identities)
    for key, _ in identities:
        if key == channel_label:
            return key

    clean_target = strip_reader_label_prefix(channel_label)
    if not is_channel_name_unique(clean_target, identities):
        return None

    for key, name in identities:
        if _stripped_identity_matches(key, name, clean_target):
            return key
    return None



# Which channel of which file: the file path and the reader's channel index
# (`build_channel_key`).
ChannelKey = Tuple[str, int]


def build_channel_key(file_path: str, channel_index: Any) -> ChannelKey:
    """
    The one hashable key that tells a channel of a file from every other one.

    A file can hold two channels with the same name (two "Mic" columns in one
    ASC export), so the name is never part of it: the reader's channel index
    is the only fact every caller -- a drop descriptor, a curve's meta_ref, a
    stored block's source -- carries for both of them (#426, #428).
    """
    return str(file_path), int(channel_index)


def resolve_channel_at_index(channels: Mapping[str, Any],
                             channel_index: Any) -> Optional[Tuple[str, Any]]:
    """
    The (label, channel) pair of a run's `available_channels` at
    `channel_index`, or None if no channel sits there. Looked up by index,
    never by name, for the same reason as build_channel_key.
    """
    wanted = int(channel_index)
    return next(((label, meta) for label, meta in channels.items()
                 if meta.index == wanted), None)
