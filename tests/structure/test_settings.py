"""Settings are values (docs/exec-plans/completed/plan-08-dependency-injection.md).

Only config.py reads the environment (``Settings.from_env``; builder-core's ``EngineSettings.from_env``
reads ``LPB_*``). Everything else receives settings, so tests build them in code instead of setting
variables, and the composition root decides where configuration comes from.
"""

import ast
import re
from pathlib import Path

from livepeer_builder import EngineSettings

from chatlpt import cli
from chatlpt.config import Settings
from chatlpt.services import reply_tasks, voice

SRC = Path(__file__).resolve().parents[2] / "src" / "chatlpt"
DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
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
    example = (DEPLOY / ".env.example").read_text()
    wrong = [line for line in example.splitlines() if re.match(r"[A-Z_]+=\s+#", line)]
    assert not wrong, f"move each comment to the line above its setting in deploy/.env.example: {wrong}"


def test_compose_gives_the_engine_time_to_stop() -> None:
    """Docker kills a container 10 s after asking it to stop. What a stop waits for, one after the other:
    uvicorn for open connections, then calls and replies (side by side), then the engine for paid work."""
    compose = (DEPLOY / "compose.yaml").read_text()
    grace = re.search(r"^    stop_grace_period: (\d+)s$", compose, re.MULTILINE)
    before = cli.CONNECTIONS_S + max(voice.DRAIN_S + voice.GIVE_UP_S, reply_tasks.DRAIN_S + reply_tasks.END_S)
    needed = before
    for name in ("stream_drain_timeout_s", "session_drain_timeout_s", "async_drain_timeout_s"):
        ours = re.search(rf'^      LPB_{name.upper()}: "(\d+)"', compose, re.MULTILINE)
        needed += float(ours[1]) if ours else EngineSettings.model_fields[name].default
    assert grace is not None and int(grace[1]) > needed, (
        f"set chatlpt's stop_grace_period in deploy/compose.yaml to more than the {needed:.0f} s a stop can "
        f"take: {before:.0f} in ChatLPT, the rest in the engine"
    )


def test_compose_leaves_the_price_files_to_the_env_file() -> None:
    """``environment`` wins over ``env_file``: a price file set there silently overrides the operator's (D37).
    The image already has a default for each."""
    forced = re.findall(
        r"^\s+(CHATLPT_\w*PRICING_FILE):", (DEPLOY / "compose.yaml").read_text(), re.MULTILINE
    )
    assert not forced, f"remove {forced} from deploy/compose.yaml: deploy/.env could not change it"


def test_the_env_example_names_every_setting() -> None:
    example = (DEPLOY / ".env.example").read_text()
    missing = [n for n in Settings.model_fields if not re.search(rf"\bCHATLPT_{n.upper()}\b", example)]
    assert not missing, f"add CHATLPT_<NAME> with its default to deploy/.env.example: {missing}"
