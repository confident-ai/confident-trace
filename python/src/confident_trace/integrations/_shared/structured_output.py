"""JSON-schema output requests, recorded only as complete, bounded schemas."""

import json

from ... import _attributes as confident
from ..._core import runtime as _runtime
from ..._core.safety import safe
from .extraction import get


def to_schema(value):
    """A JSON-schema dict from a dict, a pydantic model class or a pydantic instance."""
    if type(value) is dict:
        return value
    if isinstance(value, type):
        build = getattr(value, "model_json_schema", None)
        return build() if callable(build) else None
    dump = getattr(value, "model_dump", None)
    return dump(mode="json", exclude_none=True) if callable(dump) else None


def format_schema(fmt):
    """The schema of a `json_schema` response format, or of a model class."""
    if isinstance(fmt, type):
        return to_schema(fmt)
    if get(fmt, "type") == "json_schema":
        return to_schema(get(get(fmt, "json_schema", fmt), "schema"))
    return None


def _record(op, value):
    rt = _runtime.current()
    if not rt or not rt.policy.enabled:
        return
    schema = to_schema(value)
    if schema is None:
        return
    encoded = json.dumps(schema)
    if len(encoded.encode()) <= rt.policy.max_bytes:
        op.span.set_attribute(confident.LLM_STRUCTURED_OUTPUT_SCHEMA, encoded)


def record(op, value):
    safe(_record, op, value)
