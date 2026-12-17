"""Span names, attributes and content shared by native and patched MCP spans."""

from ..._attributes import SPAN_TYPE
from ..._semconv import genai_v1_41_0 as ai
from ._constants import (
    JSONRPC_REQUEST_ID,
    METHOD_NAME,
    PROMPTS_GET,
    RESOURCE_METHODS,
    RESOURCE_URI,
    TOOLS_CALL,
)


def _text(value):
    return value if type(value) is str and value else None


def describe(method, params, request_id=None):
    params = params if isinstance(params, dict) else {}
    target = _text(params.get("name"))
    attributes = {
        METHOD_NAME: method,
        SPAN_TYPE: "tool" if method == TOOLS_CALL else "custom",
    }
    if request_id is not None:
        attributes[JSONRPC_REQUEST_ID] = str(request_id)
    if method == TOOLS_CALL:
        attributes[ai.GEN_AI_OPERATION_NAME] = ai.GEN_AI_OPERATION_NAME__EXECUTE_TOOL
        if target:
            attributes[ai.GEN_AI_TOOL_NAME] = target
    elif method == PROMPTS_GET and target:
        attributes[ai.GEN_AI_PROMPT_NAME] = target
    uri = _text(params.get("uri"))
    if method in RESOURCE_METHODS and uri:
        attributes[RESOURCE_URI] = uri
    return (f"{method} {target}" if target else method), attributes


def request_content(method, params):
    params = params if isinstance(params, dict) else {}
    if method == TOOLS_CALL:
        return params.get("arguments") or {}
    if method == PROMPTS_GET:
        return {"name": params.get("name"), "arguments": params.get("arguments") or {}}
    if method in RESOURCE_METHODS:
        return params.get("uri")
    return None


def jsonable(value):
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(by_alias=True, mode="json", exclude_none=True)
    return value


def is_tool_error(result):
    value = jsonable(result)
    return isinstance(value, dict) and value.get("isError") is True
