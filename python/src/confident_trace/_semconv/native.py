"""Read-only recognition vocabulary for native telemetry, not an emission schema.

These names are observed on native ADK spans (tested with ADK 2.8.0). Their
presence does not establish a span's schema version. Unknown names/values pass
through unchanged; add aliases only when demonstrated by a compatibility test.
Do not import the active generated emission vocabulary here: changing our emitted
contract must not silently change which external telemetry we recognize.
"""

from typing import Final

# Export selection keeps any span carrying GenAI attributes or events.
GEN_AI_PREFIX: Final = "gen_ai."
MCP_PREFIX: Final = "mcp."
OPERATION_NAME: Final = "gen_ai.operation.name"
INFERENCE_OPERATIONS: Final = frozenset({"generate_content", "chat"})
# Pipecat 1.13.0 writes the system prompt here on its llm spans.
SYSTEM_INSTRUCTIONS: Final = "gen_ai.system_instructions"

# OpenInference bridge spans use their own vocabulary, preserved on export.
OPENINFERENCE_KIND = "openinference.span.kind"
OPENINFERENCE_LLM = "LLM"
