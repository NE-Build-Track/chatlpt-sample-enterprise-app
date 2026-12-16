"""Settings are values (docs/exec-plans/completed/plan-08-dependency-injection.md).

Only config.py reads the environment (``Settings.from_env``; builder-core's ``EngineSettings.from_env``
reads ``LPB_*``). Everything else receives settings, so tests build them in code instead of setting
variables, and the composition root decides where configuration comes from.
"""

import ast
import re
from pathlib import Path

from livepeer_builder import EngineSettings

SRC = Path(__file__).resolve().parents[2] / "src" / "chatlpt"
ENV_NAMES = {"environ", "environb", "getenv", "getenvb", "putenv", "unsetenv"}
ALLOWED = {SRC / "config.py"}


def env_reads(path: Path) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        os_attribute = (
            isinstance(node, ast.Attribute)
            and node.attr in ENV_NAMES
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
        )
        from_os = (
            isinstance(node, ast.ImportFrom)
            and node.module == "os"
            and any(alias.name in ENV_NAMES for alias in node.names)
        )
        if os_attribute or from_os:
            lines.append(node.lineno)
    return lines


def test_only_config_reads_the_environment() -> None:
    found = [
        f"{path.relative_to(SRC)}:{line}"
        for path in sorted(SRC.rglob("*.py"))
        if path not in ALLOWED
        for line in env_reads(path)
    ]
    assert not found, (
        f"the environment is read outside config.py: {found}. Add a field to Settings (CHATLPT_*) or take "
        "an EngineSettings (LPB_*) as a parameter. cli.py, the composition root, builds both: "
        "Settings.from_env() and runtime.engine_settings_from_env()."
    )


def test_the_env_example_has_no_comment_after_an_empty_setting() -> None:
    """Compose reads ``NAME=   # why`` as the value ``# why``, and a copy of the file then does not start."""
    example = Path(__file__).resolve().parents[2] / "deploy" / ".env.example"
    wrong = [line for line in example.read_text().splitlines() if re.match(r"[A-Z_]+=\s+#", line)]
    assert not wrong, f"move each comment to the line above its setting in deploy/.env.example: {wrong}"


def test_compose_gives_the_engine_time_to_stop() -> None:
    """Docker kills a container 10 s after asking it to stop. The engine waits longer for work already paid."""
    compose = (Path(__file__).resolve().parents[2] / "deploy" / "compose.yaml").read_text()
    grace = re.search(r"^    stop_grace_period: (\d+)s$", compose, re.MULTILINE)
    needed = 0.0
    for name in ("stream_drain_timeout_s", "session_drain_timeout_s", "async_drain_timeout_s"):
        ours = re.search(rf'^      LPB_{name.upper()}: "(\d+)"', compose, re.MULTILINE)
        needed += float(ours[1]) if ours else EngineSettings.model_fields[name].default
    assert grace is not None and int(grace[1]) > needed, (
        f"set chatlpt's stop_grace_period in deploy/compose.yaml to more than the engine's {needed:.0f} s"
    )
