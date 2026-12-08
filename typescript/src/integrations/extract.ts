import { frameworkOutputs } from '@/runtime/state';
import { types } from 'node:util';
import type { Span, AttributeValue } from '@opentelemetry/api';
import { ContentPolicy, messageShape, spanBudget } from '@/content/policy';
import { isBytes, Media } from '@/content/media';
import type { GenAiMessage, GenAiPart } from '@/semconv/messages';
import * as S from '@/semconv/generated';

export type Provider =
  'openai' | 'anthropic' | 'google_genai' | 'openrouter' | 'portkey';
export function get(value: unknown, key: string): unknown {
  if (!value || typeof value !== 'object' || types.isProxy(value))
    return undefined;
  const camelKey = key.replace(/_([a-z])/g, (_, letter: string) =>
    letter.toUpperCase(),
  );
  const d =
    Object.getOwnPropertyDescriptor(value, key) ??
    Object.getOwnPropertyDescriptor(value, camelKey);
  return d && 'value' in d ? d.value : undefined;
}
export function list(value: unknown): unknown[] {
  if (!Array.isArray(value) || types.isProxy(value)) return [];
  const result: unknown[] = [];
  for (let i = 0; i < Math.min(value.length, 128); i++)
    result.push(get(value, String(i)));
  return result;
}
function text(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined;
}
/** The first positive integer found at one of the nested key paths. */
export function count(
  value: unknown,
  ...paths: readonly (readonly string[])[]
): number | undefined {
  for (const path of paths) {
    const found = path.reduce<unknown>((node, key) => get(node, key), value);
    if (typeof found === 'number' && Number.isSafeInteger(found) && found > 0)
      return found;
  }
  return undefined;
}
/** Mark a model span streamed and record seconds from `startedAt` (performance.now()). */
export function markFirstChunk(span: Span, startedAt: number): void {
  span.setAttribute(S.ATTR_GEN_AI_REQUEST_STREAM, true);
  span.setAttribute(
    S.ATTR_GEN_AI_RESPONSE_TIME_TO_FIRST_CHUNK,
    Math.max(0, performance.now() - startedAt) / 1000,
  );
}
const OUTPUT_TYPE_BY_MODALITY: Record<string, string> = {
  text: 'text',
  image: 'image',
  audio: 'speech',
};
function tool(value: unknown, google = false): GenAiPart {
  const name = text(get(value, 'name'));
  const id = text(get(value, 'call_id') ?? get(value, 'id'));
  return {
    type: 'tool_call',
    ...(name === undefined ? {} : { name }),
    ...(id === undefined ? {} : { id }),
    arguments: get(value, google ? 'args' : 'arguments') ?? get(value, 'input'),
  };
}
function toolResult(value: unknown): GenAiPart {
  const id = text(get(value, 'call_id'));
  return {
    type: 'tool_call_response',
    ...(id === undefined ? {} : { id }),
    response: get(value, 'output'),
  };
}

const MIME_KEYS = ['mime_type', 'media_type'];
const DATA_KEYS = ['data', 'base64', 'bytes'];
const REFERENCE_KEYS = [
  'url',
  'image_url',
  'file_data',
  'file_url',
  'uri',
  'file_uri',
];
const NESTED_KEYS = [
  'source',
  'inline_data',
  'file_data',
  'image',
  'document',
  'video',
  's3Location',
];
const MIME_BY_FORMAT: Record<string, string> = {
  gif: 'image/gif',
  jpeg: 'image/jpeg',
  jpg: 'image/jpeg',
  mp3: 'audio/mpeg',
  pdf: 'application/pdf',
  png: 'image/png',
  wav: 'audio/wav',
  webp: 'image/webp',
};

const MAX_NESTING = 3;

function field(source: unknown, keys: readonly string[]): string | undefined {
  for (const key of keys) {
    const value = text(get(source, key));
    if (value !== undefined) return value;
  }
  return undefined;
}
function nested(source: unknown): unknown {
  for (const key of [text(get(source, 'type')), ...NESTED_KEYS]) {
    if (key === undefined) continue;
    const value = get(source, key);
    if (value !== undefined && value !== null) return value;
  }
  return undefined;
}

// Read one provider media block into Media.
export function media(block: unknown): Media {
  let source = block;
  let mime: string | undefined;
  for (let depth = 0; depth < MAX_NESTING; depth++) {
    mime ??=
      field(source, MIME_KEYS) ??
      MIME_BY_FORMAT[field(source, ['format']) ?? ''];
    const inner = nested(source);
    if (typeof inner === 'string')
      return Media.parse(inner, mime) ?? new Media({ mimeType: mime });
    if (inner === undefined) break;
    source = inner;
  }
  for (const key of DATA_KEYS) {
    const raw = get(source, key);
    const found = isBytes(raw)
      ? Media.fromBytes(raw, mime)
      : typeof raw === 'string'
        ? Media.fromBase64(raw, mime)
        : undefined;
    if (raw !== undefined && raw !== null)
      return found ?? new Media({ mimeType: mime });
  }
  const reference = field(source, REFERENCE_KEYS);
  if (reference !== undefined)
    return Media.parse(reference, mime) ?? new Media({ mimeType: mime });
  return new Media({ mimeType: mime });
}

export function reasoning(block: unknown): string | undefined {
  if (get(block, 'thought') === true)
    return text(get(block, 'text')) || undefined;
  const kind = get(block, 'type');
  if (kind === 'thinking' || kind === 'reasoning') {
    const own = text(get(block, kind)) || text(get(block, 'text'));
    if (own) return own;
    for (const key of ['content', 'summary']) {
      const joined = list(get(block, key))
        .map((item) => text(get(item, 'text')))
        .filter(Boolean)
        .join('\n\n');
      if (joined) return joined;
    }
    return undefined;
  }
  const inner = get(block, 'reasoning_content');
  const nested = get(inner ?? block, 'reasoningText') ?? inner;
  return text(get(nested, 'text')) || undefined;
}
export function parts(value: unknown): GenAiPart[] {
  if (typeof value === 'string') return [{ type: 'text', content: value }];
  return list(value).map((block) => {
    const thought = reasoning(block);
    if (thought !== undefined) return { type: 'reasoning', content: thought };
    const t = get(block, 'text');
    if (typeof t === 'string') return { type: 'text', content: t };
    if (
      get(block, 'type') === 'tool_use' ||
      get(block, 'type') === 'function_call'
    )
      return tool(block);
    if (get(block, 'type') === 'function_call_output') return toolResult(block);
    if (get(block, 'functionCall'))
      return tool(get(block, 'functionCall'), true);
    return media(block);
  });
}
export function messages(value: unknown): GenAiMessage[] {
  if (typeof value === 'string') return [{ role: 'user', parts: parts(value) }];
  const items = Array.isArray(value) ? list(value) : [value];
  return items.flatMap((m): GenAiMessage | GenAiMessage[] => {
    if (typeof m === 'string') return { role: 'user', parts: parts(m) };
    if (get(m, 'type') === 'function_call')
      return { role: 'assistant', parts: [tool(m)] };
    if (get(m, 'type') === 'function_call_output')
      return { role: 'tool', parts: [toolResult(m)] };
    if (get(m, 'type') === 'reasoning') {
      const thought = reasoning(m);
      if (!thought) return [];
      return {
        role: 'assistant',
        parts: [{ type: 'reasoning', content: thought }],
      };
    }
    const role = text(get(m, 'role')) ?? 'user';
    const p = parts(get(m, 'content') ?? get(m, 'parts') ?? '');
    const thought =
      text(get(m, 'reasoning_content')) || text(get(m, 'reasoning'));
    if (thought) p.unshift({ type: 'reasoning', content: thought });
    for (const t of list(get(m, 'tool_calls'))) {
      const fn = get(t, 'function');
      p.push(
        tool({
          name: get(fn, 'name'),
          id: get(t, 'id'),
          arguments: get(fn, 'arguments'),
        }),
      );
    }
    return { role: role === 'model' ? 'assistant' : role, parts: p };
  });
}
export class Capture {
  private retained: GenAiMessage[] = [];
  private used = 0;
  private full = false;
  private readonly started = performance.now();
  private streamed = false;
  private tools = new Map<
    string,
    { type: 'tool_call'; name: string; id: string; arguments: string }
  >();
  constructor(
    readonly span: Span,
    readonly policy: ContentPolicy,
    readonly provider: Provider,
    readonly entry: boolean,
  ) {}
  set(key: string, value: unknown) {
    if (Array.isArray(value)) value = list(value);
    if (
      typeof value === 'string' ||
      (typeof value === 'number' && Number.isFinite(value)) ||
      typeof value === 'boolean' ||
      (Array.isArray(value) && value.every((v) => typeof v === 'string'))
    )
      this.span.setAttribute(key, value as AttributeValue);
  }
  content(key: string, value: unknown) {
    const encoded = this.policy.encode(
      value,
      messageShape(key),
      spanBudget(this.span, this.policy, messageShape(key)),
    );
    if (encoded !== undefined) this.span.setAttribute(key, encoded);
  }
  output(value: GenAiMessage[]) {
    if (!value.length) return;
    this.content(S.ATTR_GEN_AI_OUTPUT_MESSAGES, value);
    if (this.entry) this.content(S.ATTR_CONFIDENT_TRACE_OUTPUT, value);
  }
  /** Requested JSON Schema, kept whole or omitted: a truncated schema is invalid. */
  private schema(config: unknown) {
    if (!this.policy.enabled) return;
    const format = get(config, 'response_format');
    const textFormat = get(get(config, 'text'), 'format');
    const outputFormat = get(config, 'output_format');
    const schema =
      get(format, 'type') === 'json_schema'
        ? get(get(format, 'json_schema'), 'schema')
        : get(textFormat, 'type') === 'json_schema'
          ? get(textFormat, 'schema')
          : get(outputFormat, 'type') === 'json_schema'
            ? get(outputFormat, 'schema')
            : (get(config, 'responseJsonSchema') ??
              get(config, 'responseSchema'));
    if (!schema || typeof schema !== 'object') return;
    try {
      const encoded = JSON.stringify(schema);
      if (Buffer.byteLength(encoded) <= this.policy.maxBytes)
        this.span.setAttribute(
          S.ATTR_CONFIDENT_LLM_STRUCTURED_OUTPUT_SCHEMA,
          encoded,
        );
    } catch {
      /* An unserializable schema is omitted. */
    }
  }
  request(value: unknown) {
    this.set(S.ATTR_GEN_AI_REQUEST_MODEL, get(value, 'model'));
    const config =
      this.provider === 'google_genai' ? get(value, 'config') : value;
    for (const [attr, keys] of [
      [S.ATTR_GEN_AI_REQUEST_TEMPERATURE, ['temperature']],
      [S.ATTR_GEN_AI_REQUEST_TOP_P, ['top_p', 'topP']],
      [S.ATTR_GEN_AI_REQUEST_TOP_K, ['top_k', 'topK']],
      [
        S.ATTR_GEN_AI_REQUEST_MAX_TOKENS,
        [
          'max_completion_tokens',
          'max_output_tokens',
          'max_tokens',
          'maxOutputTokens',
        ],
      ],
      [
        S.ATTR_GEN_AI_REQUEST_STOP_SEQUENCES,
        ['stop', 'stop_sequences', 'stopSequences'],
      ],
    ] as const)
      for (const key of keys) {
        const v = get(config, key);
        if (v !== undefined) {
          this.set(attr, v);
          break;
        }
      }
    const format =
      get(get(config, 'response_format'), 'type') ??
      get(get(get(config, 'text'), 'format'), 'type');
    const mime = get(config, 'responseMimeType');
    const modalities = list(
      get(config, 'modalities') ?? get(config, 'responseModalities'),
    );
    const modality =
      modalities.length === 1 && typeof modalities[0] === 'string'
        ? OUTPUT_TYPE_BY_MODALITY[modalities[0].toLowerCase()]
        : undefined;
    this.set(
      S.ATTR_GEN_AI_OUTPUT_TYPE,
      modality ??
        (format === 'json_object' ||
        format === 'json_schema' ||
        mime === 'application/json'
          ? 'json'
          : format === 'text' || mime === 'text/plain'
            ? 'text'
            : undefined),
    );
    this.schema(config);
    if (!this.policy.enabled) return;
    const raw =
      get(value, 'messages') ??
      get(value, 'input') ??
      get(value, 'contents') ??
      [];
    // Google also accepts a list of Part objects as a single user content.
    const input =
      this.provider === 'google_genai' &&
      Array.isArray(raw) &&
      get(list(raw)[0], 'role') === undefined &&
      typeof list(raw)[0] !== 'string'
        ? [{ role: 'user', parts: parts(raw) }]
        : messages(raw);
    this.content(S.ATTR_GEN_AI_INPUT_MESSAGES, input);
    if (this.entry) this.content(S.ATTR_CONFIDENT_TRACE_INPUT, input);
    const system =
      get(value, 'system') ??
      get(value, 'instructions') ??
      get(config, 'systemInstruction');
    if (system !== undefined)
      this.content(
        S.ATTR_GEN_AI_SYSTEM_INSTRUCTIONS,
        parts(get(system, 'parts') ?? system),
      );
  }
  response(value: unknown, captureOutput = true) {
    if (
      (this.provider === 'openrouter' || this.provider === 'portkey') &&
      get(value, 'error')
    )
      this.span.setStatus({ code: 2 });
    this.set(
      S.ATTR_GEN_AI_RESPONSE_ID,
      get(value, 'id') ?? get(value, 'responseId'),
    );
    this.set(
      S.ATTR_GEN_AI_RESPONSE_MODEL,
      get(value, 'model') ?? get(value, 'modelVersion'),
    );
    const usage = get(value, 'usage') ?? get(value, 'usageMetadata');
    const cacheRead = count(
      usage,
      ['prompt_tokens_details', 'cached_tokens'],
      ['input_tokens_details', 'cached_tokens'],
      ['cache_read_input_tokens'],
      ['cachedContentTokenCount'],
    );
    const cacheCreation = count(
      usage,
      ['prompt_tokens_details', 'cache_write_tokens'],
      ['cache_creation_input_tokens'],
    );
    const reasoning = count(
      usage,
      ['completion_tokens_details', 'reasoning_tokens'],
      ['output_tokens_details', 'reasoning_tokens'],
      ['output_tokens_details', 'thinking_tokens'],
      ['thoughtsTokenCount'],
    );
    const inputTokens =
      get(usage, 'input_tokens') ??
      get(usage, 'prompt_tokens') ??
      get(usage, 'promptTokenCount');
    const outputTokens =
      get(usage, 'output_tokens') ??
      get(usage, 'completion_tokens') ??
      get(usage, 'candidatesTokenCount');
    // Totals include the breakdowns: Anthropic reports uncached input apart from
    // cache reads/writes, and Google reports thinking apart from candidates.
    this.set(
      S.ATTR_GEN_AI_USAGE_INPUT_TOKENS,
      this.provider === 'anthropic' && typeof inputTokens === 'number'
        ? inputTokens + (cacheRead ?? 0) + (cacheCreation ?? 0)
        : inputTokens,
    );
    this.set(
      S.ATTR_GEN_AI_USAGE_OUTPUT_TOKENS,
      this.provider === 'google_genai' && typeof outputTokens === 'number'
        ? outputTokens + (reasoning ?? 0)
        : outputTokens,
    );
    this.set(S.ATTR_GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS, cacheRead);
    this.set(S.ATTR_GEN_AI_USAGE_CACHE_CREATION_INPUT_TOKENS, cacheCreation);
    this.set(S.ATTR_GEN_AI_USAGE_REASONING_OUTPUT_TOKENS, reasoning);
    const choices = list(get(value, 'choices') ?? get(value, 'candidates'));
    const reasons = [
      ...choices.map((c) => get(c, 'finish_reason') ?? get(c, 'finishReason')),
      get(value, 'stop_reason'),
    ].filter((r): r is string => typeof r === 'string');
    if (reasons.length)
      this.set(S.ATTR_GEN_AI_RESPONSE_FINISH_REASONS, reasons);
    if (!this.policy.enabled || !captureOutput) return;
    const output =
      this.provider === 'anthropic' && get(value, 'content') !== undefined
        ? [{ role: 'assistant', parts: parts(get(value, 'content')) }]
        : (this.provider === 'openai' || this.provider === 'portkey') &&
            get(value, 'output') !== undefined
          ? messages(get(value, 'output'))
          : choices.flatMap((c) => {
              const message = get(c, 'message') ?? get(c, 'content');
              return message ? messages([message]) : [];
            });
    if (value && typeof value === 'object') frameworkOutputs.set(value, output);
    this.output(output);
  }

  private append(value: unknown): string {
    if (typeof value !== 'string' || this.full) return '';
    const room = Math.max(0, Math.floor(this.policy.maxBytes / 6) - this.used);
    const prefix = value.slice(0, room);
    this.used += prefix.length;
    if (prefix.length < value.length) {
      this.full = true;
      this.set(S.ATTR_CONFIDENT_SPAN_CONTENT_TRUNCATED, true);
    }
    return prefix;
  }
  private deltaTool(key: string, value: unknown) {
    if (!this.tools.has(key)) {
      if (this.tools.size >= 32 || this.full) return;
      this.tools.set(key, {
        type: 'tool_call',
        name: '',
        id: '',
        arguments: '',
      });
    }
    const t = this.tools.get(key)!;
    for (const field of ['name', 'id', 'arguments'] as const)
      t[field] += this.append(get(value, field));
  }
  chunk(value: unknown) {
    if (!this.streamed) {
      this.streamed = true;
      markFirstChunk(this.span, this.started);
    }
    const nested = get(value, 'response') ?? get(value, 'message');
    this.response(nested ?? value, false);
    const delta = get(value, 'delta');
    if (get(delta, 'stop_reason'))
      this.set(S.ATTR_GEN_AI_RESPONSE_FINISH_REASONS, [
        get(delta, 'stop_reason'),
      ]);
    const event = get(value, 'type');
    if (event === 'error' || event === 'response.failed')
      this.span.setStatus({ code: 2 });
    if (!this.policy.enabled || this.full) return;
    const texts: unknown[] = [];
    const thoughts: unknown[] = [];
    if (typeof delta === 'string' && event === 'response.output_text.delta')
      texts.push(delta);
    else if (
      typeof delta === 'string' &&
      (event === 'response.reasoning_summary_text.delta' ||
        event === 'response.reasoning_text.delta')
    )
      thoughts.push(delta);
    else {
      texts.push(get(delta, 'text'));
      thoughts.push(get(delta, 'thinking'));
    }
    for (const c of list(get(value, 'choices'))) {
      const d = get(c, 'delta');
      texts.push(get(d, 'content'));
      thoughts.push(get(d, 'reasoning_content') ?? get(d, 'reasoning'));
      for (const t of list(get(d, 'tool_calls')))
        this.deltaTool(
          `o:${String(get(c, 'index'))}:${String(get(t, 'index'))}`,
          {
            id: get(t, 'id'),
            name: get(get(t, 'function'), 'name'),
            arguments: get(get(t, 'function'), 'arguments'),
          },
        );
    }
    for (const c of list(get(value, 'candidates')))
      for (const p of list(get(get(c, 'content'), 'parts'))) {
        (get(p, 'thought') === true ? thoughts : texts).push(get(p, 'text'));
        if (get(p, 'functionCall')) {
          // Encode each complete Google tool call under the same retention budget.
          const encoded = new ContentPolicy({
            maxContentBytes: this.policy.maxBytes,
            maxNestingDepth: this.policy.maxNestingDepth,
          }).encode(tool(get(p, 'functionCall'), true));
          if (
            encoded &&
            encoded !== '"[truncated]"' &&
            this.append(encoded) === encoded
          )
            this.retained.push({
              role: 'assistant',
              parts: [JSON.parse(encoded) as GenAiPart],
            });
        }
      }
    const block = get(value, 'content_block');
    if (get(block, 'type') === 'text') texts.push(get(block, 'text'));
    if (get(block, 'type') === 'tool_use')
      this.deltaTool(`a:${String(get(value, 'index'))}`, {
        id: get(block, 'id'),
        name: get(block, 'name'),
      });
    if (get(delta, 'partial_json'))
      this.deltaTool(`a:${String(get(value, 'index'))}`, {
        arguments: get(delta, 'partial_json'),
      });
    const item = get(value, 'item');
    if (
      event === 'response.output_item.added' &&
      get(item, 'type') === 'function_call'
    )
      this.deltaTool(`r:${String(get(value, 'output_index'))}`, {
        id: get(item, 'call_id'),
        name: get(item, 'name'),
        arguments: get(item, 'arguments'),
      });
    if (event === 'response.function_call_arguments.delta')
      this.deltaTool(`r:${String(get(value, 'output_index'))}`, {
        arguments: delta,
      });
    for (const [type, values] of [
      ['reasoning', thoughts],
      ['text', texts],
    ] as const)
      for (const t of values) {
        const s = this.append(t);
        if (!s) continue;
        const last = this.retained.at(-1)?.parts[0];
        if (last && 'type' in last && last.type === type) last.content += s;
        else
          this.retained.push({
            role: 'assistant',
            parts: [{ type, content: s }],
          });
      }
    const output = [...this.retained];
    if (this.tools.size)
      output.push({ role: 'assistant', parts: [...this.tools.values()] });
    this.output(output);
  }
}
