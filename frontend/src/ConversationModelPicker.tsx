import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Cpu, Search } from 'lucide-react';
import type { AiProvider, ModelEffective } from './api';
import type { ModelControlState } from './ModelControl';
import DialogPortal from './DialogPortal';
import useChatPopover from './useChatPopover';

// Brand glyphs from LobeHub Icons (MIT); see public/model-icons/LICENSE.
function modelBrand(model: ModelEffective | undefined, providers: AiProvider[]) {
  const match = (name: string) => {
    if (/deepseek|深度求索/.test(name)) return 'deepseek-color';
    if (/claude|anthropic/.test(name)) return 'claude-color';
    if (/gemini|gemma|google/.test(name)) return 'gemini-color';
    if (/qwen|通义|千问/.test(name)) return 'qwen-color';
    if (/kimi|moonshot|月之暗面/.test(name)) return 'kimi-color';
    if (/grok|xai|x\.ai/.test(name)) return 'grok';
    if (/gpt|chatgpt|openai|^o[134](?:-|$)/.test(name)) return 'openai';
    return null;
  };
  const byModel = match(`${model?.model_id ?? ''} ${model?.model_display_name ?? ''}`.toLowerCase());
  if (byModel) return byModel;
  const provider = providers.find(item => item.id === model?.provider_profile_id);
  return match(`${provider?.display_name ?? ''} ${provider?.base_url ?? ''}`.toLowerCase())
    ?? (model?.provider_kind === 'google' ? 'gemini-color' : model?.provider_kind === 'anthropic' ? 'claude-color' : null);
}

export default function ConversationModelPicker({ control, providers, disabled, contextKey, onPrepare }: {
  control: ModelControlState; providers: AiProvider[]; disabled: boolean; contextKey: string; onPrepare: () => Promise<string>;
}) {
  const [open, setOpen] = useState(false), [query, setQuery] = useState(''), [target, setTarget] = useState(''), [error, setError] = useState('');
  const trigger = useRef<HTMLButtonElement>(null), panel = useRef<HTMLElement>(null), epoch = useRef(0);
  const close = useCallback(() => { epoch.current++; setOpen(false); }, []);
  const position = useChatPopover(open, trigger, panel, close, true);
  useEffect(() => { close(); setTarget(''); }, [contextKey, close]);
  useEffect(() => () => { epoch.current++; }, []);
  const config = control.config;
  const ready = target && config?.scope_kind === 'conversation' && config.scope_id === target && !control.busy && !disabled;
  const model = config?.effective;
  const brand = modelBrand(model, providers);
  async function show() {
    if (open) { close(); return; }
    const request = ++epoch.current; setOpen(true); setQuery(''); setError(''); setTarget('');
    try { const id = await onPrepare(); if (epoch.current === request) setTarget(id); }
    catch (reason) { if (epoch.current === request) setError(reason instanceof Error ? reason.message : '无法准备当前对话'); }
  }
  async function choose(provider: string | null, id: string | null) {
    if (!ready || !control.saved) return;
    const request = epoch.current;
    try {
      await control.save({ ...control.saved.override, model: provider && id ? { provider_profile_id: provider, provider_model_id: id } : null, reasoning: null, reasoning_model: null }, false);
      if (request === epoch.current) { close(); trigger.current?.focus(); }
    } catch (reason) { if (request === epoch.current) setError(reason instanceof Error ? reason.message : '模型切换失败'); }
  }
  const groups = providers.filter(p => p.enabled).map(provider => ({ provider, models: (provider.models ?? []).filter(m => m.enabled && `${provider.display_name} ${m.display_name} ${m.model_id}`.toLocaleLowerCase().includes(query.toLocaleLowerCase())) })).filter(g => g.models.length);
  return <>
    <button ref={trigger} className="conversation-model-trigger" type="button" aria-label="选择对话模型" title={[model?.provider_display_name, model?.model_display_name ?? model?.model_id].filter(Boolean).join(' · ')} aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={() => void show()}><>{brand ? <img src={`/model-icons/${brand}.svg`} data-model-brand={brand} alt="" aria-hidden="true"/> : <Cpu size={20} aria-hidden="true"/>}</></button>
    {open && <DialogPortal><div className="conversation-model-backdrop" onPointerDown={event => { if (event.target === event.currentTarget) close(); }}><section ref={panel} tabIndex={-1} role="dialog" aria-label="选择对话模型" className="conversation-model-picker chat-light-panel" style={position}>
      <h3>选择模型</h3>
      <label className="model-picker-search"><Search size={17}/><input type="search" aria-label="搜索模型或供应商" placeholder="搜索模型或供应商" value={query} onChange={event => setQuery(event.target.value)}/></label>
      <div className="model-picker-list"><button type="button" disabled={!ready} onClick={() => void choose(null, null)}>沿用上级设置{!control.saved?.override.model && <Check size={16}/>}</button>
      {groups.map(({ provider, models }) => <section key={provider.id}><h4>{provider.display_name}</h4>{models.map(item => <button key={item.id} type="button" disabled={!ready} aria-pressed={model?.provider_profile_id === provider.id && model.provider_model_id === item.id} onClick={() => void choose(provider.id, item.id)}><span>{item.display_name || item.model_id}{item.display_name !== item.model_id && <small>{item.model_id}</small>}</span>{model?.provider_profile_id === provider.id && model.provider_model_id === item.id && <Check size={17}/>}</button>)}</section>)}
      {!groups.length && <p>没有匹配的可用模型</p>}</div>
      {error && <p role="alert">{error}</p>}
    </section></div></DialogPortal>}
  </>;
}
