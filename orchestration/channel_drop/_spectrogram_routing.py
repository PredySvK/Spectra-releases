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
    capacity: Optional[int],
    *,
    kind_name: str,
) -> SpectrogramDropPlan:
    """Decide what the pooled channels ``dropped`` -- ``(descriptor, is_tacho)``
    in drop order -- do to a spectrogram holding the channels ``held`` (their
    descriptors, ``TACHO_KEY`` included), of an Analysis kind that holds
    ``capacity`` channels.

    - A channel the spectrogram holds (the plan marked it a recompute) is
      computed again, with the tacho the user dropped onto it, if any.
    - A new channel is taken, the first ``capacity`` in drop order; the rest
      are logged. At the limit a new one replaces the oldest when it lands,
      and a held channel it pushes out is not computed again.
    - A tacho is one the user drops onto a channel: it rides on the new
      channel the drop brings, else on the channels held, which are computed
      again against it. A tacho of another file than its channel is refused.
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

    taken = channels if capacity is None else channels[:capacity]
    if len(channels) > len(taken):
        messages.append(f"WARN: {kind_name} holds {capacity} channel(s); not added: "
                        f"{_names(channels[len(taken):])}.")
    if taken and capacity is not None and len(held) + len(taken) > capacity:
        messages.append(f"SYSTEM: Replacing previous spectrogram channel with '{taken[-1]['channel_name']}'.")
        # The held channels the new ones push out are not computed again.
        evicted = {drop_key(desc) for desc in held[:len(held) + len(taken) - capacity]}
        recomputes = [desc for desc in recomputes if drop_key(desc) not in evicted]

    of_held: list[dict] = []
    if tachos:
        tacho = tachos[0]
        if len(tachos) > 1:
            messages.append(f"WARN: {kind_name} tracks a channel against one tacho; not added: "
                            f"{_names(tachos[1:])}.")
        if taken:
            taken = [_tracked(desc, tacho, messages) or desc for desc in taken]
        elif recomputes:
            recomputes = [_tracked(desc, tacho, messages) or desc for desc in recomputes]
        else:
            # Nothing else in the drop: the channels held are computed again against it.
            of_held = [desc for desc in (_tracked(build_channel_address(dict(held_desc)), tacho, messages)
                                         for held_desc in held) if desc is not None]

    computes = (*recomputes, *of_held, *taken)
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
