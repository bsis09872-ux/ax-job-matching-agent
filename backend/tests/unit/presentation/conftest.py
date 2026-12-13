import importlib.util
import sys
from pathlib import Path

# Load the helpers as a plain module (tests/ is not a package).
_spec = importlib.util.spec_from_file_location(
    "api_support", Path(__file__).with_name("api_support.py")
)
support = importlib.util.module_from_spec(_spec)
sys.modules["api_support"] = support
_spec.loader.exec_module(support)
