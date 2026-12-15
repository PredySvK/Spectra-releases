"""
What one Agent tool is, in one place (mcp-tools §1.352): its wire facts --
name, title, description, input schema, annotations -- and what is never
sent to the Agent: its argument rules and its project access.

Plain stdlib: tools/list answers from here before any floor of Spectra is
imported (mcp-gui-host §1.361 b.3).
"""

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple


@dataclass(frozen=True)
class ToolActions:
    """
    A tool's actions (mcp-tools §1.352 b.9): `argument` is the enum argument
    that picks one; `takes` maps an argument that belongs to some actions only
    to those actions, `needs` an argument some actions cannot do without to
    those actions. The common argument check refuses the rest.
    """

    argument: str
    takes: Mapping[str, Tuple[str, ...]]
    needs: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)


# The shapes of an ArgumentCombination; the rule language has these four and no conditions (§1.411).
COMBINATION_REQUIRES = "requires"
COMBINATION_EXCLUDES = "excludes"
COMBINATION_AT_LEAST_ONE = "at_least_one"
COMBINATION_EXACTLY_ONE = "exactly_one"
COMBINATION_SHAPES = (COMBINATION_REQUIRES, COMBINATION_EXCLUDES, COMBINATION_AT_LEAST_ONE, COMBINATION_EXACTLY_ONE)


@dataclass(frozen=True)
class ArgumentCombination:
    """
    Which arguments of a tool go together (mcp-tools §1.411). `shape`
    reads `arguments` so: requires -- the first goes only with one of the
    rest; excludes -- the first goes with none of the rest; at_least_one /
    exactly_one -- of all of them. `why` follows the common wording of the
    refusal; `actions` (values of the tool's action argument) limits the rule
    to those actions, empty: every call. An argument counts as given when its
    value is not empty: not None, false, "", [] or {}.
    """

    shape: str
    arguments: Tuple[str, ...]
    why: str = ""
    actions: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.shape not in COMBINATION_SHAPES:
            raise ValueError(f"No such combination shape: {self.shape}")


# A tool's project access, which the write rules read (mcp-project §1.355):
# none -- not over the open project (it opens one, or works on the user's own
# things or on a job); reads -- over the open project, only reading it, so it
# runs with a note while a Spectra window holds the project; writes -- over
# the open project and writing it, so it is refused while a window holds it.
PROJECT_NONE = "none"
PROJECT_READS = "reads"
PROJECT_WRITES = "writes"
PROJECT_ACCESSES = (PROJECT_NONE, PROJECT_READS, PROJECT_WRITES)


@dataclass(frozen=True)
class ToolDefinition:
    """
    One Agent tool. `name`, `title`, `description`, `input_schema` and
    `annotations` go on the wire (`build_wire`); `project_access` (one of
    PROJECT_ACCESSES: whether dispatch runs it over the open project and
    whether it writes it), `actions` (which argument
    belongs to which action, §1.352 b.9) and `combinations` (which argument
    goes with which, checked in this order so rules on what is given come
    before rules on what is missing, §1.411) do not -- the schema stays flat
    and the description says the same in its own words.
    """

    name: str
    title: str
    description: str
    input_schema: Mapping[str, Any]
    annotations: Mapping[str, bool]
    project_access: str
    actions: Optional[ToolActions] = None
    combinations: Tuple[ArgumentCombination, ...] = ()

    def __post_init__(self) -> None:
        if self.project_access not in PROJECT_ACCESSES:
            raise ValueError(f"No such project access: {self.project_access}")

    def build_wire(self) -> Dict[str, Any]:
        """The tool as tools/list sends it: its own dicts, a caller may change them."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": copy.deepcopy(dict(self.input_schema)),
            "annotations": dict(self.annotations),
        }
