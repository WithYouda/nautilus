import type { AiProvider } from './api';

// Brand glyphs from LobeHub Icons (MIT); see public/model-icons/LICENSE.
export function modelBrand(model: string | null | undefined, provider?: Pick<AiProvider, 'display_name' | 'base_url' | 'api_protocol'>, protocol?: string | null) {
  const match = (name: string) => {
    if (/deepseek|深度求索/.test(name)) return 'deepseek-color';
    if (/claude|anthropic/.test(name)) return 'claude-color';
    if (/gemini|gemma|google/.test(name)) return 'gemini-color';
    if (/qwen|通义|千问/.test(name)) return 'qwen-color';
    if (/kimi|moonshot|月之暗面/.test(name)) return 'kimi-color';
    if (/glm|zhipu|智谱/.test(name)) return 'zhipu-color';
    if (/doubao|豆包/.test(name)) return 'doubao-color';
    if (/minimax/.test(name)) return 'minimax-color';
    if (/grok|xai|x\.ai/.test(name)) return 'grok';
    if (/gpt|chatgpt|openai|^o[134](?:-|$)/.test(name)) return 'openai';
    return null;
  };
  const byModel = match((model ?? '').toLowerCase());
  if (byModel) return byModel;
  return match(`${provider?.display_name ?? ''} ${provider?.base_url ?? ''}`.toLowerCase())
    ?? (protocol === 'google' ? 'gemini-color' : protocol === 'anthropic' ? 'claude-color' : null);
}
