import './styles/settings-subpages.css';
import {InlineChoices} from './SearchSelect';
import { useEffect, useId, useRef, useState } from 'react';
import { getMaterialOcrSettings, listAiProviders, saveMaterialOcrSettings, setModelImageCapability, type AiProvider, type MaterialOcrSettings } from './api';
import { attachmentError } from './AttachmentSupport';

export default function ImageModelSettings() {
  const [providers, setProviders] = useState<AiProvider[]>([]);
  const [ocr, setOcr] = useState<MaterialOcrSettings>({ provider_profile_id: null, provider_model_id: null });
  const [modelKey, setModelKey] = useState('');
  const [support, setSupport] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const mounted = useRef(true);
  const prefix = useId();
  useEffect(() => {
    mounted.current = true;
    void Promise.all([listAiProviders(), getMaterialOcrSettings()]).then(([profiles, settings]) => { if (mounted.current) { setProviders(profiles); setOcr(settings); } })
      .catch(reason => { if (mounted.current) setError(attachmentError(reason)); }).finally(() => { if (mounted.current) setLoading(false); });
    return () => { mounted.current = false; };
  }, []);
  const models = providers.flatMap(provider => (provider.models ?? []).map(model => ({ provider, model, key: `${provider.id}::${model.id}` })));
  const selected = models.find(item => item.key === modelKey);
  async function declare() {
    if (!selected) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await setModelImageCapability(selected.provider.id, selected.model.id, support === '' ? null : support === 'true');
      if (!mounted.current) return;
      setProviders(previous => previous.map(provider => provider.id !== selected.provider.id ? provider : { ...provider, models: provider.models?.map(model => model.id === result.model.id ? result.model : model) }));
      setNotice('模型图片能力已保存。'); window.dispatchEvent(new Event('nautilus:image-settings-changed'));
    } catch (reason) { if (mounted.current) setError(attachmentError(reason)); }
    finally { if (mounted.current) setBusy(false); }
  }
  async function saveOcr() {
    setBusy(true); setError(''); setNotice('');
    try {
      const saved = await saveMaterialOcrSettings(ocr);
      if (!mounted.current) return;
      setOcr(saved); setNotice('识别模型已保存。'); window.dispatchEvent(new Event('nautilus:image-settings-changed'));
    } catch (reason) { if (mounted.current) setError(attachmentError(reason)); }
    finally { if (mounted.current) setBusy(false); }
  }
  return <section className="sp-surface sp-subpage sp-stack" aria-label="图片与 OCR 模型">
    {loading ? <p role="status">正在读取模型…</p> : <>
      <div className="sp-sec"><div className="sp-sec-head"><span><b>01</b> // 文字识别模型（OCR）</span></div>
        <div className="sp-card is-pad">
      <label className="sp-field-label" htmlFor={`${prefix}-ocr`}>OCR 识别模型</label><InlineChoices label="OCR 识别模型" id={`${prefix}-ocr`} value={ocr.provider_profile_id && ocr.provider_model_id ? `${ocr.provider_profile_id}::${ocr.provider_model_id}` : ''} disabled={busy} onChange={chosen => {
        const [provider, model] = chosen.split('::'); setOcr({ provider_profile_id: provider || null, provider_model_id: model || null });
      }}><option value="">暂不设置</option>{models.filter(({ provider, model }) => provider.enabled && provider.has_api_key && model.enabled && model.discovery_status !== 'unavailable' && model.capabilities.supports_image_input === true).map(({ provider, model, key }) => <option key={key} value={key}>{provider.display_name} · {model.display_name}</option>)}</InlineChoices>
          <button className="button button--quiet" type="button" disabled={busy} onClick={() => void saveOcr()}>保存 OCR 模型</button>
        </div>
      </div>
      <div className="sp-sec"><div className="sp-sec-head"><span><b>02</b> // 模型图片能力</span></div>
        <div className="sp-card">
          {!models.length && <div className="sp-row"><span className="sp-row-sub">暂无可设置的模型</span></div>}
          {models.map(({ provider, model, key }) => <div key={key} className="image-capability-item">
            <button type="button" className="sp-row" disabled={busy} aria-expanded={modelKey === key}
              onClick={() => { setModelKey(modelKey === key ? '' : key); setSupport(model.capabilities.supports_image_input == null ? '' : String(model.capabilities.supports_image_input)); setNotice(''); }}>
              <span className="sp-row-main"><span className="sp-row-title">{model.display_name}</span><span className="sp-row-sub">{provider.display_name}</span></span>
              <span className="sp-badge">{model.capabilities.supports_image_input == null ? '未确认' : model.capabilities.supports_image_input ? '支持图片' : '仅文本'}</span>
            </button>
            {modelKey === key && <div className="image-capability-editor">
              <InlineChoices label="图片输入能力" value={support} disabled={busy} onChange={setSupport}>
                <option value="">未确认</option><option value="true">支持图片</option><option value="false">仅文本</option>
              </InlineChoices>
              <button className="button button--quiet" type="button" disabled={busy} onClick={() => void declare()}>保存图片能力</button>
            </div>}
          </div>)}
        </div>
      </div>
    </>}
    {error && <p className="form-error" role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </section>;
}
