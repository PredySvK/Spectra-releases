"""The pipe name of a project's claim, from its identity (#1144)."""
import hashlib

from io_modules.project_store import project_identity


def build_claim_name(project_path: str) -> str:
    """One project reached as Z:\\... and \\\\server\\... holds one name (#1144)."""
    key = project_identity(project_path)
    return "spectra-project-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
