"""Run a coroutine on an event loop every async driver in this service supports."""

import asyncio
import sys
from collections.abc import Callable, Coroutine
from typing import Any


def loop_factory() -> Callable[[], asyncio.AbstractEventLoop] | None:
    """psycopg's async mode does not work on Windows' default Proactor loop."""
    return asyncio.SelectorEventLoop if sys.platform == "win32" else None


def run[T](main: Coroutine[Any, Any, T]) -> T:
    """asyncio.run with the loop chosen by loop_factory(). Use it at entry points."""
    return asyncio.run(main, loop_factory=loop_factory())
