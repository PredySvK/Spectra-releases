"""
A tool's arguments checked against its own input schema and the tool list's
declared rules (mcp-tools §1.354 b.2, §1.352).

The SDK's validation is not used: it would answer with a protocol error the
model learns nothing from, where `invalid_argument` names the valid values.
Covers the part of JSON Schema the tool list uses -- required, type, enum,
minimum/maximum and no unknown keys -- TOOL_ACTIONS: an argument given to
an action it does not belong to, an action without an argument it needs --
and TOOL_COMBINATIONS: arguments that do not go together, one wording per
shape (§1.411). Runs before the project is resolved, so argument errors come first.
"""

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from view_models.agent_tools import (
    COMBINATION_EXACTLY_ONE,
    COMBINATION_EXCLUDES,
    COMBINATION_REQUIRES,
    TOOL_ACTIONS,
    TOOL_COMBINATIONS,
    ArgumentCombination,
    ToolActions,
)

from ._tool_call import ToolError, build_invalid_argument

_TYPES = {
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
    "boolean": lambda value: isinstance(value, bool),
    "object": lambda value: isinstance(value, Mapping),
    "array": lambda value: isinstance(value, list),
}


def resolve_tool_arguments(tool: Mapping[str, Any], arguments: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """`arguments` as the tool's schema and declared rules allow them, or a ToolError saying what is wrong."""
    name = tool["name"]
    schema = tool["inputSchema"]
    properties: Mapping[str, Mapping[str, Any]] = schema.get("properties", {})
    arguments = {} if arguments is None else arguments
    if not isinstance(arguments, Mapping):
        raise build_invalid_argument(
            None, f"The arguments of {name} must be an object.", f"Call {name} with named arguments.")
    project = arguments.get("project")
    written = project if isinstance(project, str) else None

    def refuse(message: str, next_step: str, **extra) -> ToolError:
        return build_invalid_argument(written, message, next_step, **extra)

    unknown = sorted(key for key in arguments if key not in properties)
    if unknown:
        raise refuse(f"{name} has no argument '{unknown[0]}'.",
                     f"Call {name} with only the arguments it has.", valid=list(properties))
    for key in schema.get("required", ()):
        if key not in arguments:
            raise refuse(f"{name} needs the argument '{key}'.", f"Call {name} again with '{key}'.")
    for key, value in arguments.items():
        spec = properties[key]
        kind = spec.get("type")
        if kind in _TYPES and not _TYPES[kind](value):
            raise refuse(f"The argument '{key}' of {name} must be a {kind}.",
                         f"Call {name} again with '{key}' as a {kind}.")
        if "enum" in spec and value not in spec["enum"]:
            raise refuse(f"The argument '{key}' of {name} cannot be {value!r}.",
                         f"Call {name} with one of the valid values of '{key}'.",
                         valid=list(spec["enum"]))
    actions = TOOL_ACTIONS.get(name)
    if actions is not None:
        action = arguments.get(actions.argument)
        called = f'{name}({actions.argument}="{action}")'
        for key, taking in actions.takes.items():
            if key in arguments and action not in taking:
                raise refuse(f"The argument '{key}' of {name} is only for "
                             f"{_actions_text(actions.argument, taking)}, not {actions.argument}=\"{action}\".",
                             f"Call {called} without '{key}', or {name} with one of the valid "
                             f"'{actions.argument}' values.", valid=list(taking))
        for key, needing in actions.needs.items():
            if key not in arguments and action in needing:
                raise refuse(f"{called} needs the argument '{key}'.", f"Call {called} again with '{key}'.",
                             valid=list(needing))
    for combination in TOOL_COMBINATIONS.get(name, ()):
        broken = _broken_combination(name, combination, arguments, actions)
        if broken is not None:
            message, next_step, valid = broken
            raise refuse(" ".join(filter(None, (message, combination.why))), next_step, valid=valid)
    for key, value in arguments.items():
        spec = properties[key]
        bounds = _bounds_text(spec)
        if bounds and not spec.get("minimum", value) <= value <= spec.get("maximum", value):
            raise refuse(f"The argument '{key}' of {name} must be {bounds}, not {value}.",
                         f"Call {name} again with '{key}' {bounds}.")
    return dict(arguments)


def _broken_combination(name: str, combination: ArgumentCombination, arguments: Mapping[str, Any],
                        actions: Optional[ToolActions]) -> Optional[Tuple[str, str, List[str]]]:
    """The message, next step and valid arguments of `combination` broken by `arguments`; None when kept."""
    if combination.actions:
        action = arguments.get(actions.argument)
        if action not in combination.actions:
            return None
        called = f'{name}({actions.argument}="{action}")'
    else:
        called = name
    given = [key for key in combination.arguments if _is_given(arguments.get(key))]
    first, others = combination.arguments[0], list(combination.arguments[1:])
    if combination.shape == COMBINATION_REQUIRES:
        if first not in given or set(given) & set(others):
            return None
        return (f"The argument '{first}' of {called} goes only with {_names_text(others, 'or')}.",
                f"Call {called} again with {_names_text(others, 'or')}, or without '{first}'.", others)
    if combination.shape == COMBINATION_EXCLUDES:
        clashing = [key for key in others if key in given]
        if first not in given or not clashing:
            return None
        return (f"The argument '{first}' of {called} cannot go with {_names_text(clashing, 'or')}.",
                f"Call {called} again without {_names_text(clashing, 'and')}, or without '{first}'.",
                [first, *clashing])
    every = list(combination.arguments)
    if not given:
        return (f"{called} needs one of {_names_text(every, 'or')}.",
                f"Call {called} again with one of them.", every)
    if combination.shape == COMBINATION_EXACTLY_ONE and len(given) > 1:
        return (f"{called} takes only one of {_names_text(every, 'or')}, not {_names_text(given, 'and')} "
                f"together.", f"Call {called} again with only one of them.", given)
    return None


def _is_given(value: Any) -> bool:
    """Whether an argument counts as given: its value is not empty (None, false, "", [] or {})."""
    return value is not None and value is not False and value != "" and value != [] and value != {}


def _names_text(names: Sequence[str], joint: str) -> str:
    """'a', 'b' or 'c': argument names as a refusal reads them."""
    quoted = [f"'{key}'" for key in names]
    return quoted[0] if len(quoted) == 1 else f"{', '.join(quoted[:-1])} {joint} {quoted[-1]}"


def _bounds_text(spec: Mapping[str, Any]) -> str:
    """A number's bounds as the Agent reads them; empty when it has none."""
    low, high = spec.get("minimum"), spec.get("maximum")
    if low is not None and high is not None:
        return f"from {low} to {high}"
    if low is not None:
        return f"at least {low}"
    if high is not None:
        return f"at most {high}"
    return ""


def _actions_text(argument: str, actions: Sequence[str]) -> str:
    """`what="a" or what="b"`: the actions an argument belongs to."""
    return " or ".join(f'{argument}="{action}"' for action in actions)
