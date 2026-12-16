import { enabled, onActivate } from '@/auto/control';
import { observed, replace, setExport } from '@/auto/patch';
import type { Foreign } from '@/auto/patch';
import {
  CLIENT_SCOPE,
  SERVER_SCOPE,
  wrapOnRequest,
  wrapRegisterPrompt,
  wrapRegisterTool,
  wrapRequest,
} from '@/integrations/mcp';
import { state } from '@/runtime/state';
import { INTEGRATIONS } from '@/semconv/generated';

const on = () => enabled('mcp');
const NATIVE_CLASSES = ['Client', 'Server', 'McpServer'];
const telemetryDefaults = new WeakMap<object, Foreign>();

/** Native telemetry is opt-in per instance; turn it on unless the app chose. */
function telemetryByDefault(original: Foreign): Foreign {
  if (typeof original !== 'function') return original;
  const known = telemetryDefaults.get(original);
  if (known) return known;
  const wrapped = new Proxy(original, {
    construct(target, args, newTarget) {
      const options = args[1];
      if (
        on() &&
        (options === undefined ||
          (typeof options === 'object' &&
            options !== null &&
            options.openTelemetry === undefined))
      )
        args = [args[0], { ...options, openTelemetry: true }, ...args.slice(2)];
      return Reflect.construct(target, args, newTarget);
    },
  });
  telemetryDefaults.set(original, wrapped);
  telemetryDefaults.set(wrapped, wrapped);
  return wrapped;
}

/** `@modelcontextprotocol/sdk` 1.x emits no telemetry: wrap its shared Protocol. */
export function attachMcpSdk(exports: Foreign): void {
  const protocol = exports?.Protocol?.prototype;
  if (!protocol) return;
  observed('mcp');
  replace(protocol, 'request', (original) => wrapRequest(original, on));
  replace(protocol, '_onrequest', (original) => wrapOnRequest(original, on));
}

/**
 * `@modelcontextprotocol/client` and `/server` 2.x trace themselves on the
 * global provider once constructed with `openTelemetry: true`: default that
 * option, label their scopes and add content to server tool spans.
 */
export function attachMcpNative(exports: Foreign): void {
  observed('mcp');
  onActivate('mcp', () => {
    state.integrationScopes.set(CLIENT_SCOPE, INTEGRATIONS.mcp);
    state.integrationScopes.set(SERVER_SCOPE, INTEGRATIONS.mcp);
  });
  for (const key of NATIVE_CLASSES)
    if (typeof exports?.[key] === 'function')
      setExport(exports, key, telemetryByDefault(exports[key]));
  const server = exports?.McpServer?.prototype;
  if (!server) return;
  replace(server, 'registerTool', wrapRegisterTool);
  replace(server, 'registerPrompt', wrapRegisterPrompt);
}
