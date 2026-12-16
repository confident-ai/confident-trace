/* SDK boundaries are structural: optional SDK types must not enter public declarations. */
/* eslint-disable @typescript-eslint/no-explicit-any */
import {
  context,
  isSpanContextValid,
  propagation,
  SpanKind,
  SpanStatusCode,
  trace,
} from '@opentelemetry/api';
import type { Context, Span } from '@opentelemetry/api';
import { spanBudget } from '@/content/policy';
import { state } from '@/runtime/state';
import { confidentTracer } from '@/runtime/tracer';
import * as S from '@/semconv/generated';

export const CLIENT_SCOPE = '@modelcontextprotocol/client';
export const SERVER_SCOPE = '@modelcontextprotocol/server';
const TOOLS_CALL = 'tools/call';
const PROMPTS_GET = 'prompts/get';
const RESOURCE_METHODS = new Set([
  'resources/read',
  'resources/subscribe',
  'resources/unsubscribe',
]);
const NON_ERROR_CODES = new Set([-32700, -32600, -32601, -32602, -32002]);
const TOOL_ERROR = '_OTHER';
const WRAPPED = Symbol('confident.mcp.wrapped');

type Params = Record<string, unknown>;
type Scoped = Span & { instrumentationScope?: { name: string } };

function safe(action: () => void): void {
  try {
    action();
  } catch {
    /* Telemetry failures must not affect MCP traffic. */
  }
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined;
}

function paramsOf(value: unknown): Params {
  return value && typeof value === 'object' ? (value as Params) : {};
}

export function describe(
  method: string,
  params: Params,
  requestId?: unknown,
): [string, Record<string, string>] {
  const target = text(params.name);
  const attributes: Record<string, string> = {
    [S.ATTR_MCP_METHOD_NAME]: method,
    [S.ATTR_CONFIDENT_SPAN_TYPE]: method === TOOLS_CALL ? 'tool' : 'custom',
    [S.ATTR_CONFIDENT_SPAN_INTEGRATION]: S.INTEGRATIONS.mcp,
  };
  if (requestId !== undefined && requestId !== null)
    attributes[S.ATTR_JSONRPC_REQUEST_ID] = String(requestId);
  if (method === TOOLS_CALL) {
    attributes[S.ATTR_GEN_AI_OPERATION_NAME] = 'execute_tool';
    if (target) attributes[S.ATTR_GEN_AI_TOOL_NAME] = target;
  } else if (method === PROMPTS_GET && target) {
    attributes[S.ATTR_GEN_AI_PROMPT_NAME] = target;
  }
  const uri = text(params.uri);
  if (RESOURCE_METHODS.has(method) && uri)
    attributes[S.ATTR_MCP_RESOURCE_URI] = uri;
  return [target ? `${method} ${target}` : method, attributes];
}

function requestContent(method: string, params: Params): unknown {
  if (method === TOOLS_CALL) return params.arguments ?? {};
  if (method === PROMPTS_GET)
    return { name: params.name, arguments: params.arguments ?? {} };
  if (RESOURCE_METHODS.has(method)) return params.uri;
  return undefined;
}

function content(span: Span, key: string, value: unknown): void {
  const policy = state.policy;
  if (!policy || value === undefined || !span.isRecording()) return;
  const encoded = policy.encode(value, undefined, spanBudget(span, policy));
  if (encoded !== undefined) span.setAttribute(key, encoded);
}

function result(span: Span, method: string, value: unknown): void {
  if (method !== TOOLS_CALL) return;
  if (paramsOf(value).isError === true) {
    span.setAttribute(S.ATTR_ERROR_TYPE, TOOL_ERROR);
    span.setStatus({ code: SpanStatusCode.ERROR });
  }
  content(span, S.ATTR_CONFIDENT_SPAN_OUTPUT, value);
}

function failure(span: Span, error: unknown): void {
  const code = (error as { code?: unknown } | undefined)?.code;
  if (typeof code === 'number') {
    span.setAttribute(S.ATTR_RPC_STATUS_CODE, String(code));
    span.setAttribute(S.ATTR_ERROR_TYPE, String(code));
    if (!NON_ERROR_CODES.has(code))
      span.setStatus({
        code: SpanStatusCode.ERROR,
        message: (error as Error).message,
      });
    return;
  }
  const name = error instanceof Error ? error.constructor.name : 'Error';
  span.setAttribute(S.ATTR_ERROR_TYPE, name);
  span.setStatus({ code: SpanStatusCode.ERROR, message: name });
}

function start(
  method: string,
  params: Params,
  requestId: unknown,
  kind: SpanKind,
  parent: Context,
): Span {
  const [name, attributes] = describe(method, params, requestId);
  const span = confidentTracer().startSpan(name, { kind, attributes }, parent);
  safe(() =>
    content(span, S.ATTR_CONFIDENT_SPAN_INPUT, requestContent(method, params)),
  );
  return span;
}

function withTraceContext(request: any, active: Context): any {
  const carrier: Record<string, string> = {};
  propagation.inject(active, carrier);
  if (Object.keys(carrier).length === 0) return request;
  const params = paramsOf(request.params);
  return {
    ...request,
    params: { ...params, _meta: { ...paramsOf(params._meta), ...carrier } },
  };
}

/** Wraps `Protocol.prototype.request` of `@modelcontextprotocol/sdk` 1.x. */
export function wrapRequest(original: any, enabled: () => boolean): any {
  return function request(this: any, req: any, ...rest: any[]) {
    const method = req?.method;
    if (!enabled() || typeof method !== 'string')
      return original.call(this, req, ...rest);
    const params = paramsOf(req.params);
    const span = start(
      method,
      params,
      this?._requestMessageId,
      SpanKind.CLIENT,
      context.active(),
    );
    const active = trace.setSpan(context.active(), span);
    let outgoing = req;
    safe(() => {
      outgoing = withTraceContext(req, active);
    });
    let pending: Promise<unknown>;
    try {
      pending = context.with(active, () =>
        original.call(this, outgoing, ...rest),
      );
    } catch (error) {
      safe(() => failure(span, error));
      span.end();
      throw error;
    }
    return Promise.resolve(pending).then(
      (value) => {
        safe(() => result(span, method, value));
        span.end();
        return value;
      },
      (error) => {
        safe(() => failure(span, error));
        span.end();
        throw error;
      },
    );
  };
}

function extracted(params: Params): Context {
  const active = context.active();
  const meta = params._meta;
  if (!meta || typeof meta !== 'object') return active;
  const remote = propagation.extract(active, meta);
  const spanContext = trace.getSpanContext(remote);
  return spanContext && isSpanContextValid(spanContext) ? remote : active;
}

const serverSpans = new WeakMap<object, [Span, string]>();

function wrapHandler(handler: any): any {
  if (handler[WRAPPED]) return handler;
  const wrapped = function (this: any, request: any, extra: any) {
    const owned = serverSpans.get(request);
    if (!owned) return handler.call(this, request, extra);
    const [span, method] = owned;
    return Promise.resolve()
      .then(() => handler.call(this, request, extra))
      .then(
        (value) => {
          safe(() => result(span, method, value));
          span.end();
          return value;
        },
        (error) => {
          safe(() => failure(span, error));
          span.end();
          throw error;
        },
      );
  };
  (wrapped as any)[WRAPPED] = true;
  return wrapped;
}

/** Wraps `Protocol.prototype._onrequest` of `@modelcontextprotocol/sdk` 1.x. */
export function wrapOnRequest(original: any, enabled: () => boolean): any {
  return function onrequest(this: any, request: any, extra: any) {
    const method = request?.method;
    const handlers: Map<string, any> | undefined = this?._requestHandlers;
    const handler = handlers?.get(method);
    if (!enabled() || typeof method !== 'string' || !handler)
      return original.call(this, request, extra);
    safe(() => handlers!.set(method, wrapHandler(handler)));
    const params = paramsOf(request.params);
    let span: Span | undefined;
    safe(() => {
      span = start(
        method,
        params,
        request.id,
        SpanKind.SERVER,
        extracted(params),
      );
      serverSpans.set(request, [span, method]);
    });
    if (!span) return original.call(this, request, extra);
    return context.with(trace.setSpan(context.active(), span), () =>
      original.call(this, request, extra),
    );
  };
}

function nativeServerSpan(): Span | undefined {
  const span = trace.getSpan(context.active()) as Scoped | undefined;
  return span?.instrumentationScope?.name === SERVER_SCOPE &&
    state.integrationScopes.has(SERVER_SCOPE)
    ? span
    : undefined;
}

function nativeCallback(
  method: string,
  name: string,
  withArguments: boolean,
  callback: any,
): any {
  if (typeof callback !== 'function' || callback[WRAPPED]) return callback;
  const wrapped = function (this: any, ...args: any[]) {
    const span = nativeServerSpan();
    if (!span) return callback.apply(this, args);
    safe(() => {
      const params = withArguments ? args[0] : {};
      content(
        span,
        S.ATTR_CONFIDENT_SPAN_INPUT,
        method === TOOLS_CALL
          ? (params ?? {})
          : { name, arguments: params ?? {} },
      );
    });
    return Promise.resolve(callback.apply(this, args)).then((value) => {
      if (method === TOOLS_CALL)
        safe(() => content(span, S.ATTR_CONFIDENT_SPAN_OUTPUT, value));
      return value;
    });
  };
  (wrapped as any)[WRAPPED] = true;
  return wrapped;
}

/** Wraps `McpServer.prototype.registerTool` of `@modelcontextprotocol/server` 2.x. */
export function wrapRegisterTool(original: any): any {
  return function registerTool(this: any, name: any, config: any, cb: any) {
    return original.call(
      this,
      name,
      config,
      nativeCallback(TOOLS_CALL, name, config?.inputSchema !== undefined, cb),
    );
  };
}

/** Wraps `McpServer.prototype.registerPrompt` of `@modelcontextprotocol/server` 2.x. */
export function wrapRegisterPrompt(original: any): any {
  return function registerPrompt(this: any, name: any, config: any, cb: any) {
    return original.call(
      this,
      name,
      config,
      nativeCallback(PROMPTS_GET, name, config?.argsSchema !== undefined, cb),
    );
  };
}
