import {useEffect, useState} from 'react';
import {modelToolSettings, type HostedPrefs, type HostedStatus} from './study-tools-api';

export function ModelToolStatus({provider, model}: {provider?: string; model?: string}) {
  return provider && model ? <BoundTools key={provider + ':' + model} provider={provider} model={model}/>
    : <p className="pm-section">保存这个模型后即可配置它的内置工具。</p>;
}
function BoundTools({provider, model}: {provider: string; model: string}) {
  const [prefs, setPrefs] = useState<HostedStatus | null>(null);
  const [toolId, setToolId] = useState(''), [error, setError] = useState(''), [saving, setSaving] = useState(false);
  useEffect(() => {
    let live = true;
    modelToolSettings(provider, model).then(data => {
      if (live) { setPrefs(data); setToolId(data.image_model); }
    }).catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [provider, model]);
  async function save(changes: Partial<HostedPrefs>) {
    if (!prefs || saving) return;
    setSaving(true); setError('');
    try {
      const next = await modelToolSettings(provider, model, {
        image_generation: prefs.available.includes('image_generation') && prefs.image_generation,
        url_context: prefs.available.includes('url_context') && prefs.url_context, image_model: prefs.image_model, ...changes,
      });
      setPrefs(next); setToolId(next.image_model);
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  }
  return <section className="study-tool-pane">{prefs && <fieldset disabled={saving}>
    {prefs.available.includes('image_generation') && <>
      <label className="study-toggle">提供方内置生图<input type="checkbox" role="switch" checked={prefs.image_generation} onChange={e=>void save({image_generation:e.target.checked})}/></label>
      {prefs.image_generation && <label className="study-field">工具型号
        <input value={toolId} maxLength={160} placeholder="使用提供方默认型号" onChange={e=>setToolId(e.target.value)}/>
        {toolId !== prefs.image_model && <button type="button" onClick={()=>void save({image_model:toolId.trim()})}>保存型号</button>}
      </label>}
    </>}
    {prefs.available.includes('url_context') && <label className="study-toggle">读取网页<input type="checkbox" role="switch" checked={prefs.url_context} onChange={e=>void save({url_context:e.target.checked})}/></label>}
    {!prefs.available.length && <p>当前连接没有可配置的提供方内置工具。</p>}
  </fieldset>}{!prefs && !error && <p role="status">正在读取…</p>}{error && <p role="alert">{error}</p>}</section>;
}
