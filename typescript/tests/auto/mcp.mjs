import assert from 'node:assert/strict';
import { init } from 'confident-trace';
import { InMemorySpanExporter } from '@opentelemetry/sdk-trace-base';
import { Client as LegacyClient } from '@modelcontextprotocol/sdk/client/index.js';
import { Server as LegacyServer } from '@modelcontextprotocol/sdk/server/index.js';
import { InMemoryTransport as LegacyTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { CallToolRequestSchema } from '@modelcontextprotocol/sdk/types.js';
import { Client } from '@modelcontextprotocol/client';
import {
  InMemoryTransport,
  McpServer,
  fromJsonSchema,
} from '@modelcontextprotocol/server';

// Real MCP clients and servers over in-memory transports, sdk 1.x and 2.x.
const sink = new InMemorySpanExporter();
const rt = init({ exporter: sink });
assert.equal(rt.getInstrumentationStatus().integrations.mcp, 'enabled');

const legacy = new LegacyServer(
  { name: 'legacy', version: '1.0.0' },
  { capabilities: { tools: {} } },
);
legacy.setRequestHandler(CallToolRequestSchema, async () => ({
  content: [{ type: 'text', text: 'v1' }],
}));
const legacyClient = new LegacyClient({ name: 'agent', version: '1.0.0' });
const [a, b] = LegacyTransport.createLinkedPair();
await Promise.all([legacy.connect(b), legacyClient.connect(a)]);
await legacyClient.callTool({ name: 'legacy_tool', arguments: {} });

const server = new McpServer({ name: 'native', version: '1.0.0' });
server.registerTool(
  'native_tool',
  { inputSchema: fromJsonSchema({ type: 'object', properties: {} }) },
  async () => ({ content: [{ type: 'text', text: 'v2' }] }),
);
const client = new Client({ name: 'agent', version: '1.0.0' });
const [c, d] = InMemoryTransport.createLinkedPair();
await Promise.all([server.connect(d), client.connect(c)]);
await client.callTool({ name: 'native_tool', arguments: {} });

await rt.flush();
const spans = sink.getFinishedSpans();
const tool = (name, scope) =>
  spans.filter(
    (s) =>
      s.name === `tools/call ${name}` && s.instrumentationScope.name === scope,
  );
assert.equal(tool('legacy_tool', 'confident-trace').length, 2);
for (const scope of [
  '@modelcontextprotocol/client',
  '@modelcontextprotocol/server',
])
  for (const span of tool('native_tool', scope))
    assert.equal(span.attributes['confident.span.integration'], 'MCP');
assert.equal(tool('native_tool', '@modelcontextprotocol/server').length, 1);
assert.equal(tool('native_tool', '@modelcontextprotocol/client').length, 1);
await rt.shutdown();
console.log('mcp auto: ok');
