export const instrumentationNames = [
  'openai',
  'openrouter',
  'portkey',
  'anthropic',
  'google-genai',
  'vercel-ai',
  'langchain',
  'langgraph',
  'mastra',
  'openai-agents',
  'livekit',
  'google-adk',
  'mcp',
] as const;
export type InstrumentationName = (typeof instrumentationNames)[number];
export type InstrumentationState =
  'enabled' | 'disabled' | 'not observed' | 'unsupported' | 'failed';
export interface InstrumentationStatus {
  readonly hookRegistered: boolean;
  readonly integrations: Readonly<
    Record<InstrumentationName, InstrumentationState>
  >;
}
