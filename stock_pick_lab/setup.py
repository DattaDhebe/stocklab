"""Preview, add or remove one project-local research instruction."""

import sysconfig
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

_LEGACY_RULE = (
    "For stock research, use Stock Pick Lab if available. Check market_overview "
    "for the data date and coverage before screen_stocks or analyze_stock. "
    "Preserve WATCH and NO_TRADE. Explain exclusions and hypothetical risk levels. "
    "Never convert a rank into a probability. For performance claims, run "
    "backtest_picks and report sample size, costs and baseline. Flag synthetic "
    "data and missing evidence. Research only. Never place orders."
)
_PREVIOUS_RULE = (
    "For stock research, check Stock Pick Lab data_health and market_overview for the cutoff and coverage. "
    "Use pick_stocks to compare previous and current signals, dated reports, forecast history, and "
    "hypothetical entry, stop, target and gap scenarios. Preserve WATCH and NO_TRADE. "
    "Explain exclusions with explain_rejection. Only recorded forecasts have probabilities. "
    "Use compare_strategies for economic evidence and backtest_picks for the CSV target simulation. "
    "Report completed profitable fills, costs, drawdown, benchmark, missing data and uncertainty. "
    "Label fictional inputs. Research only. Never place orders."
)
RULE = (
    _PREVIOUS_RULE
    + " Reply in the user's language. Preserve qualified tickers, currencies and dates. "
    "Use review_risk only when configured and the user explicitly authorizes a paper account review. "
    "Never fetch portfolio data for general screening."
)
_MARKER = "<!-- stock-pick-lab:"


def _block(origin: str, newline: str, rule: str = RULE) -> str:
    # Record how to restore an empty file or a missing final newline on undo.
    separator = {"created": "", "empty": "", "append": newline, "join": newline * 2}
    return separator[origin] + newline.join(
        (f"{_MARKER}begin {origin} -->", rule, f"{_MARKER}end -->", "")
    )


def _plan(before: str | None, undo: bool) -> str | None:
    text = before or ""
    if _MARKER in text:
        if text.count(_MARKER) == 2:
            for origin in ("created", "empty", "append", "join"):
                for newline in ("\n", "\r\n"):
                    for rule in (RULE, _PREVIOUS_RULE, _LEGACY_RULE):
                        left, found, right = text.partition(_block(origin, newline, rule))
                        if not found:
                            continue
                        if not undo:
                            return left + _block(origin, newline) + right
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
    from .study import _outside_forecast_book

    _outside_forecast_book(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    if after is None:
        if _read(path) != before:
            raise ValueError("Instructions changed during setup. Preview again.")
        path.unlink()
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(after.encode("utf-8"))
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if _read(path) != before:
            raise ValueError("Instructions changed during setup. Preview again.")
        if before is not None:
            temp.chmod(S_IMODE(path.stat().st_mode))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _execute_plan(path: Path, before: str | None, after: str | None, apply: bool) -> bool:
    """Apply only on request and reject a stale preview or a failed readback."""
    if apply and before != after:
        _write(path, before, after)
    current = _read(path)
    if current != (after if apply else before):
        raise ValueError("Instructions changed during setup. Preview again.")
    return current == after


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
        action = "remove" if undo else "update" if _MARKER in (before or "") else "add"
    verified = _execute_plan(path, before, after, apply)
    return {
        "agent": agent,
        "path": str(path),
        "action": action,
        "applied": apply and changed,
        "verified": verified,
        "rule": RULE,
    }


def setup_skill(project: Path, agent: str, apply: bool = False, undo: bool = False) -> dict:
    """Install the packaged instructions alone, refusing any conflicting local edit."""
    if agent not in {"codex", "claude"} or not project.is_dir():
        raise ValueError("Choose codex or claude and an existing project directory")
    relative = Path("skills", "stock-pick-lab", "SKILL.md")
    source = Path(__file__).resolve().parents[1] / relative
    if not source.is_file():
        source = Path(sysconfig.get_path("data"), "share", "stock-pick-lab") / relative
    content = source.read_bytes().decode("utf-8")
    path = project.absolute() / (".agents" if agent == "codex" else ".claude") / relative
    before = _read(path)
    if before is not None and before != content:
        raise ValueError("Skill differs from this package. Review it manually.")
    after = None if undo else content
    changed = before != after
    verified = _execute_plan(path, before, after, apply)
    return {"agent": agent, "path": str(path), "action": ("remove" if undo else "add")
            if changed else "unchanged", "applied": apply and changed,
            "verified": verified, "skill": content}
