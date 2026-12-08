import asyncio
import json

import pytest
from conftest import spans
from opentelemetry import trace as otel
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

import confident_trace as ct
from confident_trace._core.content import ContentPolicy
from confident_trace._core.spans import Operation


def test_nested_plain_otel_and_updates(telemetry):
    provider, exporter = telemetry

    @ct.span
    def tool(x):
        ct.update_trace(tags=["test"], metadata={"a": 1})
        return x + 1

    with ct.span("request", thread_id="session") as root:
        with provider.get_tracer("third_party").start_as_current_span("plain"):
            assert tool(2) == 3
        carrier = {}
        TraceContextTextMapPropagator().inject(carrier)
        assert TraceContextTextMapPropagator().extract(carrier)
    result = spans(exporter)
    assert len(result) == 3
    assert {s.context.trace_id for s in result} == {root.get_span_context().trace_id}
    row = result[-1]
    assert row.attributes["confident.trace.thread_id"] == "session"
    assert row.attributes["confident.trace.tags"] == ("test",)
    assert "confident.trace.input" not in result[0].attributes


@pytest.mark.asyncio
async def test_async_isolation(telemetry):
    _, exporter = telemetry

    @ct.span
    async def task(i):
        await asyncio.sleep(0)
        ct.update_trace(user_id=str(i))
        return i

    assert await asyncio.gather(task(1), task(2)) == [1, 2]
    result = spans(exporter)
    assert len({s.context.trace_id for s in result}) == 2
    assert {s.attributes["confident.trace.user_id"] for s in result} == {"1", "2"}


def test_generator_send_throw_close_and_context(telemetry):
    _, exporter = telemetry

    @ct.span
    def values():
        x = yield 1
        try:
            yield x
        except ValueError:
            yield 3
        return 9

    gen = values()
    assert next(gen) == 1
    assert not otel.get_current_span().get_span_context().is_valid
    assert gen.send(2) == 2
    assert gen.throw(ValueError()) == 3
    with pytest.raises(StopIteration) as done:
        next(gen)
    assert done.value.value == 9
    assert len(spans(exporter)) == 1
    gen = values()
    next(gen)
    gen.close()
    assert len(spans(exporter)) == 2


@pytest.mark.asyncio
async def test_async_generator_close(telemetry):
    _, exporter = telemetry

    @ct.span
    async def values():
        yield 1
        yield 2

    stream = values()
    assert await stream.__anext__() == 1
    assert not otel.get_current_span().get_span_context().is_valid
    await stream.aclose()
    assert len(spans(exporter)) == 1


def test_exception_identity_and_no_message_leak(telemetry):
    _, exporter = telemetry
    error = ValueError("secret")

    @ct.span
    def fail():
        raise error

    with pytest.raises(ValueError) as caught:
        fail()
    assert caught.value is error
    result = spans(exporter)[0]
    assert result.status.status_code == StatusCode.ERROR
    assert "secret" not in str(result.attributes)
    assert not result.events


def test_content_policy():
    class Hostile:
        def __repr__(self):
            raise AssertionError("must not execute")

    assert json.loads(ContentPolicy().encode(Hostile())) == "[unsupported]"

    class Text(str):
        def __str__(self):
            raise AssertionError("must not execute")

    assert json.loads(ContentPolicy().encode({Text("key"): Text("value")})) == {
        "key": "value"
    }
    cyclic = []
    cyclic.append(cyclic)
    assert len(ContentPolicy(max_bytes=128).encode(cyclic)) <= 128
    assert ContentPolicy(redact=lambda x: 1 / 0).encode("secret") is None
    assert ContentPolicy(enabled=False).encode("secret") is None


def test_content_policy_keeps_twelve_levels_of_nesting():
    def nest(levels, leaf="leaf"):
        value = leaf
        for _ in range(levels):
            value = [value]
        return value

    assert json.loads(ContentPolicy().encode(nest(12))) == nest(12)
    assert json.loads(ContentPolicy().encode(nest(13))) == nest(13, "[truncated]")


@pytest.mark.parametrize(
    ("environment", "explicit", "expected"),
    [
        (None, None, 12),
        ("4", None, 4),
        ("4", 20, 20),
        ("deep", None, 12),
        ("0", None, 12),
        ("65", None, 12),
    ],
)
def test_max_nesting_depth_resolves_explicit_then_environment(
    monkeypatch, environment, explicit, expected
):
    ct.shutdown()
    if environment is None:
        monkeypatch.delenv("CONFIDENT_MAX_NESTING_DEPTH", raising=False)
    else:
        monkeypatch.setenv("CONFIDENT_MAX_NESTING_DEPTH", environment)
    rt = ct.init(
        instrumentations=(),
        exporter=InMemorySpanExporter(),
        max_nesting_depth=explicit,
    )
    try:
        assert rt.policy.max_nesting_depth == expected
        kept = "leaf"
        for _ in range(expected):
            kept = [kept]
        assert json.loads(rt.policy.encode(kept)) == kept
        assert "[truncated]" in rt.policy.encode([kept])
    finally:
        ct.shutdown()


@pytest.mark.parametrize("value", [0, 65, True, 2.5, "4"])
def test_invalid_max_nesting_depth_disables_initialization(value):
    ct.shutdown()
    rt = ct.init(
        instrumentations=(), exporter=InMemorySpanExporter(), max_nesting_depth=value
    )
    assert not rt.active
    ct.shutdown()


def test_idempotence_and_shared_provider_ownership(telemetry):
    provider, exporter = telemetry
    assert ct.init().provider is provider
    ct.shutdown()
    # Our shutdown must not shut down the provider or other exporters.
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    other = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(other))
    with provider.get_tracer("other").start_as_current_span("still alive"):
        pass
    assert len(other.get_finished_spans()) == 1


def _global_provider(monkeypatch):
    """A stand-in for the process's set-once global provider."""
    ct.shutdown()
    holder = [otel.ProxyTracerProvider()]
    monkeypatch.setattr(otel, "get_tracer_provider", lambda: holder[0])
    monkeypatch.setattr(
        otel, "set_tracer_provider", lambda value: holder.__setitem__(0, value)
    )
    return holder


def test_global_provider_by_default(monkeypatch):
    from confident_trace.integrations._shared.lifecycle import use_global_provider

    holder = _global_provider(monkeypatch)
    rt = ct.init(exporter=InMemorySpanExporter(), instrumentations=())
    assert holder[0] is rt.provider
    # A framework integration never replaces the application's provider.
    application = TracerProvider()
    holder[0] = application
    assert use_global_provider(rt)
    assert holder[0] is application
    ct.shutdown()


def test_global_provider_can_be_left_to_the_application(monkeypatch):
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    from confident_trace.integrations._shared.lifecycle import use_global_provider

    holder = _global_provider(monkeypatch)
    exporter = InMemorySpanExporter()
    rt = ct.init(exporter=exporter, instrumentations=(), global_provider=False)
    # Unset, so the application can still install its own provider, and
    # frameworks that emit only on the global provider don't install ours.
    assert not use_global_provider(rt)
    assert isinstance(holder[0], otel.ProxyTracerProvider)
    with ct.span("step"):
        pass
    assert [s.name for s in spans(exporter)] == ["step"]
    # A library may install ours for frameworks its user asked it to trace.
    holder[0] = rt.provider
    assert use_global_provider(rt)
    ct.shutdown()
    # An application provider set beforehand is neither joined nor replaced.
    application_spans = InMemorySpanExporter()
    application = TracerProvider()
    application.add_span_processor(SimpleSpanProcessor(application_spans))
    holder[0] = application
    exporter = InMemorySpanExporter()
    rt = ct.init(exporter=exporter, instrumentations=(), global_provider=False)
    assert rt.provider is not application
    assert holder[0] is application
    assert not use_global_provider(rt)
    with ct.span("step"):
        pass
    assert [s.name for s in spans(exporter)] == ["step"]
    assert application_spans.get_finished_spans() == ()
    ct.shutdown()


def test_disabled_no_exporter_or_patching(monkeypatch):
    ct.shutdown()
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    result = ct.init(endpoint="bad", max_content_bytes=-1)
    assert not result.active

    @ct.span
    def f():
        return 1

    assert f() == 1


def test_configuration(monkeypatch):
    ct.shutdown()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318/base/")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://localhost:9999/specific"
    )
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "generic=one")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_HEADERS", "specific=two")
    monkeypatch.setenv("CONFIDENT_API_KEY", "test-key")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", "2")
    rt = ct.init(
        tracer_provider=TracerProvider(shutdown_on_exit=False), instrumentations=()
    )
    exporter = rt.processor.delegate.span_exporter
    assert exporter._endpoint == "https://otel.confident-ai.com/v1/traces"
    assert exporter._timeout == 2
    assert exporter._headers == {"specific": "two", "x-confident-api-key": "test-key"}
    ct.shutdown()


def test_thread_id_groups_traces_without_changing_parentage(telemetry):
    _, exporter = telemetry
    with ct.span("request", thread_id="s") as first:
        with ct.span("tool") as child:
            assert (
                child.get_span_context().trace_id == first.get_span_context().trace_id
            )
    with ct.span("request", thread_id="s") as second:
        pass
    result = spans(exporter)
    assert first.get_span_context().trace_id != second.get_span_context().trace_id
    roots = [s for s in result if s.parent is None]
    assert len(roots) == 2
    assert all(s.attributes["confident.trace.thread_id"] == "s" for s in roots)
    assert callable(ct.turn)


def test_resource_env_and_explicit_exporter_precedence(monkeypatch):
    ct.shutdown()
    from opentelemetry import trace as api
    from opentelemetry.exporter.otlp.proto.http import Compression

    holder = [api.ProxyTracerProvider()]
    monkeypatch.setattr(api, "get_tracer_provider", lambda: holder[0])
    monkeypatch.setattr(
        api, "set_tracer_provider", lambda value: holder.__setitem__(0, value)
    )
    monkeypatch.setenv(
        "OTEL_RESOURCE_ATTRIBUTES",
        "service.name=env-service,confident.trace.environment=staging",
    )
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318/base/")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", "gzip")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_CERTIFICATE", "/tmp/test-ca.pem")
    rt = ct.init(resource_attributes={"service.name": "explicit"}, instrumentations=())
    exporter = rt.processor.delegate.span_exporter
    assert rt.provider.resource.attributes["service.name"] == "explicit"
    assert rt.provider.resource.attributes["confident.trace.environment"] == "staging"
    assert exporter._endpoint == "https://otel.confident-ai.com/v1/traces"
    assert exporter._compression == Compression.Gzip
    assert exporter._certificate_file == "/tmp/test-ca.pem"
    ct.shutdown()
    rt = ct.init(
        endpoint="http://localhost:5555/exact",
        timeout=1,
        compression="none",
        instrumentations=(),
    )
    assert (
        rt.processor.delegate.span_exporter._endpoint == "http://localhost:5555/exact"
    )
    assert rt.processor.delegate.span_exporter._timeout == 1
    ct.shutdown()


def test_payloads_are_compressed_unless_opted_out(monkeypatch):
    ct.shutdown()
    from opentelemetry.exporter.otlp.proto.http import Compression

    for name in (
        "OTEL_EXPORTER_OTLP_COMPRESSION",
        "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION",
    ):
        monkeypatch.delenv(name, raising=False)

    def compression_of(**kwargs):
        ct.shutdown()
        rt = ct.init(instrumentations=(), **kwargs)
        value = rt.processor.delegate.span_exporter._compression
        ct.shutdown()
        return value

    assert compression_of() == Compression.Gzip
    assert compression_of(compression="none") == Compression.NoCompression
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_COMPRESSION", "none")
    assert compression_of() == Compression.NoCompression
    assert compression_of(compression="gzip") == Compression.Gzip
    # A misspelled environment value keeps the default rather than failing.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_COMPRESSION", "gzipp")
    assert compression_of() == Compression.Gzip


@pytest.mark.parametrize("value", [None, "TRUE", "1", "true"])
@pytest.mark.parametrize("explicit", [None, False, True])
def test_tls_verification_is_skipped_only_for_true(monkeypatch, value, explicit):
    import requests

    ct.shutdown()
    if value is None:
        monkeypatch.delenv("CONFIDENT_OTEL_TLS_SKIP_VERIFY", raising=False)
    else:
        monkeypatch.setenv("CONFIDENT_OTEL_TLS_SKIP_VERIFY", value)
    rt = ct.init(instrumentations=(), tls_skip_verify=explicit)
    expected = explicit if explicit is not None else value == "true"
    assert rt.tls_skip_verify is expected
    monkeypatch.setenv("CONFIDENT_OTEL_TLS_SKIP_VERIFY", str(not expected).lower())
    sessions = [
        rt.processor.delegate.span_exporter._session,
        rt.processor.delegate.factory("project-key")._session,
    ]
    ct.shutdown()
    sent = []
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, *args, **kwargs: sent.append(kwargs["verify"]),
    )
    for session in sessions:
        session.post("https://otel.confident-ai.com/v1/traces", verify=True)
    assert sent == [not expected] * 2
    assert sessions[0] is not sessions[1]


def test_redaction_and_capture_opt_out(telemetry):
    provider, _ = telemetry
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    ct.shutdown()
    exporter = InMemorySpanExporter()
    ct.init(
        tracer_provider=provider,
        exporter=exporter,
        instrumentations=(),
        redact=lambda _: "REDACTED",
    )

    @ct.span
    def app(secret):
        return secret

    assert app("secret") == "secret"
    result = spans(exporter)[0]
    assert "secret" not in str(result.attributes)
    assert "REDACTED" in result.attributes["confident.span.input"]
    ct.shutdown()
    exporter = InMemorySpanExporter()
    ct.init(
        tracer_provider=provider,
        exporter=exporter,
        instrumentations=(),
        capture_content=False,
    )
    app("secret")
    result = spans(exporter)[0]
    assert "confident.span.input" not in result.attributes
    assert "confident.span.output" not in result.attributes


def test_disabled_scopes_preserve_external_context(telemetry, monkeypatch):
    provider, _ = telemetry
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    with provider.get_tracer("external").start_as_current_span("parent") as parent:
        with ct.span("ignored", thread_id="ignored"):
            ct.update_trace(user_id="ignored")
            assert otel.get_current_span() is parent
        assert "confident.trace.user_id" not in parent.attributes


@pytest.mark.parametrize(
    "decorator",
    [ct.span(), ct.span(name="named"), ct.span("named"), ct.span(kind="tool")],
)
def test_configured_span_decorator(telemetry, decorator):
    _, exporter = telemetry

    @decorator
    def work(value):
        return value + 1

    assert work(2) == 3
    result = spans(exporter)
    assert len(result) == 1
    assert result[0].name in (
        "named",
        work.__qualname__,
        "execute_tool " + work.__qualname__,
    )
    assert not hasattr(ct, "trace")


def test_named_span_context_and_decorator_share_parent(telemetry):
    _, exporter = telemetry

    @ct.span(name="child", attributes={"custom": "value"})
    async def child():
        return 7

    async def run():
        with ct.span(name="parent") as parent:
            assert await child() == 7
            return parent.get_span_context()

    parent = asyncio.run(run())
    result = spans(exporter)
    assert result[0].parent == parent
    assert result[0].attributes["custom"] == "value"


def test_explicit_config_overrides_trace_and_generic_env(monkeypatch):
    ct.shutdown()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", "http/protobuf")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "generic=one")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS", "trace=two,x-confident-api-key=env-header"
    )
    monkeypatch.setenv("CONFIDENT_API_KEY", "env-key")
    rt = ct.init(
        tracer_provider=TracerProvider(shutdown_on_exit=False),
        instrumentations=(),
        endpoint="http://localhost:9999/custom",
        api_key="explicit-key",
        headers={"trace": "explicit-header"},
    )
    exporter = rt.processor.delegate.span_exporter
    assert exporter._endpoint == "http://localhost:9999/custom"
    assert exporter._headers == {
        "trace": "explicit-header",
        "x-confident-api-key": "explicit-key",
    }
    ct.shutdown()
    rt = ct.init(
        tracer_provider=TracerProvider(shutdown_on_exit=False),
        instrumentations=(),
        protocol="grpc",
        endpoint="http://localhost:4317",
    )
    assert rt.active
    assert rt.processor.delegate.span_exporter._endpoint == "localhost:4317"
    ct.shutdown()


def test_trace_metadata_respects_native_span_ownership(telemetry):
    provider, exporter = telemetry
    native_tracer = provider.get_tracer(
        "native-library", "42", schema_url="https://example.test/native-schema"
    )
    with native_tracer.start_as_current_span(
        "native", attributes={"gen_ai.conversation.id": "native-session"}
    ) as native_span:
        ct.update_trace(thread_id="confident-session", tags=["tag"])
        assert (
            native_span.attributes["confident.trace.thread_id"] == "confident-session"
        )
        assert native_span.attributes["gen_ai.conversation.id"] == "native-session"
        assert (
            native_span.instrumentation_scope.schema_url
            == "https://example.test/native-schema"
        )
    with native_tracer.start_as_current_span(
        "without-native-conversation"
    ) as native_span:
        ct.update_trace(thread_id="confident-session")
        assert "gen_ai.conversation.id" not in native_span.attributes
    with ct.span("owned", thread_id="owned-session") as owned:
        assert owned.attributes["gen_ai.conversation.id"] == "owned-session"
        assert owned.attributes["confident.trace.thread_id"] == "owned-session"


@pytest.mark.parametrize("remote", [False, True])
def test_parented_local_entry_does_not_rename_trace(telemetry, remote):
    from opentelemetry import context
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    parent = SpanContext(
        trace_id=123, span_id=456, is_remote=remote, trace_flags=TraceFlags(1)
    )
    token = context.attach(otel.set_span_in_context(NonRecordingSpan(parent)))
    try:
        with ct.span("process.worker", thread_id="conversation"):
            pass
        with ct.span("explicit.worker"):
            ct.update_trace(name="intentional-name")
    finally:
        context.detach(token)
    worker, explicit = spans(telemetry[1])
    assert worker.context.trace_id == parent.trace_id
    assert worker.parent.span_id == parent.span_id
    assert "confident.trace.name" not in worker.attributes
    assert worker.attributes["gen_ai.conversation.id"] == "conversation"
    assert explicit.attributes["confident.trace.name"] == "intentional-name"
    with ct.span("request"):
        pass
    assert spans(telemetry[1])[-1].attributes["confident.trace.name"] == "request"


def test_collection_scopes_and_evaluation_ids(telemetry):
    _, exporter = telemetry
    with ct.trace_context(
        metric_collection="trace-checks", test_case_id="case-1", turn_id="turn-1"
    ):
        with ct.span(
            "root", metric_collection="root-checks", capture_content=False
        ) as root:
            assert (
                root.attributes["confident.trace.metric_collection"] == "trace-checks"
            )
            with ct.trace_context(metric_collection="ignored"):
                with ct.span("child", metric_collection="child-checks"):
                    ct.update_span(metric_collection="updated-child")
                    ct.update_trace(metric_collection="updated-trace")
            assert (
                root.attributes["confident.trace.metric_collection"] == "updated-trace"
            )
    with ct.turn(
        "turn",
        thread_id="chat",
        metric_collection="turn-checks",
        test_case_id="case-2",
        turn_id="turn-2",
    ):
        pass
    result = {s.name: s.attributes for s in spans(exporter)}
    assert result["root"]["confident.span.metric_collection"] == "root-checks"
    assert result["root"]["confident.trace.test_case_id"] == "case-1"
    assert result["root"]["confident.trace.turn_id"] == "turn-1"
    assert result["child"]["confident.span.metric_collection"] == "updated-child"
    assert "confident.trace.metric_collection" not in result["child"]
    assert result["turn"]["confident.trace.metric_collection"] == "turn-checks"
    assert result["turn"]["confident.trace.test_case_id"] == "case-2"
    assert result["turn"]["confident.trace.turn_id"] == "turn-2"


def test_span_level_is_written_only_when_set(telemetry):
    _, exporter = telemetry

    @ct.span(name="wrapper", level="info")
    def wrapper():
        with ct.span("request"):
            ct.update_span(level="debug")
        with ct.span("step"):
            pass

    wrapper()
    result = {s.name: s.attributes for s in spans(exporter)}
    assert result["wrapper"]["confident.span.level"] == "info"
    assert result["request"]["confident.span.level"] == "debug"
    assert "confident.span.level" not in result["step"]


@pytest.mark.parametrize("level", ["warn", "INFO", 1])
def test_span_level_rejects_unknown_values(telemetry, level):
    with pytest.raises(ValueError):
        ct.span("step", level=level)
    with pytest.raises(ValueError):
        ct.update_span(level=level)


def test_span_reliability_fields_are_written_with_native_types(telemetry):
    _, exporter = telemetry
    with ct.span("retry", guardrail_blocked=False, retry_count=0):
        ct.update_span(guardrail_blocked=True, retry_count=2)
    with ct.span("untouched"):
        pass
    result = {s.name: s.attributes for s in spans(exporter)}
    assert result["retry"]["confident.span.guardrail_blocked"] is True
    assert result["retry"]["http.request.resend_count"] == 2
    assert "confident.span.guardrail_blocked" not in result["untouched"]
    assert "http.request.resend_count" not in result["untouched"]


def test_llm_fallback_and_structured_output_schema_are_written(telemetry):
    _, exporter = telemetry
    schema = {"type": "object", "properties": {"b": {}, "a": {}}}
    with ct.span("typed", type="llm", fallback=True):
        ct.update_span(structured_output_schema=schema)
    with ct.span("text", type="llm"):
        ct.update_span(structured_output_schema='{"type":"string"}', fallback=False)
    result = {s.name: s.attributes for s in spans(exporter)}
    assert result["typed"]["confident.llm.fallback"] is True
    assert result["typed"]["confident.llm.structured_output_schema"] == json.dumps(
        schema
    )
    assert result["text"]["confident.llm.fallback"] is False
    assert (
        result["text"]["confident.llm.structured_output_schema"] == '{"type":"string"}'
    )


def test_llm_only_reliability_fields_are_skipped_on_other_spans(
    telemetry, monkeypatch, caplog
):
    from confident_trace._core import spans as core_spans

    monkeypatch.setattr(core_spans, "_warned_llm_targets", set())
    _, exporter = telemetry
    with ct.span("tool", type="tool"):
        ct.update_span(
            fallback=True, structured_output_schema={"type": "object"}, retry_count=1
        )
    attrs = spans(exporter)[0].attributes
    assert "confident.llm.fallback" not in attrs
    assert "confident.llm.structured_output_schema" not in attrs
    assert attrs["http.request.resend_count"] == 1
    assert len([r for r in caplog.records if "skipped LLM fields" in r.message]) == 1


@pytest.mark.parametrize(
    "values,error",
    [
        ({"guardrail_blocked": 1}, TypeError),
        ({"guardrail_blocked": "true"}, TypeError),
        ({"retry_count": True}, ValueError),
        ({"retry_count": -1}, ValueError),
        ({"retry_count": 1.5}, ValueError),
        ({"fallback": 0}, TypeError),
        ({"structured_output_schema": 3}, TypeError),
        ({"structured_output_schema": {"bad": {1, 2}}}, TypeError),
    ],
)
def test_reliability_fields_reject_wrong_types(telemetry, values, error):
    with pytest.raises(error):
        ct.update_span(**values)
    with pytest.raises(error):
        ct.span("step", type="llm", **values)


def test_llm_only_reliability_fields_require_an_llm_span_scope(telemetry):
    with pytest.raises(ValueError):
        ct.span("step", fallback=True)


def test_http_status_code_is_recorded_only_for_integer_error_status(telemetry):
    _, exporter = telemetry

    class RateLimited(Exception):
        status_code = 429

    class Odd(Exception):
        status_code = "429"

    class Flagged(Exception):
        status_code = True

    for name, error in (
        ("limited", RateLimited("private")),
        ("odd", Odd("private")),
        ("flagged", Flagged("private")),
        ("plain", RuntimeError("private")),
    ):
        operation = Operation(name)
        operation.end(error)
    ok = Operation("ok")
    ok.end()
    result = {s.name: s.attributes for s in spans(exporter)}
    assert result["limited"]["http.response.status_code"] == 429
    assert result["limited"]["error.type"] == "RateLimited"
    for name in ("odd", "flagged", "plain", "ok"):
        assert "http.response.status_code" not in result[name]
    assert "private" not in str(result)


@pytest.mark.parametrize(
    "explicit,confident,otel,expected",
    [
        (None, None, None, "https://otel.confident-ai.com/v1/traces"),
        (
            None,
            "https://eu.otel.confident-ai.com/v1/traces",
            "https://otel.invalid/traces",
            "https://eu.otel.confident-ai.com/v1/traces",
        ),
        (
            "https://explicit.invalid/traces",
            "https://confident.invalid/traces",
            "https://otel.invalid/traces",
            "https://explicit.invalid/traces",
        ),
        (
            None,
            "",
            "https://otel.invalid/traces",
            "https://otel.confident-ai.com/v1/traces",
        ),
    ],
)
def test_confident_endpoint_precedence(
    monkeypatch, explicit, confident, otel, expected
):
    ct.shutdown()
    for name in (
        "CONFIDENT_OTEL_ENDPOINT",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_EXPORTER_OTLP_PROTOCOL",
        "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL",
    ):
        monkeypatch.delenv(name, raising=False)
    if confident is not None:
        monkeypatch.setenv("CONFIDENT_OTEL_ENDPOINT", confident)
    if otel is not None:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", otel)
    try:
        rt = ct.init(
            endpoint=explicit,
            tracer_provider=TracerProvider(shutdown_on_exit=False),
            instrumentations=(),
        )
        assert rt.processor.delegate.span_exporter._endpoint == expected
    finally:
        ct.shutdown()
