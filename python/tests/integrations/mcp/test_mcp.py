import json
from importlib.metadata import version

import pytest
from conftest import spans

pytest.importorskip("mcp")
if int(version("mcp").split(".")[0]) < 2:
    pytest.skip("MCP 1.x is covered by test_mcp_v1.py", allow_module_level=True)
from mcp import Client
from mcp.client._memory import InMemoryTransport
from mcp.server.mcpserver import MCPServer

import confident_trace as ct


@pytest.fixture
def native_integrations():
    return ("mcp",)


def make_server():
    server = MCPServer("weather")

    @server.tool()
    def get_weather(city: str) -> str:
        return f"Rainy in {city}"

    @server.tool()
    def broken(city: str) -> str:
        raise ValueError("station offline")

    @server.prompt()
    def forecast(city: str) -> str:
        return f"Forecast the weather in {city}"

    @server.resource("weather://report")
    def report() -> str:
        return "All clear"

    return server


def by_kind(captured, kind):
    return [span for span in captured if span.kind.name == kind]


def named(captured, name):
    return next(span for span in captured if span.name == name)


async def test_native_spans_are_labelled_and_server_spans_carry_content(native):
    _, exporter, _ = native
    async with Client(InMemoryTransport(make_server())) as client:
        await client.call_tool("get_weather", {"city": "Seattle"})
        await client.get_prompt("forecast", {"city": "Seattle"})
        await client.read_resource("weather://report")
    captured = spans(exporter)

    assert {span.instrumentation_scope.name for span in captured} == {"mcp-python-sdk"}
    assert all(
        span.attributes["confident.span.integration"] == "MCP" for span in captured
    )

    tool = named(captured, "tools/call get_weather")
    assert tool.kind.name == "SERVER"
    assert tool.attributes["gen_ai.operation.name"] == "execute_tool"
    assert json.loads(tool.attributes["confident.span.input"]) == {"city": "Seattle"}
    output = json.loads(tool.attributes["confident.span.output"])
    assert output["content"][0]["text"] == "Rainy in Seattle"

    prompt = named(captured, "prompts/get forecast")
    assert json.loads(prompt.attributes["confident.span.input"]) == {
        "name": "forecast",
        "arguments": {"city": "Seattle"},
    }

    resource = named(captured, "resources/read")
    assert resource.attributes["mcp.resource.uri"] == "weather://report"

    client_call = named(captured, "MCP send tools/call get_weather")
    assert client_call.kind.name == "CLIENT"
    assert tool.parent.span_id == client_call.context.span_id
    assert tool.context.trace_id == client_call.context.trace_id


async def test_tool_errors_keep_the_native_status(native):
    _, exporter, _ = native
    async with Client(InMemoryTransport(make_server())) as client:
        await client.call_tool("broken", {"city": "Seattle"})
    tool = named(spans(exporter), "tools/call broken")
    assert tool.status.status_code.name == "ERROR"
    assert json.loads(tool.attributes["confident.span.output"])["isError"] is True


async def test_content_capture_opt_out_is_respected(native, monkeypatch):
    _, _, _ = native
    ct.shutdown()
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    ct.init(exporter=exporter, instrumentations=("mcp",), capture_content=False)
    async with Client(InMemoryTransport(make_server())) as client:
        await client.call_tool("get_weather", {"city": "Seattle"})
    tool = named(spans(exporter), "tools/call get_weather")
    assert "confident.span.input" not in tool.attributes
    assert "confident.span.output" not in tool.attributes
