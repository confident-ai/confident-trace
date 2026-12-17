"""MCP SDK 2.x traces itself; label its spans and add content to server spans."""

from opentelemetry import trace

from ... import _attributes as confident
from ..._attributes import Integration
from ..._core.safety import safe
from ..._core.spans import content
from .._shared.execution import patch
from .._shared.lifecycle import use_global_provider
from ._constants import METHOD_NAME, RESOURCE_URI, SCOPE_NAME, SESSION_ID, TOOLS_CALL
from ._describe import jsonable, request_content


def _native_span(state, method):
    if not state.enabled():
        return None
    span = trace.get_current_span()
    scope = getattr(span, "instrumentation_scope", None)
    if scope is None or scope.name != SCOPE_NAME:
        return None
    attributes = getattr(span, "attributes", None) or {}
    return span if attributes.get(METHOD_NAME) == method else None


class ContentMiddleware:
    def __init__(self, state):
        self.state = state

    def _request(self, span, ctx):
        params = ctx.params if isinstance(ctx.params, dict) else {}
        session = safe(getattr, ctx, "session_id", None)
        if type(session) is str and session:
            span.set_attribute(SESSION_ID, session)
        uri = params.get("uri")
        if type(uri) is str and uri:
            span.set_attribute(RESOURCE_URI, uri)
        value = request_content(ctx.method, params)
        if value is not None:
            content(span, confident.SPAN_INPUT, value)

    async def __call__(self, ctx, call_next):
        span = safe(_native_span, self.state, safe(getattr, ctx, "method", None))
        if span is None:
            return await call_next(ctx)
        safe(self._request, span, ctx)
        result = await call_next(ctx)
        if ctx.method == TOOLS_CALL:
            safe(content, span, confident.SPAN_OUTPUT, safe(jsonable, result))
        return result


def _with_content(state):
    def wrapper(wrapped, instance, args, kwargs):
        result = wrapped(*args, **kwargs)
        middleware = getattr(instance, "middleware", None)
        if isinstance(middleware, list) and not any(
            isinstance(item, ContentMiddleware) for item in middleware
        ):
            middleware.append(ContentMiddleware(state))
        return result

    return wrapper


def instrument(rt, state):
    from mcp.server.lowlevel.server import Server

    use_global_provider(rt)
    rt.processor.integration_scopes[SCOPE_NAME] = Integration.MCP
    undo = []
    safe(patch, Server, "__init__", _with_content(state), undo)

    def unlabel():
        if rt.processor.integration_scopes.get(SCOPE_NAME) is Integration.MCP:
            del rt.processor.integration_scopes[SCOPE_NAME]

    return [*undo, unlabel]
