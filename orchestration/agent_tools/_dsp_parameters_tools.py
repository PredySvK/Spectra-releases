"""
change_dsp_parameters: the Agent changes the user's Current DSP parameters
when the user explicitly asks (mcp-project §1.358 b.2, b.3) -- one Analysis
kind's ribbon values or the Tacho cleaning of Settings, through the one store
the ribbon binds to, without a confirmation. Nothing else is reachable here:
DSP Defaults, units and display settings are not ribbon fields.

The store is read again first, so `from` is what another process (the
window) wrote last, and the last write wins. Every value is checked before
any is written. A change leaves one line in the server log, each value from
-> to, and every running Spectra window is told to reload; a computation
already planned keeps the config it was planned with.
"""

from typing import Any, Dict, Tuple

from core.tacho_cleaning import TACHO_CLEANING_PARAMS
from view_models.agent_tools import (
    DESCRIBE,
    DESCRIBE_DSP_PARAMETERS,
    DSP_TACHO_CLEANING,
    build_dsp_parameters_change,
    build_dsp_parameters_change_entry,
)
from view_models.analysis_kinds import resolve_ribbon_dsp_fields

from ._agent_host import AgentHost
from ._computation_run import ANALYSIS_BY_KIND, resolve_valid_overrides
from ._tool_call import ToolCall, build_invalid_argument


def run_change_dsp_parameters(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """change_dsp_parameters(kind, parameters); needs no project (§1.356 b.1)."""
    kind = arguments["kind"]
    changes = dict(arguments["parameters"])
    parameters = host.dsp_parameters
    parameters.reload()
    tacho = kind == DSP_TACHO_CLEANING
    analysis_kind = "" if tacho else ANALYSIS_BY_KIND[kind]
    names = (list(TACHO_CLEANING_PARAMS) if tacho
             else [field.name for field in resolve_ribbon_dsp_fields(analysis_kind)])

    def read(name: str) -> Any:
        return parameters.settings_store.value(name) if tacho else parameters.value(analysis_kind, name)

    if not changes:
        raise build_invalid_argument(
            None, f"`parameters` names nothing to change in {kind}.",
            f'Name the parameters the user asked to change, as '
            f'{DESCRIBE}(what="{DESCRIBE_DSP_PARAMETERS}") shows them.', valid=names)
    before = {name: read(name) for name in changes if name in names}
    try:
        if tacho:
            parameters.apply_tacho_cleaning(changes)
        else:
            parameters.apply(analysis_kind, changes)
    except ValueError as error:
        raise build_invalid_argument(
            None, f"Nothing was changed: {error}.",
            f'Use the names and values {DESCRIBE}(what="{DESCRIBE_DSP_PARAMETERS}") shows under '
            f'"{kind}"; DSP Defaults, units and display settings cannot be changed here.',
            valid=names if tacho else resolve_valid_overrides(analysis_kind, changes)) from error
    values: Dict[str, Tuple[Any, Any]] = {name: (before[name], read(name)) for name in changes}
    call.log(build_dsp_parameters_change_entry(kind, values))
    changed = any(old != new for old, new in values.values())
    windows = host.windows.send_dsp_parameters_reload() if changed else 0
    call.succeed(build_dsp_parameters_change(kind, values, windows))
