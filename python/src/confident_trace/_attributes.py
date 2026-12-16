"""Confident-owned extensions and identifiers, independent of OTel semconv versions."""

from enum import Enum
from types import MappingProxyType
from typing import Final

SCOPE_NAME: Final = "confident_trace"
ATTRIBUTE_PREFIX: Final = "confident."
NATIVE_OBSERVER_CONTEXT_KEY: Final = "confident_trace.native_observer"
ENTRY_CONTEXT_KEY: Final = "confident_trace.entry"
PROVIDER_CALL_CONTEXT_KEY: Final = "confident_trace.provider_call"

TRACE_NAME: Final = "confident.trace.name"
TRACE_INPUT: Final = "confident.trace.input"
TRACE_OUTPUT: Final = "confident.trace.output"
TRACE_TAGS: Final = "confident.trace.tags"
TRACE_METADATA: Final = "confident.trace.metadata"
TRACE_ENVIRONMENT: Final = "confident.trace.environment"
TRACE_USER_ID: Final = "confident.trace.user_id"
TRACE_CUSTOMER_ID: Final = "confident.trace.customer_id"
TRACE_THREAD_ID: Final = "confident.trace.thread_id"
TRACE_TURN_ID: Final = "confident.trace.turn_id"
THREAD_ID: Final = "confident.trace.thread.id"
THREAD_TAGS: Final = "confident.trace.thread.tags"
THREAD_METADATA: Final = "confident.trace.thread.metadata"
USER_ID: Final = "confident.trace.user.id"
USER_NAME: Final = "confident.trace.user.name"
CUSTOMER_ID: Final = "confident.trace.customer.id"
CUSTOMER_NAME: Final = "confident.trace.customer.name"

GATEWAY_NAME: Final = "confident.gateway.name"

SPAN_INTEGRATION: Final = "confident.span.integration"


class Integration(str, Enum):
    """Canonical Cloud UI labels for SDK and framework integrations."""

    LANGCHAIN = "LangChain"
    LANGGRAPH = "LangGraph"
    CREWAI = "CrewAI"
    LLAMAINDEX = "LlamaIndex"
    OPENAI_AGENTS = "OpenAI Agents"
    LITELLM = "LiteLLM"
    PORTKEY = "Portkey"
    OPENAI = "OpenAI"
    ANTHROPIC = "Anthropic"
    PYDANTIC_AI = "PydanticAI"
    GOOGLE_ADK = "Google ADK"
    OPENROUTER = "OpenRouter"
    STRANDS = "Strands"
    OPENTELEMETRY = "OpenTelemetry"
    OPENINFERENCE = "OpenInference"
    AGENTCORE = "AgentCore"
    # Integrations without an existing Cloud icon label.
    GOOGLE_GENAI = "Google GenAI"
    BEDROCK = "Bedrock"
    CLAUDE_AGENT_SDK = "Claude Agent SDK"
    MICROSOFT_AGENT_FRAMEWORK = "Microsoft Agent Framework"
    AGNO = "Agno"
    SMOLAGENTS = "Smolagents"
    LIVEKIT = "LiveKit"
    PIPECAT = "Pipecat"
    MCP = "MCP"


SPAN_INPUT: Final = "confident.span.input"
SPAN_OUTPUT: Final = "confident.span.output"
SPAN_CONTENT_TRUNCATED: Final = "confident.span.content_truncated"

# Media named by markers in this span's content fields, keyed by marker id.
SPAN_ATTACHMENTS: Final = "confident.span.attachments"

# Public update_trace keyword names map explicitly to owned attributes.
TRACE_FIELDS = MappingProxyType(
    {
        "name": TRACE_NAME,
        "input": TRACE_INPUT,
        "output": TRACE_OUTPUT,
        "tags": TRACE_TAGS,
        "metadata": TRACE_METADATA,
        "environment": TRACE_ENVIRONMENT,
        "user_id": TRACE_USER_ID,
        "customer_id": TRACE_CUSTOMER_ID,
        "thread_id": TRACE_THREAD_ID,
        "turn_id": TRACE_TURN_ID,
    }
)

# Structured trace entities emit one dotted OTEL attribute per field.
TRACE_ENTITY_FIELDS = MappingProxyType(
    {
        "thread": MappingProxyType(
            {"id": THREAD_ID, "tags": THREAD_TAGS, "metadata": THREAD_METADATA}
        ),
        "customer": MappingProxyType({"id": CUSTOMER_ID, "name": CUSTOMER_NAME}),
        "user": MappingProxyType({"id": USER_ID, "name": USER_NAME}),
    }
)

# Shared manual tracing extensions.
SPAN_TYPE = "confident.span.type"
PROJECT_CONTEXT_KEY = "confident_trace.project"
SUPPRESS_CONTEXT_KEY = "confident_trace.suppressed"
LLM_COST_PER_INPUT_TOKEN = "confident.llm.cost_per_input_token"
LLM_COST_PER_OUTPUT_TOKEN = "confident.llm.cost_per_output_token"
LLM_FALLBACK = "confident.llm.fallback"
LLM_STRUCTURED_OUTPUT_SCHEMA = "confident.llm.structured_output_schema"
SPAN_GUARDRAIL_BLOCKED = "confident.span.guardrail_blocked"
HTTP_RESPONSE_STATUS_CODE = "http.response.status_code"
HTTP_REQUEST_RESEND_COUNT = "http.request.resend_count"
CONTENT_FIELDS = frozenset(
    (
        "input",
        "output",
        "metadata",
        "retrieval_context",
        "context",
        "expected_output",
        "tools_called",
        "expected_tools",
    )
)
SPAN_FIELDS = {key: f"confident.span.{key}" for key in CONTENT_FIELDS}
SPAN_FIELDS["metric_collection"] = "confident.span.metric_collection"
SPAN_FIELDS["level"] = "confident.span.level"
SPAN_FIELDS["guardrail_blocked"] = SPAN_GUARDRAIL_BLOCKED
SPAN_FIELDS["retry_count"] = HTTP_REQUEST_RESEND_COUNT
TRACE_FIELDS = MappingProxyType(
    {
        **TRACE_FIELDS,
        **{key: f"confident.trace.{key}" for key in CONTENT_FIELDS},
        "test_case_id": "confident.trace.test_case_id",
        "metric_collection": "confident.trace.metric_collection",
    }
)

TRACE_CONTEXT_KEY: Final = "confident_trace.trace_context"
DEFER_TRACE_CONTEXT_KEY: Final = "confident_trace.defer_trace_context"
