"""Layer import rules, checked statically so no extra dependency is needed.

domain/          pure domain: no framework, SDK, I/O or other layer imports
application/     ports, use cases, graph: no infrastructure, presentation, SDKs
infrastructure/  adapters: may use application ports and domain, not graph or UI
presentation/    may use application and domain, never infrastructure directly
shared/          settings and errors only
wiring, mcp_servers, checkpoints, drive_auth, demo, evaluate, notion_schema, serve
composition roots: no layer
may import them (demo is the local synthetic batch, evaluate the real one; no production
root may import demo)
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parents[1] / "src" / "job_matching"

SDKS = (
    "deepagents",
    "fastapi",
    "google",
    "googleapiclient",
    "google_auth_httplib2",
    "google_auth_oauthlib",
    "httplib2",
    "httpx",
    "httpx2",
    "kordoc",
    "langchain_openai",
    "langfuse",
    "mcp",
    "openai",
    "psycopg",
    "psycopg_pool",
    "starlette",
)
FRAMEWORKS = ("langchain", "langchain_core", "langgraph")
OWN = "job_matching"

RULES = {
    "domain": SDKS
    + FRAMEWORKS
    + tuple(
        f"{OWN}.{layer}"
        for layer in (
            "application",
            "infrastructure",
            "presentation",
            "shared",
            "wiring",
            "main",
            "mcp_servers",
            "checkpoints",
            "drive_auth",
            "demo",
            "evaluate",
            "notion_schema",
            "serve",
        )
    ),
    # The graph receives a checkpointer from wiring; it never opens one itself.
    "application": SDKS
    + ("langgraph.checkpoint.postgres",)
    + tuple(
        f"{OWN}.{layer}"
        for layer in (
            "infrastructure",
            "presentation",
            "wiring",
            "main",
            "mcp_servers",
            "checkpoints",
            "drive_auth",
            "demo",
            "evaluate",
            "notion_schema",
            "serve",
        )
    ),
    "infrastructure": (
        f"{OWN}.application.use_cases",
        f"{OWN}.application.graph",
        f"{OWN}.presentation",
        f"{OWN}.wiring",
        f"{OWN}.main",
        f"{OWN}.mcp_servers",
        f"{OWN}.checkpoints",
        f"{OWN}.drive_auth",
        f"{OWN}.demo",
        f"{OWN}.evaluate",
        f"{OWN}.notion_schema",
        f"{OWN}.serve",
    ),
    "presentation": (
        f"{OWN}.infrastructure",
        f"{OWN}.wiring",
        f"{OWN}.mcp_servers",
        f"{OWN}.checkpoints",
        f"{OWN}.drive_auth",
        f"{OWN}.demo",
        f"{OWN}.evaluate",
        f"{OWN}.notion_schema",
        f"{OWN}.serve",
    ),
    "shared": tuple(
        f"{OWN}.{layer}"
        for layer in (
            "domain",
            "application",
            "infrastructure",
            "presentation",
            "wiring",
            "mcp_servers",
            "checkpoints",
            "drive_auth",
            "demo",
            "evaluate",
            "notion_schema",
            "serve",
        )
    ),
}


def imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def forbidden(module: str, prefixes: tuple[str, ...]) -> bool:
    return any(module == p or module.startswith(f"{p}.") for p in prefixes)


def cases():
    for layer, prefixes in RULES.items():
        for path in sorted((PACKAGE / layer).rglob("*.py")):
            yield pytest.param(path, prefixes, id=path.relative_to(PACKAGE).as_posix())


@pytest.mark.parametrize(("path", "prefixes"), list(cases()))
def test_layer_imports(path, prefixes):
    violations = [m for m in imported_modules(path) if forbidden(m, prefixes)]
    assert not violations, f"{path.name} imports {violations}"


def test_no_relative_imports_cross_layers():
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        relative = [
            n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level > 1
        ]
        assert not relative, f"{path} uses parent-relative imports"


def test_rules_detect_a_violation():
    assert forbidden("langgraph.graph", RULES["domain"])
    assert forbidden(f"{OWN}.infrastructure.drive", RULES["application"])
    assert not forbidden(f"{OWN}.application.ports", RULES["infrastructure"])
    assert all(forbidden(f"{OWN}.mcp_servers", rules) for rules in RULES.values())
    assert all(forbidden(f"{OWN}.checkpoints", rules) for rules in RULES.values())
    assert all(forbidden(f"{OWN}.drive_auth", rules) for rules in RULES.values())
    assert all(forbidden(f"{OWN}.demo", rules) for rules in RULES.values())
    assert all(forbidden(f"{OWN}.notion_schema", rules) for rules in RULES.values())
    assert all(forbidden(f"{OWN}.serve", rules) for rules in RULES.values())
    assert forbidden("psycopg_pool", RULES["application"])
    assert forbidden("langgraph.checkpoint.postgres.aio", RULES["application"])
    assert not forbidden("langgraph.checkpoint.base", RULES["application"])


def test_production_wiring_never_uses_the_demo():
    """The synthetic stand-ins stay out of every production path."""
    roots = [
        "wiring.py",
        "mcp_servers.py",
        "checkpoints.py",
        "drive_auth.py",
        "evaluate.py",
        "notion_schema.py",
        "serve.py",
    ]
    for name in roots:
        path = PACKAGE / name
        if path.exists():
            assert not [
                m for m in imported_modules(path) if forbidden(m, (f"{OWN}.demo",))
            ], f"{name} imports the demo"
