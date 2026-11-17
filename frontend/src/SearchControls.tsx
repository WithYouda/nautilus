import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import ComposerDrawer, { ComposerToolsContext } from './ComposerDrawer';
import { ArrowLeft, Check, Code2, Globe2, Search, Settings, Settings2, Sparkles } from 'lucide-react';
import SearchDisclosure from './SearchDisclosure';
import { modelBrand } from './modelBrand';
import type { AiProvider } from './api';
import SearchModeArt from './SearchModeArt';
import { getSearchCatalog, getSearchSettings, interfaceLocale, type SearchCatalogItem, type SearchParameterSchema, type SearchService } from './searchApi';

export type SearchSelection = { mode: 'off' | 'external' | 'native'; service_id?: string; query?: string; parameters?: Record<string, unknown>; ui_locale?: string };
// Capture only at send time; locale is not part of the saved tool choice.
export const freezeSearchSelection = (selection: SearchSelection): SearchSelection => ({ ...structuredClone(selection), ...(selection.mode === 'external' ? { ui_locale: interfaceLocale() } : {}) });
const nativeKinds = new Set(['google', 'openai_responses', 'anthropic']);
const label = (schema: SearchParameterSchema, key: string) => schema.title || key;
function Parameters({ schema, value, onChange, disabled }: { schema?: SearchParameterSchema | null; value: Record<string, unknown>; onChange: (value: Record<string, unknown>) => void; disabled?: boolean }) {
  const entries = Object.entries(schema?.properties ?? {}).filter(([key]) => !['query', 'url', 'urls'].includes(key));
  if (!entries.length) return <p className="form-hint">此服务没有额外搜索参数。</p>;
  return <div className="search-parameter-grid">{entries.map(([key, definition]) => {
    const raw = value[key] ?? definition.default;
    const update = (next: unknown) => { const copy = { ...value }; if (next === '' || next === undefined) delete copy[key]; else copy[key] = next; onChange(copy); };
    const type = Array.isArray(definition.type) ? definition.type.find((x) => x !== 'null') : definition.type;
    return <label className="field" key={key}><span>{label(definition, key)}{schema?.required?.includes(key) ? ' *' : ''}</span>
      {definition.enum ? <select disabled={disabled} value={String(raw ?? '')} onChange={(event) => update(event.target.value)}><option value="">使用默认值</option>{definition.enum.map((option) => <option key={String(option)} value={String(option)}>{String(option)}</option>)}</select>
        : type === 'boolean' ? <select disabled={disabled} value={raw === undefined ? '' : String(raw)} onChange={(event) => update(event.target.value === '' ? '' : event.target.value === 'true')}><option value="">使用默认值</option><option value="true">是</option><option value="false">否</option></select>
        : type === 'array' ? <textarea disabled={disabled} value={Array.isArray(raw) ? raw.join('\n') : ''} onChange={(event) => update(event.target.value.trim() ? event.target.value.split(/[\n,]/).map((x) => x.trim()).filter(Boolean) : '')} placeholder="每行一个值" rows={3} />
        : <input disabled={disabled} type={type === 'integer' || type === 'number' ? 'number' : 'text'} min={definition.minimum} max={definition.maximum} step={type === 'integer' ? 1 : 'any'} value={raw == null ? '' : String(raw)} onChange={(event) => update(event.target.value === '' ? '' : type === 'integer' || type === 'number' ? Number(event.target.value) : event.target.value)} />}
      {definition.description && <small className="form-hint">{definition.description}</small>}
    </label>;
  })}</div>;
}
export { Parameters as SearchParameters };
export function ActiveSearchButton({ mode, disabled, onDisable }: {
  mode: SearchSelection['mode']; disabled: boolean; onDisable: () => void;
}) {
  if (mode === 'off') return null;
  const label = mode === 'native' ? '内置搜索' : '外部搜索';
  return <button type="button" className="active-search-button" aria-label={`关闭${label}`} title={`关闭${label}`} disabled={disabled} onClick={onDisable}><Globe2 size={15} />{label}</button>;
}

export default function SearchControls({ value, onChange, disabled, providerKind, modelId, modelDisplayName, provider, onOpenSettings, onReset, overridden, publicQuery = '', onPublicQueryChange }: { value: SearchSelection; onChange: (value: SearchSelection) => void; disabled?: boolean; providerKind?: string; modelId?: string | null; modelDisplayName?: string | null; provider?: AiProvider | null; onOpenSettings?: () => void; onReset?: () => void; overridden?: boolean; publicQuery?: string; onPublicQueryChange?: (value: string) => void }) {
  const inMore = useContext(ComposerToolsContext) !== null;
  const [services, setServices] = useState<SearchService[]>([]);
  const [catalog, setCatalog] = useState<SearchCatalogItem[]>([]);
  const [defaultId, setDefaultId] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const lastExternalId = useRef<string | undefined>(undefined);
  const lastExternalParameters = useRef<Record<string, unknown> | undefined>(undefined);
  useEffect(() => {
    let active = true;
    const load = async () => {
      try { const [settings, kinds] = await Promise.all([getSearchSettings(), getSearchCatalog()]); if (active) { setServices(settings.services); setCatalog(kinds); setDefaultId(settings.selected_service_id); setError(''); } }
      catch { if (active) setError('无法读取搜索服务设置。'); }
    };
    void load(); window.addEventListener('nautilus:search-settings-changed', load);
    return () => { active = false; window.removeEventListener('nautilus:search-settings-changed', load); };
  }, []);
  const selectedId = value.service_id ?? defaultId ?? '';
  const service = services.find((entry) => entry.id === selectedId);
  const definition = useMemo(() => catalog.find((entry) => entry.kind === service?.kind), [catalog, service?.kind]);
  const brand = modelBrand([modelId, modelDisplayName].join(' '), provider ?? undefined, providerKind);
  let officialDeepSeek = false;
  try { officialDeepSeek = new URL(provider?.base_url ?? '').origin === 'https://api.deepseek.com'; } catch { /* Provider not loaded yet. */ }
  const nativeAllowed = officialDeepSeek ? modelId === 'deepseek-flash' ||
    (providerKind === 'openai_responses' && modelId === 'deepseek-v4-pro') : nativeKinds.has(providerKind ?? '');
  const close = () => { setOpen(false); triggerRef.current?.focus(); };
  const toggle = () => setOpen(previous => !previous);
  const changeMode = (mode: SearchSelection['mode']) => {
    if (value.mode === 'external') { lastExternalId.current = value.service_id; lastExternalParameters.current = value.parameters; }
    if (mode === 'off' || mode === 'native') { onChange({ mode }); return; }
    const serviceId = value.mode === 'external' ? value.service_id : lastExternalId.current ?? defaultId ?? undefined;
    onChange({ mode: 'external', service_id: serviceId, parameters: serviceId === lastExternalId.current ? lastExternalParameters.current : undefined });
  };
  const chooseService = (id: string) => {
    onChange({ mode: 'external', service_id: id, parameters: id === value.service_id ? value.parameters : undefined });
    lastExternalId.current = id;
    lastExternalParameters.current = id === value.service_id ? value.parameters : undefined;
  };
  const triggerLabel = value.mode === 'off' ? '联网搜索：关闭' : value.mode === 'native' ? '联网搜索：模型内置' : `联网搜索：${service?.name ?? '请选择服务'}`;
  return <div className="search-controls">
    <button ref={triggerRef} type="button" className={`search-picker-trigger ${value.mode !== 'off' ? 'is-active' : ''}`} aria-label={triggerLabel} title={triggerLabel} aria-haspopup="dialog" aria-expanded={open} disabled={disabled} onClick={toggle}>
      {value.mode === 'native' ? <Sparkles size={17} /> : value.mode === 'external' ? <Globe2 size={17} /> : <Search size={17} />}
      {inMore && <span>联网搜索<small>{value.mode === 'off' ? '关闭' : value.mode === 'native' ? '模型内置' : service?.name ?? '选择服务'}</small></span>}
    </button>
    <ComposerDrawer open={open} onClose={close} title="联网搜索选择" className="search-drawer" layerClassName="search-drawer-layer" swipeFromContent><div className="search-picker-panel search-surface">
      <div className="search-picker-header"><button type="button" className="search-picker-icon-button" aria-label={inMore ? '返回更多功能' : '返回上一级'} onClick={close}><ArrowLeft size={21} /></button><h2>联网搜索</h2>{onReset && <button type="button" className="search-picker-icon-button" disabled={disabled || !overridden} aria-label="恢复默认联网方式" title="恢复默认联网方式" onClick={onReset}><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4.4 10a8 8 0 1 1 .5 6.2M4 4.9v5.7h5.7"/></svg></button>}<button type="button" className="search-picker-icon-button" aria-label="搜索设置" disabled={disabled} onClick={() => { onOpenSettings ? onOpenSettings() : window.dispatchEvent(new Event('nautilus:open-search-settings')); }}><Settings size={21} /></button></div>
      {error && <p className="form-error" role="alert">{error}</p>}
      {value.mode === 'native' && !nativeAllowed && <p className="form-error">当前模型不支持内置搜索，请选择其他联网方式或关闭。</p>}
      <div className="search-picker-options" role="group" aria-label="本轮搜索模式">
        {(['off','native','external'] as const).map(mode => <button key={mode} type="button" aria-pressed={value.mode === mode}
          className={value.mode === mode ? 'is-active' : ''} disabled={disabled || (mode === 'native' && !nativeAllowed)}
          onClick={() => changeMode(mode)}>{({off:'关闭',native:'模型内置',external:'外部服务'})[mode]}</button>)}
      </div>
      <div className="search-mode-hero"><h3>{{off:'关闭联网',native:'模型内置',external:'外部服务'}[value.mode]}</h3>
        <SearchModeArt mode={value.mode} brand={brand} modelName={modelDisplayName || modelId}/></div>
      <div hidden={value.mode !== 'external'}>
      <div className="search-picker-services"><div className="search-picker-section-title"><strong>搜索服务</strong>{definition && <span>{definition.supports_scrape ? '搜索 · 网页读取' : '搜索'}</span>}</div>
        {value.mode === 'external' && value.service_id && !service && <p className="form-error">所选服务已不存在，请重新选择。</p>}
        {services.length ? <div className="search-picker-service-list">{services.map((item) => <button type="button" disabled={disabled} aria-pressed={item.id === selectedId} key={item.id} className={item.id === selectedId ? 'is-active' : ''} onClick={() => chooseService(item.id)}><span className="search-picker-service-mark" aria-hidden="true">{item.kind === 'bing' ? <Globe2 size={20} /> : item.kind === 'custom_js' ? <Code2 size={20} /> : item.kind === 'tavily' ? 't' : item.kind === 'exa' ? 'e' : (catalog.find(row => row.kind === item.kind)?.label ?? item.kind).slice(0, 1)}</span><strong>{item.name}</strong>{item.id === selectedId && <Check className="search-picker-check" size={11} />}</button>)}</div> : <p className="form-hint">还没有配置搜索服务。请打开搜索设置添加。</p>}
        {service && definition && Object.keys(definition.search_parameters?.properties ?? {}).some(key => key !== 'query') && <SearchDisclosure key={service.id} className="search-advanced-disclosure" icon={<Settings2 size={19} />} title="高级参数" hint={Object.keys(value.parameters ?? {}).length ? `已调整 ${Object.keys(value.parameters ?? {}).length} 项` : '按需调整'}><Parameters schema={definition.search_parameters} value={value.parameters ?? {}} onChange={(parameters) => { onChange({ ...value, parameters }); lastExternalParameters.current = parameters; }} disabled={disabled} /></SearchDisclosure>}
      </div>
      {onPublicQueryChange && <SearchDisclosure className="search-query-disclosure" defaultOpen icon={<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round"><path d="M4 5h16M4 11h10M4 17h7m5-2 2 5 3-8" /></svg>} title="指定检索词" hint="可选"><label className="field search-public-query"><span className="visually-hidden">指定检索词</span><textarea rows={2} value={publicQuery} disabled={disabled} onChange={event => onPublicQueryChange(event.target.value)} placeholder="输入本轮检索词" /></label></SearchDisclosure>}
      </div>
    </div></ComposerDrawer>
  </div>;
}
