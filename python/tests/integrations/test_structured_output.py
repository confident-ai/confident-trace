import json
from importlib import import_module

import pytest
from conftest import enable
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import confident_trace as ct
from confident_trace._core.spans import Operation

KEY = "confident.llm.structured_output_schema"
SCHEMA = {
    "type": "object",
    "properties": {"b": {"type": "string"}, "a": {"type": "integer"}},
    "required": ["b"],
}
OPENAI = "confident_trace.integrations._shared.openai_extraction"
ANTHROPIC = "confident_trace.integrations.anthropic.extraction"
GOOGLE = "confident_trace.integrations.google_genai.extraction"
INSTRUMENTATION = {OPENAI: "openai", ANTHROPIC: "anthropic", GOOGLE: "google_genai"}


def requested(telemetry, module, kwargs, **options):
    if options:
        provider, _ = telemetry
        ct.shutdown()
        ct.init(
            tracer_provider=provider,
            exporter=InMemorySpanExporter(),
            instrumentations=(INSTRUMENTATION[module],),
            **options,
        )
    else:
        enable(telemetry, INSTRUMENTATION[module])
    operation = Operation("chat")
    try:
        import_module(module).request(operation, kwargs)
        return dict(operation.span.attributes)
    finally:
        operation.end()


class Answer:
    @classmethod
    def model_json_schema(cls):
        return SCHEMA


CASES = {
    "openai chat": (
        OPENAI,
        {
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": SCHEMA},
            }
        },
    ),
    "openai responses": (
        OPENAI,
        {
            "text": {
                "format": {"type": "json_schema", "name": "answer", "schema": SCHEMA}
            }
        },
    ),
    "openai model class": (OPENAI, {"response_format": Answer}),
    "anthropic": (
        ANTHROPIC,
        {"output_format": {"type": "json_schema", "schema": SCHEMA}},
    ),
    "google json schema": (
        GOOGLE,
        {
            "config": {
                "response_mime_type": "application/json",
                "response_json_schema": SCHEMA,
            }
        },
    ),
    "google dict schema": (GOOGLE, {"config": {"response_schema": SCHEMA}}),
    "google model class": (GOOGLE, {"config": {"response_schema": Answer}}),
}


@pytest.mark.parametrize("case", CASES)
def test_structured_output_schema_is_captured_for_each_request_shape(telemetry, case):
    module, kwargs = CASES[case]
    attrs = requested(telemetry, module, kwargs)
    assert attrs[KEY] == json.dumps(SCHEMA)
    assert list(json.loads(attrs[KEY])["properties"]) == ["b", "a"]


def test_google_pydantic_schema_instance_is_dumped_without_unset_fields(telemetry):
    types = pytest.importorskip("google.genai").types
    schema = types.Schema(type="OBJECT", properties={"a": types.Schema(type="STRING")})
    attrs = requested(telemetry, GOOGLE, {"config": {"response_schema": schema}})
    assert json.loads(attrs[KEY]) == {
        "type": "OBJECT",
        "properties": {"a": {"type": "STRING"}},
    }


@pytest.mark.parametrize(
    "module,kwargs",
    [
        (OPENAI, {"response_format": {"type": "json_object"}}),
        (OPENAI, {"response_format": {"type": "text"}}),
        (OPENAI, {"messages": []}),
        (ANTHROPIC, {"messages": []}),
        (GOOGLE, {"config": {"response_mime_type": "application/json"}}),
    ],
)
def test_structured_output_schema_is_absent_without_a_schema_request(
    telemetry, module, kwargs
):
    assert KEY not in requested(telemetry, module, kwargs)


@pytest.mark.parametrize("case", CASES)
def test_structured_output_schema_is_absent_when_content_capture_is_disabled(
    telemetry, case
):
    module, kwargs = CASES[case]
    assert KEY not in requested(telemetry, module, kwargs, capture_content=False)


@pytest.mark.parametrize("case", CASES)
def test_structured_output_schema_over_the_byte_limit_is_omitted_not_truncated(
    telemetry, case
):
    module, kwargs = CASES[case]
    limit = len(json.dumps(SCHEMA))
    assert KEY not in requested(telemetry, module, kwargs, max_content_bytes=limit - 1)
    assert requested(telemetry, module, kwargs, max_content_bytes=limit)[KEY] == (
        json.dumps(SCHEMA)
    )
