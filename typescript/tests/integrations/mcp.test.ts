import { context, propagation, trace } from '@opentelemetry/api';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace-base';
import type { ReadableSpan } from '@opentelemetry/sdk-trace-base';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

beforeEach(() => {
  trace.disable();
  context.disable();
  propagation.disable();
  vi.resetModules();
});
afterEach(async () => {
  const { shutdown } = await import('@/runtime/init');
  await shutdown(1000);
  trace.disable();
  context.disable();
  propagation.disable();
});

const named = (spans: ReadableSpan[], name: string, kind: number) => {
  const span = spans.find((s) => s.name === name && s.kind === kind);
  if (!span) throw new Error(`missing span ${name}`);
  return span;
};
const CLIENT = 2;
const SERVER = 1;

async function legacy() {
  const exporter = new InMemorySpanExporter();
  const { init, flush } = await import('@/runtime/init');
  const { attachMcpSdk } = await import('@/auto/mcp');
  init({ exporter, instrumentations: ['mcp'] });
  attachMcpSdk(await import('@modelcontextprotocol/sdk/shared/protocol.js'));
  const { Client } = await import('@modelcontextprotocol/sdk/client/index.js');
  const { Server } = await import('@modelcontextprotocol/sdk/server/index.js');
  const { InMemoryTransport } =
    await import('@modelcontextprotocol/sdk/inMemory.js');
  const types = await import('@modelcontextprotocol/sdk/types.js');
  const server = new Server(
    { name: 'weather', version: '1.0.0' },
    { capabilities: { tools: {}, resources: {} } },
  );
  server.setRequestHandler(types.CallToolRequestSchema, async (request) => {
    if (request.params.name === 'broken')
      return { content: [{ type: 'text', text: 'offline' }], isError: true };
    if (request.params.name === 'unavailable')
      throw new types.McpError(types.ErrorCode.InternalError, 'backend down');
    const city = String(request.params.arguments?.city);
    return { content: [{ type: 'text', text: `Rainy in ${city}` }] };
  });
  server.setRequestHandler(
    types.ReadResourceRequestSchema,
    async (request) => ({
      contents: [{ uri: request.params.uri, text: 'All clear' }],
    }),
  );
  const client = new Client({ name: 'agent', version: '1.0.0' });
  const [clientSide, serverSide] = InMemoryTransport.createLinkedPair();
  await Promise.all([server.connect(serverSide), client.connect(clientSide)]);
  return {
    client,
    spans: async () => {
      await flush();
      return exporter.getFinishedSpans();
    },
  };
}

it('traces sdk 1.x client and server spans in one trace', async () => {
  const { client, spans } = await legacy();
  await client.callTool({
    name: 'get_weather',
    arguments: { city: 'Seattle' },
  });
  await client.readResource({ uri: 'weather://report' });
  const captured = await spans();

  const caller = named(captured, 'tools/call get_weather', CLIENT);
  const handler = named(captured, 'tools/call get_weather', SERVER);
  for (const span of [caller, handler]) {
    expect(span.attributes).toMatchObject({
      'mcp.method.name': 'tools/call',
      'confident.span.type': 'tool',
      'confident.span.integration': 'MCP',
      'gen_ai.operation.name': 'execute_tool',
      'gen_ai.tool.name': 'get_weather',
    });
    expect(JSON.parse(String(span.attributes['confident.span.input']))).toEqual(
      {
        city: 'Seattle',
      },
    );
    expect(
      JSON.parse(String(span.attributes['confident.span.output'])).content[0]
        .text,
    ).toBe('Rainy in Seattle');
  }
  expect(handler.parentSpanContext?.spanId).toBe(caller.spanContext().spanId);
  expect(handler.spanContext().traceId).toBe(caller.spanContext().traceId);
  expect(handler.attributes['jsonrpc.request.id']).toBe(
    caller.attributes['jsonrpc.request.id'],
  );

  const resource = named(captured, 'resources/read', SERVER);
  expect(resource.attributes['mcp.resource.uri']).toBe('weather://report');
  expect(resource.attributes['confident.span.type']).toBe('custom');
  expect(named(captured, 'initialize', CLIENT).attributes).toMatchObject({
    'mcp.method.name': 'initialize',
  });
});

it('marks sdk 1.x tool errors and JSON-RPC errors', async () => {
  const { client, spans } = await legacy();
  await client.callTool({ name: 'broken', arguments: {} });
  await expect(
    client.callTool({ name: 'unavailable', arguments: {} }),
  ).rejects.toThrow();
  await expect(client.getPrompt({ name: 'forecast' })).rejects.toThrow();
  const captured = await spans();

  for (const kind of [CLIENT, SERVER]) {
    const span = named(captured, 'tools/call broken', kind);
    expect(span.status.code).toBe(2);
    expect(span.attributes['error.type']).toBe('_OTHER');
  }
  const failed = named(captured, 'tools/call unavailable', CLIENT);
  expect(failed.attributes['rpc.status_code']).toBe('-32603');
  expect(failed.status.code).toBe(2);
  const missing = named(captured, 'prompts/get forecast', CLIENT);
  expect(missing.attributes['rpc.status_code']).toBe('-32601');
  expect(missing.status.code).toBe(2);
});

it('labels native 2.x spans and adds server tool content', async () => {
  const exporter = new InMemorySpanExporter();
  const { init, flush } = await import('@/runtime/init');
  const { attachMcpNative } = await import('@/auto/mcp');
  init({ exporter, instrumentations: ['mcp'] });
  const serverModule = { ...(await import('@modelcontextprotocol/server')) };
  const clientModule = { ...(await import('@modelcontextprotocol/client')) };
  attachMcpNative(serverModule);
  attachMcpNative(clientModule);
  const server = new serverModule.McpServer({
    name: 'weather',
    version: '1.0.0',
  });
  server.registerTool(
    'get_weather',
    {
      inputSchema: serverModule.fromJsonSchema({
        type: 'object',
        properties: { city: { type: 'string' } },
        required: ['city'],
      }),
    },
    async (args: unknown) => ({
      content: [
        {
          type: 'text' as const,
          text: `Rainy in ${(args as { city: string }).city}`,
        },
      ],
    }),
  );
  const client = new clientModule.Client({ name: 'agent', version: '1.0.0' });
  const [clientSide, serverSide] =
    serverModule.InMemoryTransport.createLinkedPair();
  await Promise.all([server.connect(serverSide), client.connect(clientSide)]);
  await client.callTool({
    name: 'get_weather',
    arguments: { city: 'Seattle' },
  });
  await flush();
  const captured = exporter.getFinishedSpans();

  const handler = named(captured, 'tools/call get_weather', SERVER);
  expect(handler.instrumentationScope.name).toBe(
    '@modelcontextprotocol/server',
  );
  expect(handler.attributes['confident.span.integration']).toBe('MCP');
  expect(
    JSON.parse(String(handler.attributes['confident.span.input'])),
  ).toEqual({
    city: 'Seattle',
  });
  expect(
    JSON.parse(String(handler.attributes['confident.span.output'])).content[0]
      .text,
  ).toBe('Rainy in Seattle');
  const caller = named(captured, 'tools/call get_weather', CLIENT);
  expect(caller.instrumentationScope.name).toBe('@modelcontextprotocol/client');
  expect(caller.attributes['confident.span.integration']).toBe('MCP');
  expect(handler.spanContext().traceId).toBe(caller.spanContext().traceId);
});

it('keeps an explicit openTelemetry: false', async () => {
  const exporter = new InMemorySpanExporter();
  const { init, flush } = await import('@/runtime/init');
  const { attachMcpNative } = await import('@/auto/mcp');
  init({ exporter, instrumentations: ['mcp'] });
  const serverModule = { ...(await import('@modelcontextprotocol/server')) };
  const clientModule = { ...(await import('@modelcontextprotocol/client')) };
  attachMcpNative(serverModule);
  attachMcpNative(clientModule);
  const server = new serverModule.McpServer(
    { name: 'weather', version: '1.0.0' },
    { openTelemetry: false },
  );
  const client = new clientModule.Client(
    { name: 'agent', version: '1.0.0' },
    { openTelemetry: false },
  );
  const [clientSide, serverSide] =
    serverModule.InMemoryTransport.createLinkedPair();
  await Promise.all([server.connect(serverSide), client.connect(clientSide)]);
  await client.listTools().catch(() => undefined);
  await flush();
  expect(exporter.getFinishedSpans()).toEqual([]);
});
