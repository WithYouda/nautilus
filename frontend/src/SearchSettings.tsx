import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type DragEvent } from 'react';
import { ArrowDown, ArrowLeft, ArrowUp, ArrowUpDown, Check, ChevronRight, Code2, ExternalLink, Eye, EyeOff, Globe2, Plus, Trash2 } from 'lucide-react';
import ComposerDrawer from './ComposerDrawer';
import SearchDisclosure from './SearchDisclosure';
import SearchResults, { type SearchTrace } from './SearchResults';
import { SearchParameters } from './SearchControls';
import { getSearchCatalog, getSearchSettings, putSearchSettings, testSearchService, testSearchScrape, interfaceLocale, type SearchCatalogItem, type SearchServiceDraft, type SearchSettingsDraft, type SearchField } from './searchApi';

const initial: SearchSettingsDraft = { revision: 0, services: [], selected_service_id: null, result_size: 10, timeout_seconds: 30, max_requests: 3, knowledge_max_requests: 4 };
const limitFields = [{ key: 'result_size', label: '结果数', min: 1, max: 50 }, { key: 'timeout_seconds', label: '超时秒数', min: 5, max: 120 }, { key: 'max_requests', label: '每轮外部检索次数', min: 1, max: undefined }, { key: 'knowledge_max_requests', label: '每轮知识库读取次数', min: 1, max: undefined }] as const;
function newServiceId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
const fresh = (item: SearchCatalogItem): SearchServiceDraft => ({ id: newServiceId(), kind: item.kind, name: item.label, options: Object.fromEntries(item.fields.filter(field => field.type !== 'secret').map(field => [field.key, field.default ?? (field.type === 'boolean' ? false : '')])), has_secrets: {}, masked_secrets: {}, secret_updates: {} });
function ServiceMark({ kind, label }: { kind: string; label: string }) {
  return <span className={`search-service-mark search-service-mark--${kind}`} aria-hidden="true">{kind === 'bing' ? <Globe2 size={23} /> : kind === 'custom_js' ? <Code2 size={23} /> : label.slice(0, 1)}</span>;
}
function Capabilities({ item, isDefault = false }: { item?: SearchCatalogItem; isDefault?: boolean }) {
  return <span className="search-capabilities"><span>搜索</span>{item?.supports_scrape && <span>网页读取</span>}{isDefault && <span className="is-default">默认</span>}</span>;
}

export default function SearchSettings({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [catalog, setCatalog] = useState<SearchCatalogItem[]>([]);
  const [draft, setDraft] = useState<SearchSettingsDraft>(initial);
  const [baseline, setBaseline] = useState<SearchSettingsDraft>(initial);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false), [addKind, setAddKind] = useState('');
  const [ordering, setOrdering] = useState(false), [direction, setDirection] = useState('forward');
  const [loading, setLoading] = useState(false), [saving, setSaving] = useState(false), [testing, setTesting] = useState(false);
  const [error, setError] = useState('');
  const [query, setQuery] = useState(''), [url, setUrl] = useState('');
  const [parameters, setParameters] = useState<Record<string, unknown>>({});
  const [scrapeParameters, setScrapeParameters] = useState<Record<string, unknown>>({});
  const [trace, setTrace] = useState<SearchTrace | null>(null);
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [dragId, setDragId] = useState<string | null>(null);
  const body = useRef<HTMLDivElement>(null), heading = useRef<HTMLHeadingElement>(null);
  const listScroll = useRef(0), rowPositions = useRef(new Map<string, number>());
  const selected = draft.services.find(item => item.id === selectedId);
  const definition = catalog.find(item => item.kind === selected?.kind);
  const dirty = JSON.stringify(draft) !== JSON.stringify(baseline);
  const busy = saving || testing;
  useEffect(() => { setParameters({}); setScrapeParameters({}); setTrace(null); setRevealed({}); }, [selectedId]);
  useLayoutEffect(() => {
    if (body.current) body.current.scrollTop = selectedId ? 0 : listScroll.current;
    if (open) heading.current?.focus({ preventScroll: true });
  }, [selectedId, open]);
  useLayoutEffect(() => {
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) body.current?.querySelectorAll<HTMLElement>('[data-service-id]').forEach(node => {
      const previous = rowPositions.current.get(node.dataset.serviceId!);
      if (previous !== undefined) {
        const distance = previous - node.getBoundingClientRect().y;
        if (distance) node.animate([{ transform: `translateY(${distance}px)` }, { transform: 'translateY(0)' }], { duration: 240, easing: 'cubic-bezier(.2,.8,.2,1)' });
      }
    });
    rowPositions.current.clear();
  }, [draft.services]);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true); setError(''); setSelectedId(null); setAddOpen(false); setOrdering(false); listScroll.current = 0;
    void Promise.all([getSearchCatalog(), getSearchSettings()]).then(([items, settings]) => {
      if (!active) return;
      const next: SearchSettingsDraft = { ...settings, services: settings.services.map(service => ({ ...service, secret_updates: {} })) };
      setCatalog(items); setDraft(structuredClone(next)); setBaseline(structuredClone(next)); setAddKind(items[0]?.kind ?? ''); setTrace(null);
    }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : '加载搜索设置失败。'); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open]);
  const update = (id: string, change: (service: SearchServiceDraft) => SearchServiceDraft) => setDraft(current => ({ ...current, services: current.services.map(service => service.id === id ? change(service) : service) }));
  const close = () => {
    if (busy) return;
    if (dirty && !window.confirm('放弃尚未保存的搜索设置？')) return;
    setRevealed({}); setTrace(null); setAddOpen(false); onClose();
  };
  const back = () => { if (busy) return; if (selectedId) { setDirection('back'); setSelectedId(null); } else close(); };
  const edit = (id: string) => { listScroll.current = body.current?.scrollTop ?? 0; setDirection('forward'); setSelectedId(id); setError(''); };
  const add = () => {
    const item = catalog.find(entry => entry.kind === addKind); if (!item) return;
    const service = fresh(item); setDraft(current => ({ ...current, services: [service, ...current.services] }));
    setAddOpen(false); edit(service.id);
  };
  const remove = (id: string) => {
    if (!window.confirm(`移除搜索服务“${selected?.name ?? ''}”？保存设置后生效。`)) return;
    setDraft(current => ({ ...current, services: current.services.filter(service => service.id !== id), selected_service_id: current.selected_service_id === id ? null : current.selected_service_id }));
    setDirection('back'); setSelectedId(null); setTrace(null);
  };
  const move = (id: string, destination: number) => {
    body.current?.querySelectorAll<HTMLElement>('[data-service-id]').forEach(node => rowPositions.current.set(node.dataset.serviceId!, node.getBoundingClientRect().y));
    setDraft(current => {
      const services = [...current.services], source = services.findIndex(service => service.id === id);
      if (source < 0 || destination < 0 || destination >= services.length || source === destination) return current;
      const [service] = services.splice(source, 1); services.splice(destination, 0, service); return { ...current, services };
    });
  };
  const drop = (event: DragEvent, id: string) => { event.preventDefault(); if (dragId) move(dragId, draft.services.findIndex(service => service.id === id)); setDragId(null); };
  const save = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return; setError('');
    const invalid = limitFields.find(field => !Number.isSafeInteger(draft[field.key]) || draft[field.key] < field.min || (field.max !== undefined && draft[field.key] > field.max));
    if (invalid) { setSelectedId(null); setError(invalid.max === undefined ? `${invalid.label}须为不小于 ${invalid.min} 的整数。` : `${invalid.label}须在 ${invalid.min}–${invalid.max} 之间。`); return; }
    for (const service of draft.services) {
      if (!service.name.trim()) { setSelectedId(service.id); setError('请填写服务名称。'); return; }
    }
    setSaving(true);
    try {
      const result = await putSearchSettings(draft);
      const clean: SearchSettingsDraft = { ...result, services: result.services.map(service => ({ ...service, secret_updates: {} })) };
      setDraft(structuredClone(clean)); setBaseline(structuredClone(clean)); setRevealed({});
      window.dispatchEvent(new Event('nautilus:search-settings-changed'));
    } catch (cause) { setError(cause instanceof Error ? cause.message : '保存失败；当前编辑已保留。'); }
    finally { setSaving(false); }
  };
  const test = async (mode: 'search' | 'scrape') => {
    if (!selected || busy) return;
    if (mode === 'search' && !query.trim()) { setError('请输入测试查询。'); return; }
    const urls = selected.kind === 'custom_js' ? url.split('\n').map(value => value.trim()).filter(Boolean) : [url.trim()];
    if (mode === 'scrape' && (!urls.length || urls.some(value => !/^https?:\/\//i.test(value)))) { setError('请输入 http(s) 网页地址。'); return; }
    setTesting(true); setError(''); setTrace({ mode: 'external', status: 'running', service_name: selected.name, query: mode === 'search' ? query : url });
    try {
      const response = mode === 'search' ? await testSearchService(selected, query.trim(), parameters) : await testSearchScrape(selected, urls, scrapeParameters);
      setTrace({ mode: 'external', status: response.ok ? 'succeeded' : 'failed', service_name: selected.name, query: mode === 'search' ? query : url, message: response.message, answer: response.result?.answer, items: response.result?.items, images: response.result?.images, content: response.result?.content, url: response.result?.url, scraped_urls: response.result?.urls, retrieved_at: response.result?.retrieved_at ?? (response.ok ? new Date().toISOString() : undefined) });
    } catch (cause) { setTrace({ mode: 'external', status: 'failed', service_name: selected.name, message: cause instanceof Error ? cause.message : '测试失败。' }); }
    finally { setTesting(false); }
  };
  const renderField = (field: SearchField, service: SearchServiceDraft) => {
    // Keep legacy values on disk, but Bing's execution language comes from the UI.
    if (service.kind === 'bing' && field.key === 'language') return <div className="search-language" key={field.key}><Globe2 size={20} /><div><strong>跟随界面语言</strong><span>{new Intl.DisplayNames(['zh-CN'], { type: 'language' }).of(interfaceLocale())}</span></div></div>;
    const value = service.options[field.key] == null ? '' : String(service.options[field.key]);
    const helpId = `search-help-${service.id}-${field.key}`;
    const fieldAccessibility = { 'aria-label': field.label, 'aria-describedby': field.description ? helpId : undefined };
    const setOption = (next: unknown) => update(service.id, current => ({ ...current, options: { ...current.options, [field.key]: next } }));
    return <label className="field" key={field.key}><span>{field.label}</span>
      {field.type === 'secret' ? <><div className="search-secret-row"><input {...fieldAccessibility} type={revealed[`${service.id}:${field.key}`] ? 'text' : 'password'} autoComplete="off" value={service.secret_updates?.[field.key] ?? ''} placeholder={service.has_secrets[field.key] ? `已保存 ${service.masked_secrets[field.key] ?? '密钥'}；留空保留` : '输入密钥'} onChange={event => update(service.id, current => ({ ...current, secret_updates: { ...current.secret_updates, [field.key]: event.target.value } }))} /><button className="search-icon-button" type="button" aria-label={revealed[`${service.id}:${field.key}`] ? `隐藏${field.label}` : `显示${field.label}`} onClick={() => setRevealed(current => ({ ...current, [`${service.id}:${field.key}`]: !current[`${service.id}:${field.key}`] }))}>{revealed[`${service.id}:${field.key}`] ? <EyeOff size={18} /> : <Eye size={18} />}</button></div>{(service.has_secrets[field.key] || service.secret_updates?.[field.key]) && <button className="search-inline-action" type="button" onClick={() => update(service.id, current => ({ ...current, secret_updates: { ...current.secret_updates, [field.key]: null } }))}>清除已保存密钥</button>}{service.secret_updates?.[field.key] === null && <small className="form-hint">保存后删除密钥。</small>}</>
      : field.type === 'select' ? <select {...fieldAccessibility} value={value} onChange={event => setOption(event.target.value)}>{field.options?.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select>
      : field.type === 'boolean' ? <button className="search-switch" type="button" role="switch" aria-checked={Boolean(service.options[field.key] ?? field.default)} aria-label={field.label} onClick={() => setOption(!Boolean(service.options[field.key] ?? field.default))}><span /></button>
      : field.type === 'textarea' ? <textarea {...fieldAccessibility} className={field.key.endsWith('_script') ? 'search-code-input' : ''} rows={5} value={value} placeholder={field.example} spellCheck={!field.key.endsWith('_script')} onChange={event => setOption(event.target.value)} />
      : <input {...fieldAccessibility} type={field.type === 'number' ? 'number' : 'text'} min={field.min} max={field.max} value={value} onChange={event => setOption(field.type === 'number' ? event.target.value === '' ? null : Number(event.target.value) : event.target.value)} />}
      {field.description && <small id={helpId} className="form-hint">{field.description}</small>}{field.key === 'api_key' && <small className="form-hint">可暂不填写；多个密钥用逗号分隔，每轮使用其中一个。</small>}</label>;
  };
  return <>
    <ComposerDrawer open={open} onClose={back} title="联网搜索设置" className="search-settings-dialog search-surface" layerClassName="search-management-layer">
      <header className="search-settings-header"><button type="button" className="search-icon-button" aria-label={selected ? '返回搜索服务列表' : '返回上一级'} onClick={back} disabled={busy}><ArrowLeft size={23} /></button><h2 ref={heading} tabIndex={-1}>{selected?.name || (selected ? definition?.label : '联网搜索')}</h2>{selected ? <button className="search-icon-button" type="button" aria-label="移除搜索服务" disabled={busy} onClick={() => remove(selected.id)}><Trash2 size={20} /></button> : <button className="search-icon-button" type="button" aria-label="添加搜索服务" disabled={busy || loading} onClick={() => setAddOpen(true)}><Plus size={23} /></button>}</header>
      {loading ? <p className="search-settings-loading" role="status">正在加载搜索服务…</p> : <form onSubmit={event => void save(event)} noValidate>
        <div ref={body} className="search-settings-body"><fieldset className="search-settings-fields" disabled={busy}><div key={selectedId ?? 'services'} className={`search-settings-view is-${direction}`}>
          {!selected ? <>
            <div className="search-section-heading"><h3>搜索服务</h3><button type="button" className="search-inline-action" aria-pressed={ordering} disabled={draft.services.length < 2} onClick={() => setOrdering(value => !value)}><ArrowUpDown size={15} />{ordering ? '完成排序' : '排序'}</button></div>
            <div className="search-service-list">{draft.services.map((service, index) => {
              const item = catalog.find(entry => entry.kind === service.kind);
              return <div key={service.id} data-service-id={service.id} className="search-service-card" draggable={ordering} onDragStart={() => setDragId(service.id)} onDragEnd={() => setDragId(null)} onDragOver={event => { if (ordering) event.preventDefault(); }} onDrop={event => drop(event, service.id)}>
                <button className="search-service-select" type="button" onClick={() => edit(service.id)}><ServiceMark kind={service.kind} label={item?.label ?? service.name} /><span className="search-service-copy"><strong>{service.name || item?.label}</strong><Capabilities item={item} isDefault={draft.selected_service_id === service.id} /></span>{!ordering && <ChevronRight size={18} />}</button>
                {ordering && <div className="search-service-order"><button type="button" className="search-icon-button" disabled={index === 0} onClick={() => move(service.id, index - 1)} aria-label={`上移${service.name}`}><ArrowUp size={18} /></button><button type="button" className="search-icon-button" disabled={index === draft.services.length - 1} onClick={() => move(service.id, index + 1)} aria-label={`下移${service.name}`}><ArrowDown size={18} /></button></div>}
              </div>;
            })}</div>
            {!draft.services.length && <div className="search-empty"><Globe2 size={32} /><p>添加一个搜索服务</p><button type="button" className="search-primary-button" onClick={() => setAddOpen(true)}><Plus size={17} />添加服务</button></div>}
            <SearchDisclosure title="通用设置" hint="结果数量、等待时间与每轮次数"><div className="search-parameter-grid">{limitFields.map(field => <label className="field" key={field.key}><span>{field.label}</span><input type="number" min={field.min} max={field.max} value={draft[field.key]} onChange={event => setDraft(current => ({ ...current, [field.key]: Number(event.target.value) }))} /></label>)}</div><p className="form-hint">次数分别用于外部检索和本地知识库；达到本轮额度后可调整再继续。</p></SearchDisclosure>
          </> : <>
            <div className="search-service-intro"><ServiceMark kind={selected.kind} label={definition?.label ?? selected.kind} /><div><strong>{definition?.label ?? selected.kind}</strong><Capabilities item={definition} /></div>{definition?.homepage && /^https:\/\//.test(definition.homepage) && <a href={definition.homepage} className="search-icon-button" target="_blank" rel="noopener noreferrer" aria-label="服务官网与密钥入口"><ExternalLink size={18} /></a>}</div>
            <section className="search-config-section"><h3>服务配置</h3><label className="field"><span>显示名称</span><input value={selected.name} maxLength={80} onChange={event => update(selected.id, current => ({ ...current, name: event.target.value }))} /></label>
              <div className="search-default-row"><span>默认外部服务</span><button type="button" className="search-switch" role="switch" aria-label="默认外部服务" aria-checked={draft.selected_service_id === selected.id} onClick={() => setDraft(current => ({ ...current, selected_service_id: current.selected_service_id === selected.id ? null : selected.id }))}><span /></button></div>
              <div className="search-fields">{definition?.fields.map(field => renderField(field, selected))}</div>
              <p className="search-service-description">{definition?.description}</p>
            </section>
            <SearchDisclosure title="连接测试" hint="使用当前填写的配置"><p className="form-hint">测试会向服务发送查询或网址，可能产生费用。</p><label className="field"><span>搜索测试查询</span><input value={query} onChange={event => setQuery(event.target.value)} placeholder="输入搜索内容" /></label><SearchDisclosure title="搜索高级参数"><SearchParameters schema={definition?.search_parameters} value={parameters} onChange={setParameters} disabled={busy} /></SearchDisclosure><button className="search-secondary-button" type="button" disabled={testing || !query.trim()} onClick={() => void test('search')}>{testing ? '测试中…' : '测试搜索'}</button>
              {definition?.supports_scrape && <div className="search-scrape-test"><label className="field"><span>抓取网页</span>{selected.kind === 'custom_js' ? <textarea value={url} onChange={event => setUrl(event.target.value)} placeholder="每行一个 http(s) 网页地址，最多5个" rows={3} /> : <input type="url" value={url} onChange={event => setUrl(event.target.value)} placeholder="https://example.com/page" />}</label><SearchDisclosure title="网页读取参数"><SearchParameters schema={definition.scrape_parameters} value={scrapeParameters} onChange={setScrapeParameters} disabled={busy} /></SearchDisclosure><button className="search-secondary-button" type="button" disabled={testing || !url.trim()} onClick={() => void test('scrape')}>测试抓取</button></div>}{trace && <SearchResults trace={trace} />}
            </SearchDisclosure>
          </>}
        </div></fieldset></div>
        {error && <p className="form-error search-settings-error" role="alert">{error}</p>}
        <footer className="search-settings-actions"><span role="status">{dirty ? '有未保存的修改' : '设置已保存'}</span><button className="search-secondary-button" type="button" disabled={busy} onClick={close}>关闭</button><button className="search-primary-button" disabled={busy || !dirty}>{saving ? '保存中…' : '保存设置'}</button></footer>
      </form>}
      {loading && error && <p role="alert" className="form-error">{error}</p>}
    </ComposerDrawer>
    <ComposerDrawer open={open && addOpen} onClose={() => setAddOpen(false)} title="添加搜索服务" className="search-add-dialog search-surface" layerClassName="search-add-layer">
      <header className="search-settings-header"><button type="button" className="search-icon-button" aria-label="返回搜索服务列表" onClick={() => setAddOpen(false)}><ArrowLeft size={22} /></button><h2>添加搜索服务</h2></header>
      <div className="search-catalog" role="radiogroup" aria-label="搜索服务类型">{catalog.map(item => <button key={item.kind} type="button" role="radio" aria-checked={addKind === item.kind} onClick={() => setAddKind(item.kind)} className={`search-catalog-choice${addKind === item.kind ? ' is-selected' : ''}`}><ServiceMark kind={item.kind} label={item.label} /><span><strong>{item.label}</strong><Capabilities item={item} /></span><span className="search-radio-dot">{addKind === item.kind && <Check size={14} />}</span></button>)}</div>
      <footer className="search-settings-actions"><button className="search-secondary-button" type="button" onClick={() => setAddOpen(false)}>取消</button><button className="search-primary-button" type="button" disabled={!addKind} onClick={add}>添加</button></footer>
    </ComposerDrawer>
  </>;
}
