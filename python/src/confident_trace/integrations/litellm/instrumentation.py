"""Instrument the native litellm SDK using its OpenAI-compatible payloads."""

import inspect

from opentelemetry.trace import StatusCode

from ..._attributes import HTTP_REQUEST_RESEND_COUNT, SPAN_TYPE, Integration
from ..._core.safety import safe
from ..._semconv import genai_v1_41_0 as ai
from .._shared.extraction import get
from .._shared.lifecycle import begin_call, finish_call, streamed, wrapper
from .._shared.openai_extraction import request
from .._shared.openai_extraction import response as extract_response
from .._shared.openai_streaming import Accumulator as OpenAIAccumulator
from .._shared.patching import install_targets
from .._shared.streams import AsyncStream, Stream

TARGETS = [
    ("litellm", None, "completion"),
    ("litellm", None, "acompletion"),
    ("litellm", "Router", "completion"),
    ("litellm", "Router", "acompletion"),
]
ATTEMPTED_RETRIES_HEADER = "x-litellm-attempted-retries"


def begin(params, instance=None):
    op = begin_call(
        "chat",
        "litellm",
        params.get("model"),
        params,
        instance,
        lambda _: {ai.GEN_AI_PROVIDER_NAME: "litellm", SPAN_TYPE: "llm"},
        request,
        integration=Integration.LITELLM,
    )
    op.streamed = params.get("stream") is True
    return op


def retry_count(op, retries):
    if type(retries) is int and retries > 0:
        safe(op.span.set_attribute, HTTP_REQUEST_RESEND_COUNT, retries)


def attempted_retries(value):
    try:
        private = object.__getattribute__(value, "__pydantic_private__")
    except AttributeError:
        return None
    hidden = private.get("_hidden_params") if type(private) is dict else None
    return get(get(hidden, "additional_headers"), ATTEMPTED_RETRIES_HEADER)


def failure(op, error):
    # Streamed successes carry no count, so recording only their failures would
    # skew the retry success rate. The router sets max_retries only beside the
    # retries it actually made; num_retries alone is the configured limit.
    if not op.streamed and type(get(error, "max_retries")) is int:
        retry_count(op, get(error, "num_retries"))


def response(op, value):
    if get(value, "error"):
        op.span.set_status(StatusCode.ERROR)
    retry_count(op, attempted_retries(value))
    extract_response(op, value)


class Accumulator(OpenAIAccumulator):
    def __call__(self, op, chunk):
        if get(chunk, "error"):
            op.span.set_status(StatusCode.ERROR)
        super().__call__(op, chunk)


def finish(op, value, asynchronous=False):
    # LiteLLM exposes both protocols; follow the calling API.
    if asynchronous and hasattr(value, "__anext__"):
        return AsyncStream(value, operation=op, consume=streamed(Accumulator()))
    if hasattr(value, "__next__"):
        return Stream(value, operation=op, consume=streamed(Accumulator()))
    return finish_call(op, value, response, Accumulator)


def instrument(runtime):
    def factory(original, method):
        asynchronous = method in (
            "acompletion",
            "send_async",
        ) or inspect.iscoroutinefunction(inspect.unwrap(original))
        return wrapper(
            begin,
            lambda op, value: finish(op, value, asynchronous),
            asynchronous=asynchronous,
            positional=("model", "messages"),
            failure=failure,
        )

    return install_targets(TARGETS, factory)
