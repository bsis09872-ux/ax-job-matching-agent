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


@pytest.fixture
def documents():
    return support.FakeDocuments()


@pytest.fixture
def prompts():
    return support.FakePrompts()
