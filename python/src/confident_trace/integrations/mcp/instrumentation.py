"""MCP 2.x spans are native; MCP 1.x clients and servers are wrapped."""

from importlib.metadata import PackageNotFoundError, version

from ..._attributes import Integration
from .._shared.execution import State
from . import _native, _patched
from ._constants import DISTRIBUTION


def _major(text):
    head = text.split(".", 1)[0]
    return int(head) if head.isdigit() else 0


def instrument(rt):
    try:
        installed = version(DISTRIBUTION)
    except PackageNotFoundError:
        return []
    previous = getattr(rt, "_mcp_state", None)
    if previous is not None and not previous.closed:
        return []
    state = State(rt, integration=Integration.MCP)
    rt._mcp_state = state
    module = _native if _major(installed) >= 2 else _patched
    return [*module.instrument(rt, state), state.close]
