import importlib.util
import sys
from pathlib import Path

import pytest

# Load the fakes as a plain module (tests/ is not a package).
_spec = importlib.util.spec_from_file_location(
    "deep_agent_support", Path(__file__).with_name("support.py")
)
support = importlib.util.module_from_spec(_spec)
sys.modules["deep_agent_support"] = support
_spec.loader.exec_module(support)

# The graph fakes, for the graph exploration tests (also when only this folder runs).
if "graph_support" not in sys.modules:
    _graph = importlib.util.spec_from_file_location(
        "graph_support",
        Path(__file__).parents[2] / "application" / "graph" / "support.py",
    )
    graph_support = importlib.util.module_from_spec(_graph)
    sys.modules["graph_support"] = graph_support
    _graph.loader.exec_module(graph_support)


@pytest.fixture
def documents():
    return support.FakeDocuments()


@pytest.fixture
def prompts():
    return support.FakePrompts()
