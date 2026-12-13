import importlib.util
import sys
from pathlib import Path

# Load the fakes as a plain module (tests/ is not a package).
_spec = importlib.util.spec_from_file_location(
    "graph_support", Path(__file__).with_name("support.py")
)
support = importlib.util.module_from_spec(_spec)
sys.modules["graph_support"] = support
_spec.loader.exec_module(support)
