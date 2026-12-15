"""Pure decisions for the channels dropped on a spectrogram (#1063)."""

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from core.channel_drop import TACHO_KEY, build_channel_address

from orchestration.channel_drop._drop_plan import RECOMPUTE_KEY
from orchestration.channel_drop._routing import drop_key


@dataclass(frozen=True)
class SpectrogramDropPlan:
    """What a drop computes on a spectrogram: ``computes`` are the descriptors
    to compute, in drop order -- a tacho the user dropped rides on the channel
    it tracks (``TACHO_KEY``); ``of_held`` the ``drop_key``s among them that
    compute a channel the spectrogram held when the drop came, which land only
    while it still does; ``messages`` what the log says about the rest."""

    computes: tuple[dict, ...] = ()
    of_held: frozenset = frozenset()
    messages: tuple[str, ...] = ()


def plan_spectrogram_drop(
    dropped: Sequence[tuple[dict, bool]],
    held: Sequence[Mapping],
    shown: Optional[Mapping],
    *,
    kind_name: str,
) -> SpectrogramDropPlan:
    """Decide what the pooled channels ``dropped`` -- ``(descriptor, is_tacho)``
    in drop order -- do to a graph holding the spectrograms ``held`` (their
    descriptors, ``TACHO_KEY`` included), ``shown`` the Shown one among them
    (None when it is none of them).

    - A channel the graph holds (the plan marked it a recompute) is
      computed again, with the tacho the user dropped onto it, if any.
    - Every new channel is channels; each lands beside the ones held (dock
      §1.378 b.5).
    - A tacho is one the user drops onto a channel: it rides on the new
      channels the drop brings, else on the recomputed ones, else on the
      Shown spectrogram's channel, computed again against it -- not on every
      one held, whose other files would refuse it. With none shown it is
      refused. A tacho of another file than its channel is refused.
      Onto an empty spectrogram, with no other channel in the drop, a tacho is
      a channel of its own -- as when it is opened. One tacho per drop.
    """
    messages: list[str] = []
    held_by_key = {drop_key(desc): desc for desc in held}

    recomputes = []
    for desc, _is_tacho in dropped:
        if not desc.get(RECOMPUTE_KEY):
            continue
        held_tacho = held_by_key.get(drop_key(desc), {}).get(TACHO_KEY)
        recomputes.append({TACHO_KEY: held_tacho, **desc} if held_tacho and not desc.get(TACHO_KEY) else desc)
    channels = [desc for desc, is_tacho in dropped if not desc.get(RECOMPUTE_KEY) and not is_tacho]
    tachos = [desc for desc, is_tacho in dropped if not desc.get(RECOMPUTE_KEY) and is_tacho]
    if not channels and not held and not recomputes and tachos:
        channels.append(tachos.pop(0))

    of_held: list[dict] = []
    if tachos:
        tacho = tachos[0]
        if len(tachos) > 1:
            messages.append(f"WARN: {kind_name} tracks a channel against one tacho; not added: "
                            f"{_names(tachos[1:])}.")
        if channels:
            channels = [_tracked(desc, tacho, messages) or desc for desc in channels]
        elif recomputes:
            recomputes = [_tracked(desc, tacho, messages) or desc for desc in recomputes]
        elif shown is not None:
            # Nothing else in the drop: the Shown channel is computed again against it.
            tracked = _tracked(build_channel_address(dict(shown)), tacho, messages)
            of_held = [tracked] if tracked is not None else []
        else:
            messages.append(f"WARN: {kind_name} shows no channel of yours to track against "
                            f"'{tacho['channel_name']}'; show one, then drop the tacho again.")

    computes = (*recomputes, *of_held, *channels)
    return SpectrogramDropPlan(
        computes=computes,
        of_held=frozenset(drop_key(desc) for desc in (*recomputes, *of_held)),
        messages=tuple(messages))


def _tracked(desc: dict, tacho: Mapping, messages: list[str]) -> Optional[dict]:
    """``desc`` tracked against the dropped ``tacho``; None, and the refusal
    in ``messages``, when the tacho is of another file."""
    name = tacho["channel_name"]
    if tacho["file_path"] != desc["file_path"]:
        messages.append(
            f"ERROR: '{name}' comes from a different file than the channel already on this spectrogram. "
            "Vibration and tacho must come from the same measurement.")
        return None
    if desc.get(TACHO_KEY):
        messages.append(f"SYSTEM: Replacing previous tacho channel with '{name}'.")
    return {**desc, TACHO_KEY: {"channel_name": name, "channel_index": int(tacho["channel_index"])}}


def _names(descriptors) -> str:
    return ", ".join(desc["channel_name"] for desc in descriptors)
