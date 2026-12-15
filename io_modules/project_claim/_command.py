"""
One claim command on the wire: `spectra-claim/<version> <command>\\n` (mcp-gui-host §1.360 b.9).

The version travels with every command so a window and a `spectra-mcp.exe` of
different builds never act on each other's words; the reader drops anything
that is not exactly one well-formed line of its own version. (A window older
than #1166 still raises itself on any connection.)
"""

CLAIM_PROTOCOL_VERSION = 1
CLAIM_ACTIVATE = "activate"

_PREFIX = "spectra-claim/"
CLAIM_MAX_COMMAND_BYTES = 256


def encode_claim_command(command: str) -> bytes:
    """One claim command as the wire line its reader expects."""
    return f"{_PREFIX}{CLAIM_PROTOCOL_VERSION} {command}\n".encode("ascii")


def decode_claim_command(data: bytes) -> str | None:
    """The command in one received line, or None for another version, a bare connection or garbage."""
    if len(data) > CLAIM_MAX_COMMAND_BYTES:
        return None
    try:
        line = data.decode("ascii").rstrip("\r\n")
    except UnicodeDecodeError:
        return None
    header, _, command = line.partition(" ")
    if header != f"{_PREFIX}{CLAIM_PROTOCOL_VERSION}" or not command or " " in command:
        return None
    return command
