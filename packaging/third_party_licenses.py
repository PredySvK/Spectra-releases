"""Collect runtime dependency notices from the clean build environment."""

from importlib.metadata import Distribution, distribution
from pathlib import Path
import shutil
import sys

from packaging.requirements import Requirement


def find_runtime_distributions(requirements: list[str]) -> dict[str, Distribution]:
    """
    Every distribution `requirements` pull in, by name: followed transitively,
    with the extras each one is asked for (`pyjwt[crypto]` brings
    `cryptography`, mcp-gui-host §1.361 b.1). Markers are evaluated for this
    interpreter and platform -- the build environment's.
    """
    pending = [(requirement.name, frozenset(requirement.extras))
               for requirement in map(Requirement, requirements)]
    found: dict[str, Distribution] = {}
    followed: dict[str, frozenset[str]] = {}
    while pending:
        requested, extras = pending.pop()
        package = distribution(requested)
        name = package.metadata["Name"]
        new_extras = extras - followed.get(name, frozenset())
        if name in followed and not new_extras:
            continue
        # The base dependencies only on the first visit; later visits add extras.
        markers = (({""} if name not in followed else set()) | new_extras)
        found[name] = package
        followed[name] = followed.get(name, frozenset()) | extras
        for dependency in package.requires or ():
            requirement = Requirement(dependency)
            if requirement.marker is None:
                wanted = "" in markers
            else:
                wanted = any(requirement.marker.evaluate({"extra": extra}) for extra in markers)
            if wanted:
                pending.append((requirement.name, frozenset(requirement.extras)))
    return found


def write_third_party_licenses(destination: Path) -> None:
    """Copy wheel license files, metadata notices and the Python license."""
    root = Path(__file__).resolve().parent.parent
    destination.mkdir(parents=True, exist_ok=True)
    requirements = [
        line.split("#", 1)[0].strip()
        for line in (root / "requirements.txt").read_text().splitlines()
        if line.split("#", 1)[0].strip()
    ]
    for name, package in find_runtime_distributions(requirements).items():
        folder = destination / f"{name}-{package.version}"
        folder.mkdir(exist_ok=True)
        # METADATA also carries inline licenses and attribution which older
        # wheels do not expose as separate license files.
        (folder / "METADATA.txt").write_text(package.read_text("METADATA"), encoding="utf-8")
        for entry in package.files or ():
            if any("license" in part.lower() or "copying" in part.lower()
                   or "notice" in part.lower() for part in entry.parts):
                source = Path(package.locate_file(entry))
                if source.is_file():
                    target = folder.joinpath(*(part if part != ".." else "_parent"
                                               for part in entry.parts))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", destination / "Python-LICENSE.txt")
    shutil.copytree(root / "packaging" / "licenses", destination / "Qt", dirs_exist_ok=True)


if __name__ == "__main__":
    write_third_party_licenses(Path(sys.argv[1]))
