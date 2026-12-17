# Changelog

## Unreleased — MCP clients and servers

- Python and TypeScript: trace Model Context Protocol clients and servers as the
  `mcp` integration, on by default. Each request is a span labelled `MCP` with the
  OpenTelemetry MCP attributes (`mcp.method.name`, `jsonrpc.request.id`,
  `mcp.session.id`, `mcp.resource.uri`, `gen_ai.tool.name`, `gen_ai.prompt.name`);
  `tools/call` spans are tool spans and other methods are custom spans. Spans that
  carry `mcp.*` attributes are exported as AI spans.
- MCP SDKs that trace themselves (Python `mcp` 2.x, TypeScript
  `@modelcontextprotocol/client` and `/server` 2.x) keep their own spans; Confident
  labels them and adds tool, prompt and resource content on the server. In
  TypeScript their opt-in `openTelemetry` option is turned on unless the
  application set it.
- Older SDKs without telemetry (Python `mcp` 1.x, TypeScript
  `@modelcontextprotocol/sdk` 1.x) are wrapped instead, and the client passes W3C
  trace context in `params._meta` so server spans join the caller's trace.
- TypeScript: the MCP SDKs are not peer dependencies, so npm installs succeed
  beside any `@modelcontextprotocol/*` version. Versions outside the supported
  ranges are skipped with a warning at startup.

## Unreleased — Reliability and structured output fields

- Python and TypeScript: a provider call that fails records the error's HTTP status
  as `http.response.status_code`. TypeScript now sets `error.type` to the
  provider's error class (`RateLimitError`, say) instead of `provider_error`, as
  Python already did, so rate limits, server errors and timeouts can be told apart.
- Python and TypeScript: a request that asks for JSON-schema output records the
  schema as `confident.llm.structured_output_schema` while content capture is on.
- Python: a Bedrock call with a guardrail records `confident.span.guardrail_blocked`,
  `true` when the guardrail intervened.
- Python: Bedrock calls record Botocore's retry count as `http.request.resend_count`,
  and a failed call records its HTTP status from the error's response metadata.
  Non-streamed LiteLLM Router calls record the router's retry count, both when the
  call succeeds and when its retries run out.
- Python and TypeScript: `update_span` / `updateSpan` accept `retry_count` /
  `retryCount` (exported as `http.request.resend_count`) and `guardrail_blocked` /
  `guardrailBlocked` on any span, and `fallback` and `structured_output_schema` /
  `structuredOutputSchema` on LLM spans.

## Unreleased — Span levels

- Python and TypeScript: spans accept a `level` of `debug` or `info`, exported as
  `confident.span.level`. Confident keeps leveled spans in the trace but leaves
  them out of evaluation, so framework spans (an HTTP handler, say) and
  application wrappers with no AI data no longer crowd evaluation context.
  Spans without a level are unchanged.

## Unreleased — Infrastructure spans without AI descendants are no longer exported

- Python and TypeScript: an ended non-AI span (an HTTP request, say) held while
  one of its children was still open used to be exported on `flush()`,
  `shutdown()` or when the 1,024-span / 16 MiB buffer filled, even if no AI span
  ever appeared under it. Long-running servers sent such spans as traces of their
  own (health checks, for example), which then ran classifiers. Now flush leaves
  them held, shutdown drops them, and a full buffer drops the oldest; they still
  export with their AI descendants as before. A descendant that qualifies after
  its ancestor was dropped from a full buffer exports without that ancestor.

## Unreleased — Google ADK for TypeScript

- TypeScript: support Google ADK (`@google/adk` >=2.5.0 <3) as the `google-adk`
  automatic integration. ADK's native spans are labelled `Google ADK`, the Google
  GenAI span inside ADK's model call is skipped so the call is recorded once, and
  model and tool IO is put on ADK's spans the same way as in Python (below).

## Unreleased — Google ADK IO on spans with ADK 2.14

- Python: Google ADK 2.14 switched its default to the semconv-aligned telemetry
  schema, which leaves model and tool input/output off spans unless
  `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` names a span mode, so LLM
  and tool spans arrived without IO. `init()` now sets it to `SPAN_ONLY` when
  `capture_content` is on, ADK's spans reach Confident, and the application has
  set neither it nor `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`; `shutdown()`
  removes it. The variable is process-wide, so other OpenTelemetry GenAI
  instrumentations that read it record content on their spans too.

## Unreleased — Thinking on model spans

- Capture the model's readable thinking as `reasoning` parts in
  `gen_ai.output.messages` (and input messages that replay it), ahead of the
  answer, plain and streamed: Anthropic `thinking` blocks, Google thought parts,
  Bedrock `reasoningContent`, OpenAI Responses reasoning summaries and the
  `reasoning_content`/`reasoning` fields OpenAI-compatible gateways return.
  Covers the provider integrations (including LiteLLM, OpenRouter and Portkey),
  LangChain in both languages, and the OpenAI Agents SDK and AI SDK
  (TypeScript). Anthropic thinking and Bedrock reasoning were dropped before,
  and Google thoughts were recorded as answer text. Redacted and encrypted
  thinking is still omitted.
- Record Anthropic's `usage.output_tokens_details.thinking_tokens` as
  `gen_ai.usage.reasoning.output_tokens` (Python and TypeScript).
- OpenAI Responses reasoning items without a summary no longer add an empty
  user message to TypeScript output messages.
  
## Unreleased — Leaving the global provider to the application

- Accept `global_provider=False` in `init()` (Python) and `globalProvider: false`
  (TypeScript), for libraries that start tracing on their users' behalf. `init()`
  then leaves the global provider to the application: ours stays private, so the
  application can still set one later (OpenTelemetry keeps the first one set), and
  an existing one isn't joined. This package's spans are recorded on
  `runtime.provider`; other OTel spans are not. The default is unchanged.
  - Python: the Google ADK, Microsoft Agent Framework, Pipecat, Pydantic AI and
    Strands integrations don't install ours as the global provider, and Pydantic
    AI, Microsoft Agent Framework and Pipecat don't turn their native telemetry
    on, since it would only reach the application's pipeline. A library that
    installs `runtime.provider` as the global provider itself gets both.
  - TypeScript: the propagator stays private too, `init()` stays active beside a
    provider the application already registered instead of turning tracing off,
    and `shutdown()` leaves the context manager enabled. This package's spans now
    always come from its own provider, which `runtime.provider` exposes for a
    library's own spans, as in Python.

## Unreleased — Streaming and token breakdowns on model spans (TypeScript)

- Mark streamed model calls with `gen_ai.request.stream` and record
  `gen_ai.response.time_to_first_chunk` (seconds) for OpenAI, Anthropic, Google
  GenAI, OpenRouter, Portkey, LangChain/LangGraph, Mastra and AI SDK spans. AI
  SDK first-chunk timings (`gen_ai.client.operation.time_to_first_chunk`,
  legacy `ai.response.msToFirstChunk` in milliseconds) are converted to this key.
- Record cache-read, cache-creation and reasoning token counts
  (`gen_ai.usage.cache_read.input_tokens`,
  `gen_ai.usage.cache_creation.input_tokens`,
  `gen_ai.usage.reasoning.output_tokens`) for the provider integrations,
  LangChain, OpenAI Agents SDK, Mastra and the AI SDK.
- Record `gen_ai.request.top_k` and `gen_ai.output.type` for provider calls, and
  top_k from Mastra and the AI SDK, which the AI SDK tracer used to drop. Record
  LangChain temperature, max tokens, top_p and top_k, and OpenAI Agents SDK
  temperature, top_p and max output tokens.
- Count Anthropic cache-read and cache-write tokens in `gen_ai.usage.input_tokens`
  and Google thinking tokens in `gen_ai.usage.output_tokens`, as the conventions
  and the Python SDK do. Both totals were previously too low.

## Unreleased — Streaming and token breakdowns on model spans

- Mark streamed model calls with `gen_ai.request.stream` and record
  `gen_ai.response.time_to_first_chunk` (seconds from the request to the first
  chunk) for OpenAI, Anthropic, Google GenAI, Bedrock ConverseStream, LiteLLM,
  OpenRouter, Portkey and LangChain (Python).
- Record cache-read, cache-creation and reasoning token counts as
  `gen_ai.usage.cache_read.input_tokens`,
  `gen_ai.usage.cache_creation.input_tokens` and
  `gen_ai.usage.reasoning.output_tokens` when the provider reports them, still
  included in the input/output totals (Python).
- Record LangChain chat model temperature, max tokens, top_p and top_k from
  `ls_*` metadata and invocation parameters (Python).

## Unreleased — GenAI semantic conventions 1.41.0

- Pin GenAI semantic conventions to **1.41.0** (upstream tag `v1.41.0`, commit
  `e018fe6f91862f5ed63c082f87697cddac596784`) in Python and TypeScript. Package
  spans now declare the `https://opentelemetry.io/schemas/1.41.0` schema URL. No
  emitted attribute changes name, type or meaning, and the 1.37.0 snapshot is kept
  unchanged.
- The 1.41.0 snapshot catalogs `gen_ai.request.stream`,
  `gen_ai.response.time_to_first_chunk`, `gen_ai.usage.cache_read.input_tokens`,
  `gen_ai.usage.cache_creation.input_tokens` and
  `gen_ai.usage.reasoning.output_tokens`. Integrations do not emit them yet.
- Bind the next Python release to the new registry in
  `spec/releases/python-0.1.13.json`. It also carries the LiveKit and Pipecat
  compatibility entries that had been edited only into the generated
  `python/docs/compatibility.md`, so regenerating that page keeps them.

## Unreleased — Voice simulation test cases

- Link a Pipecat call's trace to the test case named by
  `confident_test_case_id` in the bot's start request body (Python).

## Unreleased — OpenAI tool results

- Keep tool calls and their results in an OpenAI Responses input (TypeScript):
  a `function_call_output` item became an empty user message, and now records
  as a `tool` message with a `tool_call_response` part, as in Python.
- Record an OpenAI Agents SDK response's `instructions` as
  `gen_ai.system_instructions` (TypeScript).
- Record the arguments OpenAI Agents SDK function spans and LangChain tools pass
  as JSON text as the object they encode, as Python does (TypeScript).
- Name a Mastra tool span's `gen_ai.tool.name` by its tool instead of the
  span's `tool: '<name>'` title (TypeScript).

## Unreleased — AI SDK span updates

- Keep `updateSpan(...)` and `updateTrace(...)` writes made inside AI SDK work
  (TypeScript): the AI SDK span wrapper dropped every attribute it didn't map,
  including the `confident.*` ones these write.

## Unreleased — Extra span processors

- Accept `spanProcessors` in `init()` (TypeScript): they run after the
  package's exporting processor on the provider `init()` owns, see every span,
  and are shut down with the runtime. JavaScript OTel SDK 2.x can't add a
  processor once a provider exists, so this is how a library observes the spans
  of the package-owned runtime.

## Unreleased — LangChain retrievers

- Mark LangChain retriever runs as retriever spans (Python) with
  `confident.span.type`, so a retriever is no longer indistinguishable from a
  chain. GenAI semantic conventions 1.37.0 have no retrieval operation.

## Unreleased — String subclasses

- Capture string subclasses as text instead of `"[unsupported]"` (Python), in
  content values and dictionary keys. This covers string enums and the
  `TextAccessor` that LangChain 1.x chains ending in `StrOutputParser` return,
  so those chains record their output.

## Unreleased: Pipecat call recordings

- Upload the call audio a pipeline's `AudioBufferProcessor` records (Python):
  encoded to Ogg/Opus as it arrives and uploaded to the call's trace when the
  pipeline ends, before the final flush, for the call and per-turn players.
  Skipped when recording never started, with `capture_content=False`, for
  untraced pipelines, over 18 MB, or at a sample rate Opus can't encode. The call
  recording upload is now shared with LiveKit.

## Unreleased — Pipecat transcripts

- Document the Pipecat call transcript Confident AI now builds from `stt` and
  `tts` spans: trace input and output, per-turn messages with latency and
  interruptions, and thread evaluations held until the call ends.

## Unreleased — Pipecat

- Trace Pipecat pipelines (Python): `init()` turns on Pipecat's tracing for every
  `PipelineWorker` unless it passes `enable_tracing=False` or `"pipecat"` is
  left out of `instrumentations`. Each call is one trace of conversation, turn,
  STT, LLM and TTS spans labelled `Pipecat`, with the model call counted once
  and a bounded flush when the pipeline finishes. `capture_content=False` and
  `redact` also apply to the conversation content Pipecat writes on its spans.

## Unreleased — Agent skills moved

- Move the `confident-tracing` and `confident-otel` skills, and the Claude Code,
  Cursor, and Codex plugin manifests, to
  [`confident-ai/confident-skills`](https://github.com/confident-ai/confident-skills).
  Replace `/plugin install confident-trace@confident-trace-plugins` with
  `/plugin install confident-trace@confident-skills`, and
  `npx skills add confident-ai/confident-trace` with
  `npx skills add confident-ai/confident-skills`.

## Unreleased — LiveKit call recordings

- Upload LiveKit's own call recording when a recorded call ends (Python and
  TypeScript), so the thread can play the call and each turn. Unrecorded calls
  and `capture_content=False` / `captureContent: false` or
  `LIVEKIT_TELEMETRY_ALLOW_PII=0` skip the upload, and recordings over 18 MB
  are skipped with a warning.

## Unreleased — TypeScript automatic instrumentation

- Add `confident-trace/register` for Node preload instrumentation of all eight
  existing integrations. Keep `init()` in the existing entry file and add
  `--import confident-trace/register` to its startup command.
- Add integration selection and `getInstrumentationStatus()`, with a missing-hook
  warning. Use `init({ instrumentations: [] })` for manual-only tracing.
- Coordinate automatically owned framework adapter lifecycle through the runtime.
  Preserve manual APIs, existing SDK method coverage, and content policies.
- Add executable entry examples and automatic startup/OTLP acceptance suites.


## Unreleased — TypeScript SDK

- Add the TypeScript OpenTelemetry runtime, OTLP exporters, bounded content policy,
  and custom span/trace helpers with ESM/CommonJS declarations and packaging.
- Add OpenAI, Anthropic, Google GenAI, Mastra, Vercel AI SDK, LangChain,
  LangGraph, and OpenAI Agents SDK integrations with span types and content controls.
- Add real SDK tests, wire fixtures, package consumer checks, and Node 22/24 CI.
- Preserve the existing Python implementation and its semantic registry.

Integration spans now use the shared public `Integration` enum and stamp
`confident.span.integration` with canonical Cloud UI labels, including enabled
native framework spans. Claude CLI subprocess exports remain external.

## Unreleased

- Add in-house LlamaIndex, Agno and smolagents execution tracing with provider-owned
  model spans, scoped context, stream lifecycle and isolated real-framework tests.

- Add in-house CrewAI execution tracing with provider-owned model spans, scoped
  tool worker context, lifecycle cleanup, and real-framework coverage.

- Add OpenAI Agents SDK through an optional OpenInference bridge, preserving native
  processors and suppressing overlapping provider spans on the same OTel provider.
- Add Claude Agent SDK subprocess OTLP configuration with copied options, explicit
  override/disable handling, W3C propagation tests and native export boundaries.

- Add native Pydantic AI and Strands integrations with model-span deduplication,
  real-framework offline tests, examples, and native-content documentation.
  Recognize the actual SDK provider for native spans, including Pydantic agents
  configured with explicit providers. Track Strands cancellation/early-close
  leaks as upstream limitations without patching its span lifecycle.

- Add opt-in DEBUG diagnostics for shared fail-open telemetry calls, with package
  operation/error-type labels, bounded output, and no payloads or tracebacks.

- Remove framework-only install extras for ADK and Microsoft Agent Framework.
  Applications supply their framework SDKs; the AgentCore extra now installs only
  OTel ASGI instrumentation. Development/test extras remain available.

- Add Microsoft Agent Framework native OTel enablement and inference deduplication.
- Add an Agent Framework example, real-SDK offline tests, tested dependency
  constraints, CI coverage, and native content/lifecycle documentation.

- Centralize runtime telemetry names by ownership; preserve the generated emission contract and independent native recognition vocabulary. Native-span session enrichment now uses Confident extensions rather than adding or overwriting GenAI conversation attributes.

- Remove native framework version pins and runtime gates; use capability checks, documented tested versions, reproducible test constraints, and unconstrained latest CI.

- Verify native Google ADK 2.8.0 spans and suppress only overlapping Confident inference spans.
- Add AgentCore 1.22.0 HTTP invocation propagation through upstream OTel ASGI middleware, preserving existing server instrumentation.
- Add optional extras, real-framework offline tests, examples, and explicit native-content/hosted-verification boundaries.

## 0.1.0

Organized Python instrumentation into provider-owned integration packages, with
shared lifecycle and bounded stream accumulation. Public APIs and telemetry
remain unchanged. See the Python architecture guide for extension points.

Added AWS Bedrock Runtime Converse/ConverseStream instrumentation for Boto3,
including bounded event streaming, tool content, examples, and SDK compatibility
tests. AgentCore, ADK, and Microsoft agent integrations are documented in the
roadmap as required future work.

Initial Python release: automatic OpenAI, Anthropic, and Google GenAI tracing over
standard OTel, optional `@span` for custom steps/tools, environment configuration,
HTTP/gRPC export, and bounded content capture. No separate turn API.

GenAI semantic conventions remain pinned to **1.37.0**. A shared, attributed
registry now generates Python constants and release compatibility documentation.
The release manifest binds implementation coverage to the exact registry hash.

Compared with the development implementation, message attributes retain valid
array shapes under truncation and include finish reasons. Provider extraction
handles request aliases, tool messages, conversation IDs, service tiers, server
identity, and reported token totals. Streams preserve separate candidates and
continue recording usage after content limits. Async detection unwraps SDK
argument-validation decorators so spans remain open through async execution.

Custom tool spans now follow `execute_tool {name}` naming. Tool argument/result
attributes from newer conventions are deliberately not emitted under the 1.37.0
schema URL. Known gaps and supported dependencies are listed in the generated
compatibility matrix. Backend mapping and metrics/log pipelines are separate work.

## Unreleased — Ambient trace context

- Add trace_context / traceContext with strict set-if-unset defaults and no span.
- Reuse suppression/project scope propagation; preserve explicit trace updates.
- Move TypeScript processor imports to confident-trace/otel.

## Unreleased — LLM gateways

- Add native LiteLLM (Python), OpenRouter and Portkey instrumentation, plus explicit LiteLLM, Bifrost and TrueFoundry gateway endpoint identification through supported provider clients.
- Include gateway configuration, streaming/privacy/error tests and TypeScript preload fixtures.

## Unreleased — Span export selection

- Export only spans with Confident or GenAI data plus their parents; `export_non_ai_spans=True` (Python) / `exportNonAiSpans: true` (TypeScript) exports every span.
- Python `google_genai` stands down while OpenTelemetry's `GoogleGenAiSdkInstrumentor` is active, so each Gemini call produces one span.

## Unreleased — Preserve early-ending ancestors

- Python and TypeScript retain ancestors while tracked descendants remain active,
  including when an HTTP parent ends before an AI child. Completed AI spans stream
  immediately; pending payloads are bounded and pressure/flush favors ancestry.
- Google deduplication observes public span callbacks and retains fallback telemetry
  for separate providers in either installation order, including streaming calls.
