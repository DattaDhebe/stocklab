"""Preview, add or remove one project-local research instruction."""

from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_IMODE, S_ISLNK, S_ISREG
from tempfile import NamedTemporaryFile

AGENTS = {
    "codex": "AGENTS.md",
    "cursor": "AGENTS.md",
    "claude": "CLAUDE.md",
    "gemini": "GEMINI.md",
    "copilot": ".github/copilot-instructions.md",
}

RULE = (
    "For stock research, use Stock Pick Lab if available. Check market_overview "
    "for the data date and coverage before screen_stocks or analyze_stock. "
    "Preserve WATCH and NO_TRADE. Explain exclusions and hypothetical risk levels. "
    "Never convert a rank into a probability. For performance claims, run "
    "backtest_picks and report sample size, costs and baseline. Flag synthetic "
    "data and missing evidence. Research only. Never place orders."
)
_MARKER = "<!-- stock-pick-lab:"


def _block(origin: str, newline: str) -> str:
    # Record how to restore an empty file or a missing final newline on undo.
    separator = {"created": "", "empty": "", "append": newline, "join": newline * 2}
    return separator[origin] + newline.join(
        (f"{_MARKER}begin {origin} -->", RULE, f"{_MARKER}end -->", "")
    )


def _plan(before: str | None, undo: bool) -> str | None:
    text = before or ""
    if _MARKER in text:
        if text.count(_MARKER) == 2:
            for origin in ("created", "empty", "append", "join"):
                for newline in ("\n", "\r\n"):
                    left, found, right = text.partition(_block(origin, newline))
                    if found:
                        if not undo:
                            return before
                        if left and right and not left.endswith("\n"):
                            left += newline
                        if origin == "created" and not left and not right:
                            return None
                        return left + right
        raise ValueError("Edited or duplicate Stock Pick Lab markers. Review the file manually.")
    if undo:
        return before
    if not text:
        origin = "created" if before is None else "empty"
    else:
        origin = "append" if text.endswith("\n") else "join"
    return text + _block(origin, "\r\n" if "\r\n" in text else "\n")


def _read(path: Path) -> str | None:
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return None
        if S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Refusing a linked path: {part}")
    if not S_ISREG(info.st_mode):
        raise ValueError(f"Expected a regular instructions file: {path}")
    return path.read_bytes().decode("utf-8")


def _write(path: Path, before: str | None, after: str | None) -> None:
    path.parent.mkdir(exist_ok=True)
    if after is None:
        if _read(path) != before:
            raise ValueError("Instructions changed during setup. Preview again.")
        path.unlink()
        return
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(after.encode("utf-8"))
        if _read(path) != before:
            raise ValueError("Instructions changed during setup. Preview again.")
        if before is not None:
            temp.chmod(S_IMODE(path.stat().st_mode))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def setup(project: Path, agent: str, apply: bool = False, undo: bool = False) -> dict:
    """Return a JSON-ready plan. Only --apply writes a change."""
    if agent not in AGENTS:
        raise ValueError(f"Choose an agent from {', '.join(AGENTS)}")
    if not project.is_dir():
        raise ValueError(f"Expected an existing project directory: {project}")
    path = project.absolute() / AGENTS[agent]
    before = _read(path)
    after = _plan(before, undo)
    changed = before != after
    action = "unchanged"
    if changed:
        action = "remove" if undo else "add"
        if apply:
            _write(path, before, after)
    return {
        "agent": agent,
        "path": str(path),
        "action": action,
        "applied": apply and changed,
        "rule": RULE,
    }
