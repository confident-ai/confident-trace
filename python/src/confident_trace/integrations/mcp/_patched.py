"""MCP SDK 1.x has no telemetry; trace requests and carry context in `_meta`."""

import weakref
from typing import get_args

from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from ..._core.safety import safe
from ..._semconv import genai_v1_41_0 as ai
from .._shared.execution import Execution, patch
from ._constants import NON_ERROR_CODES, RPC_STATUS_CODE, TOOL_ERROR, TOOLS_CALL
from ._describe import describe, is_tool_error, jsonable, request_content

_RESPONDERS = weakref.WeakKeyDictionary()


def _start(state, method, params, request_id, kind, parent=None):
    name, attributes = describe(method, params, request_id)
    op = Execution(
        state,
        name,
        attributes=attributes,
        integration=state.integration,
        kind=kind,
        parent=parent,
    )
    with state.lock:
        state.operations.add(op)
    value = request_content(method, params)
    if value is not None:
        safe(op.input, value)
    return op


def _rpc_error(op, code, message):
    if not op.span.is_recording():
        return
    label = str(code)
    op.span.set_attribute(RPC_STATUS_CODE, label)
    op.span.set_attribute(ai.ERROR_TYPE, label)
    if code not in NON_ERROR_CODES:
        op.span.set_status(Status(StatusCode.ERROR, message or label))


def _result(op, method, result):
    if method != TOOLS_CALL:
        return
    if is_tool_error(result):
        op.failure(TOOL_ERROR)
    op.output(jsonable(result))


def _params_type(root):
    field = type(root).model_fields.get("params")
    annotation = getattr(field, "annotation", None)
    for candidate in (annotation, *get_args(annotation)):
        if isinstance(candidate, type) and "meta" in getattr(
            candidate, "model_fields", {}
        ):
            return candidate
    return None


def _with_trace_context(request):
    carrier = {}
    propagate.inject(carrier)
    if not carrier:
        return request
    root = request.root
    params = getattr(root, "params", None)
    params_type = type(params) if params is not None else _params_type(root)
    if params_type is None:
        return request
    data = (
        params.model_dump(by_alias=True, exclude_none=True)
        if params is not None
        else {}
    )
    data["_meta"] = {**(data.get("_meta") or {}), **carrier}
    updated = root.model_copy(update={"params": params_type.model_validate(data)})
    return type(request)(updated)


def _client_wrapper(state):
    async def wrapper(wrapped, instance, args, kwargs):
        request = args[0] if args else kwargs.get("request")
        root = getattr(request, "root", None)
        method = getattr(root, "method", None)
        if not state.enabled() or type(method) is not str:
            return await wrapped(*args, **kwargs)
        from mcp.shared.exceptions import McpError

        params = safe(jsonable, getattr(root, "params", None))
        request_id = getattr(instance, "_request_id", None)
        op = safe(_start, state, method, params, request_id, SpanKind.CLIENT)
        if op is None:
            return await wrapped(*args, **kwargs)
        try:
            with op.active():
                traced = safe(_with_trace_context, request) or request
                if args:
                    args = (traced, *args[1:])
                else:
                    kwargs = {**kwargs, "request": traced}
                result = await wrapped(*args, **kwargs)
        except McpError as error:
            safe(_rpc_error, op, error.error.code, error.error.message)
            op.end()
            raise
        except BaseException as error:
            op.end(error)
            raise
        safe(_result, op, method, result)
        op.end()
        return result

    return wrapper


def _extracted(params):
    meta = params.get("_meta") if isinstance(params, dict) else None
    if not isinstance(meta, dict) or not meta:
        return None
    ctx = propagate.extract(meta)
    if not trace.get_current_span(ctx).get_span_context().is_valid:
        return None
    return ctx


def _server_wrapper(state):
    async def wrapper(wrapped, instance, args, kwargs):
        message = args[0] if args else kwargs.get("message")
        request = args[1] if len(args) > 1 else kwargs.get("req")
        method = getattr(request, "method", None)
        if not state.enabled() or type(method) is not str:
            return await wrapped(*args, **kwargs)
        params = safe(jsonable, getattr(request, "params", None))
        op = safe(
            _start,
            state,
            method,
            params,
            getattr(message, "request_id", None),
            SpanKind.SERVER,
            safe(_extracted, params),
        )
        if op is None:
            return await wrapped(*args, **kwargs)
        safe(_RESPONDERS.__setitem__, message, (op, method))
        try:
            with op.active():
                return await wrapped(*args, **kwargs)
        except BaseException as error:
            op.end(error)
            raise
        finally:
            safe(_RESPONDERS.pop, message, None)
            op.end()

    return wrapper


def _respond(op, method, response):
    from mcp.types import ErrorData

    if isinstance(response, ErrorData):
        _rpc_error(op, response.code, response.message)
        return
    _result(op, method, getattr(response, "root", response))


def _respond_wrapper():
    async def wrapper(wrapped, instance, args, kwargs):
        pending = safe(_RESPONDERS.get, instance)
        if pending is not None:
            response = args[0] if args else kwargs.get("response")
            safe(_respond, *pending, response)
        return await wrapped(*args, **kwargs)

    return wrapper


def instrument(rt, state):
    from mcp.client.session import ClientSession
    from mcp.server.lowlevel.server import Server
    from mcp.shared.session import RequestResponder

    undo = []
    safe(patch, ClientSession, "send_request", _client_wrapper(state), undo)
    safe(patch, Server, "_handle_request", _server_wrapper(state), undo)
    safe(patch, RequestResponder, "respond", _respond_wrapper(), undo)
    return undo
