"""Architecture invariants, enforced mechanically (ARCHITECTURE.md#layers).

Failures explain how to fix the violation, so an agent can repair it without asking.
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "chatlpt"

# layer -> layers it may import (itself is always allowed)
ALLOWED: dict[str, set[str]] = {
    "utils": set(),
    "contracts": set(),
    "errors": {"contracts"},
    "protocols": {"contracts", "errors"},
    "config": {"contracts", "errors"},
    "services": {"contracts", "errors", "protocols", "config", "utils"},
    "store": {"contracts", "errors", "protocols", "config", "utils"},
    "adapters": {"contracts", "errors", "protocols", "config", "utils"},
    "testing": {"contracts", "errors", "protocols", "utils"},
    "runtime": {"contracts", "errors", "protocols", "config", "utils", "services", "store", "adapters"},
    "http": {"contracts", "errors", "runtime", "config"},
    "entry": {"*"},
}

# third-party package -> the only modules (path prefixes under src/chatlpt) that may import it
CONFINED: dict[str, tuple[str, ...]] = {
    "livepeer_builder": (
        "adapters/engine.py",
        "adapters/engine_actors.py",
        "adapters/engine_auth.py",
        "adapters/engine_failures.py",
        "adapters/engine_images.py",
        "adapters/engine_jobs.py",
        "adapters/engine_voice.py",
        "adapters/discovery.py",
        "runtime/",
        "http/mcp.py",  # mounts the engine's MCP endpoint
    ),
    "mcp": ("http/mcp.py",),
    "mcp_types": ("http/mcp.py",),
    "livepeer_gateway": (),  # the engine owns the SDK; discovery decorates the engine's source
    "authlib": ("adapters/oauth.py",),
    "joserfc": ("adapters/oauth.py",),
    "httpx": ("adapters/images.py",),
    "httpx2": ("adapters/oauth.py",),  # what authlib uses
    "argon2": ("adapters/passwords.py",),
    "sqlalchemy": ("store/",),
    "alembic": ("store/",),
    "aiosqlite": ("store/",),
    "fastapi": ("http/",),
    "starlette": ("http/",),
    "itsdangerous": ("http/",),
    "uvicorn": ("cli.py",),
}

REMEDIATION = {
    "services": "Services reach persistence, the engine and identity providers only through chatlpt.protocols.",
    "store": "The store implements protocols; it must not call services or adapters.",
    "adapters": "Adapters implement protocols; business rules belong in services.",
    "protocols": "Protocols describe interfaces with contract types only.",
    "contracts": "Contracts are the bottom layer and import nothing else in the package.",
    "http": "The HTTP layer calls the Application (runtime); it never reaches services or stores directly.",
    "testing": "Fakes implement protocols with contract types; they must not depend on implementations.",
}

ENTRY_FILES = ("cli.py", "docs_gen.py", "__init__.py")


def layer_of(path: Path) -> str:
    head = path.relative_to(SRC).parts[0]
    return "entry" if head in ENTRY_FILES else head.removesuffix(".py")


def module_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def imports_of(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text())
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.module, node.lineno))
    return found


@pytest.mark.parametrize("path", module_files(), ids=lambda p: str(p.relative_to(SRC)))
def test_layer_edges(path: Path) -> None:
    layer = layer_of(path)
    allowed = ALLOWED[layer]
    if "*" in allowed:
        return
    for module, line in imports_of(path):
        if not module.startswith("chatlpt."):
            continue
        target = module.split(".")[1]
        target_layer = "entry" if target in ("cli", "docs_gen") else target
        if target_layer == layer or target_layer in allowed:
            continue
        pytest.fail(
            f"{path.relative_to(SRC)}:{line} imports {module} ({layer} -> {target_layer} is not an allowed edge). "
            f"{REMEDIATION.get(layer, '')} See ARCHITECTURE.md#layers."
        )


@pytest.mark.parametrize("path", module_files(), ids=lambda p: str(p.relative_to(SRC)))
def test_third_party_packages_are_confined(path: Path) -> None:
    relative = str(path.relative_to(SRC))
    for module, line in imports_of(path):
        package = module.split(".")[0]
        homes = CONFINED.get(package)
        if homes is None or any(relative.startswith(home) for home in homes):
            continue
        if not homes:
            pytest.fail(
                f"{relative}:{line} imports {package}, which ChatLPT does not use directly. The engine owns it; "
                "reach it through the engine (decorate a part in runtime/engine.py)."
            )
        pytest.fail(
            f"{relative}:{line} imports {package}, which is confined to {homes}. Wrap it behind a protocol "
            f"and implement that protocol in the owning module (ARCHITECTURE.md#third-party-boundaries)."
        )
