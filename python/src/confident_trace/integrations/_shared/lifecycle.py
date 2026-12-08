"""Shared call lifecycle, independent of SDK names or payload formats."""

from time import time_ns

from opentelemetry import context, trace
from opentelemetry.trace import SpanKind

from ... import _attributes as confident
from ..._core import runtime as _runtime
from ..._core.safety import safe
from ..._core.spans import Operation
from ..._semconv import genai_v1_41_0 as ai
from ..._semconv import native as native_ai
from .streams import AsyncStream, Stream

_SUPPRESS = context.create_key(confident.PROVIDER_CALL_CONTEXT_KEY)
_NATIVE_INFERENCE_SCOPES = {}


def register_native_inference(
    scope_name,
    *,
    attribute=native_ai.OPERATION_NAME,
    values=native_ai.INFERENCE_OPERATIONS,
    span_names=(),
):
    """Recognize a verified native inference scope without patching its SDK."""
    key = scope_name
    if key in _NATIVE_INFERENCE_SCOPES:
        return []
    owner = (object(), attribute, frozenset(values), frozenset(span_names))
    _NATIVE_INFERENCE_SCOPES[key] = owner

    def remove():
        if _NATIVE_INFERENCE_SCOPES.get(key) is owner:
            del _NATIVE_INFERENCE_SCOPES[key]

    return [remove]


def use_global_provider(rt):
    """Frameworks with native telemetry create their spans on the global
    provider. Install ours there unless the application has set one.

    Returns whether native spans reach us. With `init(global_provider=False)`
    the global provider is left alone, so they do only if a library installed
    ours there itself; callers shouldn't turn a framework's telemetry on just to
    send it to the application's pipeline.
    """
    if not getattr(rt, "global_provider", True):
        return trace.get_tracer_provider() is rt.provider
    if isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        trace.set_tracer_provider(rt.provider)
    return True


def same_provider(span, rt):
    processor = getattr(rt, "processor", None)
    router = getattr(processor, "delegate", None)
    return router is not None and router.owns_span(span)


def native_inference_active(rt):
    if not _NATIVE_INFERENCE_SCOPES:
        return False
    current = trace.get_current_span()
    if not same_provider(current, rt):
        return False
    scope = getattr(current, "instrumentation_scope", None)
    registration = _NATIVE_INFERENCE_SCOPES.get(scope.name) if scope else None
    if registration is None:
        return False
    _, attribute, values, span_names = registration
    if getattr(current, "name", None) in span_names:
        return True
    return (getattr(current, "attributes", None) or {}).get(attribute) in values


def begin_call(
    operation,
    fallback_provider,
    model,
    params,
    instance,
    connection,
    request,
    *,
    integration: confident.Integration,
    start_time=None,
):
    from .gateways import gateway_name, matches_endpoint

    rt = _runtime.current()
    gateway = None
    if rt and integration == confident.Integration.OPENAI:
        gateway = gateway_name(
            instance,
            rt.litellm_proxy_urls,
            rt.openrouter_proxy_urls,
            rt.portkey_proxy_urls,
            rt.bifrost_proxy_urls,
            rt.truefoundry_proxy_urls,
        )
    elif rt and integration == confident.Integration.ANTHROPIC:
        if matches_endpoint(instance, rt.bifrost_proxy_urls):
            gateway = "bifrost"
        elif matches_endpoint(instance, rt.truefoundry_proxy_urls):
            gateway = "truefoundry"
    model_name = model if type(model) is str else "unknown"
    attrs = {
        ai.GEN_AI_OPERATION_NAME: operation,
        **(safe(connection, instance) or {ai.GEN_AI_PROVIDER_NAME: fallback_provider}),
    }
    if gateway:
        attrs[confident.GATEWAY_NAME] = gateway
        attrs[ai.GEN_AI_PROVIDER_NAME] = gateway
    if type(model) is str:
        attrs[ai.GEN_AI_REQUEST_MODEL] = model
    op = Operation(
        f"{operation} {model_name}",
        kind=SpanKind.CLIENT,
        attributes=attrs,
        integration=integration,
        start_time=start_time,
    )
    op.ctx = context.set_value(_SUPPRESS, True, op.ctx)
    safe(request, op, params)
    return op


def first_chunk(op):
    """Mark a model call as streamed and record its time to first chunk, in seconds."""
    span = op.span
    if op.ended or not span.is_recording():
        return
    safe(span.set_attribute, ai.GEN_AI_REQUEST_STREAM, True)
    # The span starts when the request is issued.
    started = getattr(span, "start_time", None)
    if type(started) is int:
        elapsed = max(0, time_ns() - started) / 1e9
        safe(span.set_attribute, ai.GEN_AI_RESPONSE_TIME_TO_FIRST_CHUNK, elapsed)


def streamed(consume):
    """Run first_chunk on a stream's first chunk, then consume every chunk as usual.

    It waits for the first chunk rather than the stream's creation: a deferred Google
    operation only resolves its span once the first chunk proves it is ours.
    """
    pending = True

    def call(op, chunk):
        nonlocal pending
        if pending:
            pending = False
            first_chunk(op)
        return consume(op, chunk)

    return call


def finish_call(
    op,
    value,
    response,
    accumulator,
    stream_class=Stream,
    async_stream_class=AsyncStream,
):
    try:
        if hasattr(value, "__anext__"):
            return async_stream_class(
                value, operation=op, consume=streamed(accumulator())
            )
        if hasattr(value, "__next__"):
            return stream_class(value, operation=op, consume=streamed(accumulator()))
        safe(response, op, value)
    except Exception:
        pass
    op.end()
    return value


def wrapper(
    begin,
    finish,
    *,
    asynchronous=False,
    manager=None,
    positional=(),
    stand_down_when=None,
    failure=None,
):
    def fail(op, error):
        if failure is not None:
            safe(failure, op, error)
        op.end(error)

    def bypass():
        rt = _runtime.current()
        return (
            not rt
            or not rt.active
            or _runtime.disabled()
            or context.get_value(_SUPPRESS)
            or native_inference_active(rt)
            or (stand_down_when is not None and bool(safe(stand_down_when, rt)))
        )

    if asynchronous:

        async def call(wrapped, instance, args, kwargs):
            if bypass():
                return await wrapped(*args, **kwargs)
            op = begin({**dict(zip(positional, args)), **kwargs}, instance)
            try:
                with op.active():
                    result = await wrapped(*args, **kwargs)
                return finish(op, result)
            except BaseException as error:
                fail(op, error)
                raise

        return call

    def call(wrapped, instance, args, kwargs):
        if bypass():
            return wrapped(*args, **kwargs)
        if manager:
            return manager(wrapped(*args, **kwargs), kwargs, instance)
        op = begin({**dict(zip(positional, args)), **kwargs}, instance)
        try:
            with op.active():
                result = wrapped(*args, **kwargs)
            return finish(op, result)
        except BaseException as error:
            fail(op, error)
            raise

    return call
