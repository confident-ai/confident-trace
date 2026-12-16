import json
from importlib.metadata import version

import pytest
from conftest import enable, spans

pytest.importorskip("mcp.server.fastmcp")
if int(version("mcp").split(".")[0]) >= 2:
    pytest.skip("MCP 2.x traces itself", allow_module_level=True)

from mcp.server.fastmcp import FastMCP
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session


def make_server():
    server = FastMCP("weather")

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


def named(captured, name, kind):
    return next(
        span for span in captured if span.name == name and span.kind.name == kind
    )


async def test_client_and_server_spans_share_the_trace(telemetry):
    exporter = enable(telemetry, "mcp")
    async with create_connected_server_and_client_session(make_server()) as client:
        await client.call_tool("get_weather", {"city": "Seattle"})
        await client.get_prompt("forecast", {"city": "Seattle"})
        await client.read_resource("weather://report")
    captured = spans(exporter)

    assert all(
        span.attributes["confident.span.integration"] == "MCP" for span in captured
    )

    client_call = named(captured, "tools/call get_weather", "CLIENT")
    server_call = named(captured, "tools/call get_weather", "SERVER")
    for span in (client_call, server_call):
        assert span.attributes["mcp.method.name"] == "tools/call"
        assert span.attributes["confident.span.type"] == "tool"
        assert span.attributes["gen_ai.operation.name"] == "execute_tool"
        assert span.attributes["gen_ai.tool.name"] == "get_weather"
        assert json.loads(span.attributes["confident.span.input"]) == {
            "city": "Seattle"
        }
        output = json.loads(span.attributes["confident.span.output"])
        assert output["content"][0]["text"] == "Rainy in Seattle"
    assert server_call.parent.span_id == client_call.context.span_id
    assert server_call.context.trace_id == client_call.context.trace_id
    assert (
        client_call.attributes["jsonrpc.request.id"]
        == server_call.attributes["jsonrpc.request.id"]
    )

    prompt = named(captured, "prompts/get forecast", "CLIENT")
    assert prompt.attributes["confident.span.type"] == "custom"
    assert prompt.attributes["gen_ai.prompt.name"] == "forecast"

    resource = named(captured, "resources/read", "SERVER")
    assert resource.attributes["mcp.resource.uri"] == "weather://report"
    assert json.loads(resource.attributes["confident.span.input"]) == "weather://report"

    initialize = named(captured, "initialize", "CLIENT")
    assert initialize.attributes["confident.span.type"] == "custom"


async def test_tool_errors_mark_both_sides(telemetry):
    exporter = enable(telemetry, "mcp")
    async with create_connected_server_and_client_session(make_server()) as client:
        await client.call_tool("broken", {"city": "Seattle"})
    captured = spans(exporter)
    for kind in ("CLIENT", "SERVER"):
        span = named(captured, "tools/call broken", kind)
        assert span.status.status_code.name == "ERROR"
        assert span.attributes["error.type"] == "_OTHER"


async def test_json_rpc_errors_follow_the_status_code_rules(telemetry):
    exporter = enable(telemetry, "mcp")
    async with create_connected_server_and_client_session(make_server()) as client:
        with pytest.raises(McpError):
            await client.read_resource("weather://missing")
    captured = spans(exporter)
    missing = named(captured, "resources/read", "CLIENT")
    assert missing.attributes["rpc.status_code"] == "0"
    assert missing.attributes["error.type"] == "0"
    assert missing.status.status_code.name == "ERROR"
    assert missing.attributes["mcp.resource.uri"] == "weather://missing"


async def test_method_not_found_is_not_an_error(telemetry):
    exporter = enable(telemetry, "mcp")
    async with create_connected_server_and_client_session(Server("bare")) as client:
        with pytest.raises(McpError):
            await client.get_prompt("forecast", {"city": "Seattle"})
    span = named(spans(exporter), "prompts/get forecast", "CLIENT")
    assert span.attributes["rpc.status_code"] == "-32601"
    assert span.attributes["error.type"] == "-32601"
    assert span.status.status_code.name == "UNSET"


async def test_disabled_integration_leaves_requests_untouched(telemetry):
    _, exporter = telemetry
    async with create_connected_server_and_client_session(make_server()) as client:
        await client.call_tool("get_weather", {"city": "Seattle"})
    assert spans(exporter) == ()
