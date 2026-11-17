import type { AiApiProtocol, AiProvider } from './api';

export type ProviderPreset = { name: string; url: string; protocol: AiApiProtocol; icon?: string; initials: string };

export const providerPresets: ProviderPreset[] = [
  {name:'OpenAI',url:'https://api.openai.com/v1',protocol:'openai_responses',icon:'openai',initials:'O'},
  {name:'Anthropic',url:'https://api.anthropic.com/v1',protocol:'anthropic',icon:'claude-color',initials:'A'},
  {name:'Google',url:'https://generativelanguage.googleapis.com/v1beta',protocol:'google',icon:'gemini-color',initials:'G'},
  {name:'DeepSeek',url:'https://api.deepseek.com/v1',protocol:'openai_compatible',icon:'deepseek-color',initials:'D'},
  {name:'通义千问',url:'https://dashscope.aliyuncs.com/compatible-mode/v1',protocol:'openai_compatible',icon:'qwen-color',initials:'Q'},
  {name:'Kimi',url:'https://api.moonshot.cn/v1',protocol:'openai_compatible',icon:'kimi-color',initials:'K'},
  {name:'智谱',url:'https://open.bigmodel.cn/api/paas/v4',protocol:'openai_compatible',icon:'zhipu-color',initials:'智'},
  {name:'豆包',url:'https://ark.cn-beijing.volces.com/api/v3',protocol:'openai_compatible',icon:'doubao-color',initials:'豆'},
  {name:'MiniMax',url:'https://api.minimaxi.com/anthropic/v1',protocol:'anthropic',icon:'minimax-color',initials:'M'},
  {name:'xAI',url:'https://api.x.ai/v1',protocol:'openai_compatible',icon:'grok',initials:'X'},
];

export const protocolNames: Record<AiApiProtocol, string> = {
  openai_compatible: 'OpenAI Chat Completions', openai_responses: 'OpenAI Responses',
  anthropic: 'Anthropic Messages', google: 'Google Gemini',
};

export function presetFor(profile: AiProvider) {
  try {
    const host = new URL(profile.base_url).hostname;
    return providerPresets.find(item => new URL(item.url).hostname === host);
  } catch { return undefined; }
}
