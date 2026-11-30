import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Cpu, Search, Settings, Star } from 'lucide-react';
import { getModelAbilitySpecs, getProviderConnection, type AiProvider, type AbilityFlags, type AbilitySpecs, type ModelOptions } from './api';
import { ModelCardContent, modelProperties, resolveAbilities } from './ProviderModelForm';
import type { ModelControlState } from './ModelControl';
import ComposerDrawer from './ComposerDrawer';

import { modelBrand } from './modelBrand';

export default function ConversationModelPicker({ control, providers, disabled, contextKey, onPrepare, onProviderOpen, onConfigure, runningModel }: {
  runningModel?: string; onProviderOpen: () => void; onConfigure: () => void; control: ModelControlState; providers: AiProvider[]; disabled: boolean; contextKey: string; onPrepare: () => Promise<string>;
}) {
  const [open, setOpen] = useState(false), [query, setQuery] = useState(''), [target, setTarget] = useState(''), [error, setError] = useState('');
  const trigger = useRef<HTMLButtonElement>(null), epoch = useRef(0);
  const close = useCallback(() => { epoch.current++; setOpen(false); }, []);
  useEffect(() => { close(); setTarget(''); }, [contextKey, close]);
  useEffect(() => () => { epoch.current++; }, []);
  const [attributes, setAttributes] = useState<Record<string, ModelOptions>>({});
  const [favorites, setFavorites] = useState<Record<string, string[]>>({});
  const [flipped, setFlipped] = useState(false);
  useEffect(() => {
    if (!open) return;
    let live = true;
    const enabled = providers.filter(p => p.enabled);
    const favoriteGroups = enabled.map(p => {
      try { return [p.id, JSON.parse(localStorage.getItem('nautilus.probe-picker.' + p.id) ?? '{}').favorites ?? []]; }
      catch { return [p.id, []]; }
    });
    setFavorites(Object.fromEntries(favoriteGroups));
    void (async () => {
      const specs: AbilitySpecs = await getModelAbilitySpecs().catch(() => ({}));
      const groups = await Promise.all(enabled.map(async provider => {
        const saved = (await getProviderConnection(provider.id).catch(() => null))?.model_options ?? {};
        return (provider.models ?? []).map(item => {
          const original = saved[item.model_id];
          const base = original ?? modelProperties(item.model_id, item);
          const spec = specs[item.model_id];
          const flags: AbilityFlags = spec?.protocols.includes(base.route?.protocol ?? provider.api_protocol ?? 'openai_compatible') ? {...spec} : {};
          if (!original && typeof item.capabilities.supports_reasoning === 'boolean') flags.reasoning = item.capabilities.supports_reasoning;
          const overrides = original && !original.ability_overrides ? { tools: original.abilities.includes('tools'), reasoning: original.abilities.includes('reasoning') } : base.ability_overrides ?? {};
          return [item.id, {...base, abilities: resolveAbilities(flags, overrides)}];
        });
      }));
      if (live) setAttributes(Object.fromEntries(groups.flat()));
    })();
    return () => { live = false; };
  }, [open, providers]);
  function toggleFavorite(provider: string, id: string) {
    const key = 'nautilus.probe-picker.' + provider;
    try {
      const prefs = JSON.parse(localStorage.getItem(key) ?? '{}');
      const ids: string[] = Array.isArray(prefs.favorites) ? prefs.favorites : [];
      const next = ids.includes(id) ? ids.filter(it => it !== id) : [...ids, id];
      localStorage.setItem(key, JSON.stringify({...prefs, favorites: next}));
      setFavorites(previous => ({...previous, [provider]: next}));
    } catch { setError('常用模型未能保存。'); }
  }
  const config = control.config;
  const ready = target && config?.scope_kind === 'conversation' && config.scope_id === target && !control.busy && !disabled;
  const model = config?.effective;
  const brand = modelBrand([model?.model_id, model?.model_display_name].join(' '), providers.find(p => p.id === model?.provider_profile_id), model?.provider_kind);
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
      if (request === epoch.current) { setFlipped(true); close(); trigger.current?.focus(); }
    } catch (reason) { if (request === epoch.current) setError(reason instanceof Error ? reason.message : '模型切换失败'); }
  }
  const groups = providers.filter(p => p.enabled).map(provider => ({ provider, models: (provider.models ?? []).filter(m => m.enabled && `${provider.display_name} ${attributes[m.id]?.name ?? ''} ${m.display_name} ${m.model_id}`.toLocaleLowerCase().includes(query.toLocaleLowerCase())) })).filter(g => g.models.length);
  const pinned = groups.flatMap(({provider, models}) => models.filter(item => favorites[provider.id]?.includes(item.model_id)).map(item => ({provider, item})));
  return <>
    <button ref={trigger} className={'conversation-model-trigger' + (flipped ? ' is-flipped' : '')} onAnimationEnd={() => setFlipped(false)} type="button" aria-label="选择对话模型" title={[model?.provider_display_name, model?.model_display_name ?? model?.model_id].filter(Boolean).join(' · ')} aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={() => void show()}>{brand ? <img src={'/model-icons/' + brand + '.svg'} data-model-brand={brand} alt=""/> : <Cpu size={20}/>}</button>
    <ComposerDrawer open={open} onClose={close} title="选择对话模型" className="model-drawer room-model-deck" layerClassName="room-model-layer">
      <header className="deck-head"><h3>选择模型</h3><button type="button" className="deck-gear-btn" aria-label="模型提供方" onClick={() => { close(); onProviderOpen(); }}><Settings size={19}/></button></header>
      <label className="deck-search"><Search size={16}/><input type="search" aria-label="搜索模型或提供方" placeholder="搜索模型或提供方" value={query} onChange={event => setQuery(event.target.value)}/></label>
      <div className="deck-scroll">
        {!query && pinned.length > 0 && <section><h4>常用模型</h4><div className="pin-grid">{pinned.map(({provider,item}) => {
          const logo = modelBrand(item.model_id,provider);
          return <button key={item.id} type="button" disabled={!ready} onClick={() => void choose(provider.id,item.id)}>{logo ? <img alt="" src={'/model-icons/' + logo + '.svg'}/> : <Cpu size={18}/>}<span><strong>{attributes[item.id]?.name || item.display_name || item.model_id}</strong><small>{provider.display_name}</small></span></button>;
        })}</div></section>}
        {groups.map(({provider,models}) => <section key={provider.id}><h4>{provider.display_name}</h4><div className="deck-group">{models.map(item => {
          const selected = model?.provider_profile_id === provider.id && model.provider_model_id === item.id;
          const favorite = favorites[provider.id]?.includes(item.model_id);
          return <div className={'deck-row' + (selected ? ' is-selected' : '')} key={item.id}>
            <button type="button" className="deck-pick" disabled={!ready} aria-pressed={selected} onClick={() => void choose(provider.id,item.id)}>
              <ModelCardContent id={item.model_id} options={attributes[item.id] ?? modelProperties(item.model_id,item)} brand={modelBrand(item.model_id,provider) ?? undefined}/>{selected && <Check size={17}/>}
            </button>
            <button className="deck-star" type="button" aria-pressed={!!favorite} aria-label={(favorite ? '取消收藏 ' : '收藏 ') + (item.display_name || item.model_id)} onClick={() => toggleFavorite(provider.id,item.model_id)}><Star size={15} fill={favorite ? 'currentColor' : 'none'}/></button>
          </div>;
        })}</div></section>)}
        {!groups.length && <p>没有匹配的可用模型</p>}
        <div className="deck-options"><button type="button" disabled={!ready} onClick={() => void choose(null, null)}>沿用上级设置{!control.saved?.override.model && <Check size={15}/>}</button>
        <button type="button" disabled={!ready} onClick={() => { close(); onConfigure(); }}>对话配置</button></div>
        {runningModel && <p className="form-hint">当前回答由 {runningModel} 生成。切换后用于下一条回答。</p>}
        {error && <p role="alert">{error}</p>}
      </div>
    </ComposerDrawer>
  </>;
}
