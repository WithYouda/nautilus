import {useEffect, useState} from 'react';
import {modelToolSettings, type HostedPrefs, type HostedStatus} from './study-tools-api';

import {Image,Globe} from 'lucide-react';
import type {AiProvider,ModelOptions} from './api';
import {isImageModel,modelOption} from './FunctionModelChoices';
import SearchSelect from './SearchSelect';

type ModelProps = {profile:AiProvider;model:string;options?:Record<string,ModelOptions>};
export function ModelToolStatus({profile,model,options}:Partial<ModelProps>) {
  return profile && model ? <BoundTools key={profile.id+':'+model} profile={profile} model={model} options={options}/>
    : <p className="pm-section">保存这个模型后即可配置它的内置工具。</p>;
}
function BoundTools({profile,model,options}:ModelProps) {
  const provider = profile.id;
  const images = profile.models?.filter(item=>isImageModel(item,options?.[item.model_id])) ?? [];
  const [custom,setCustom] = useState(false);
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
      setPrefs(next); setToolId(next.image_model); setCustom(false);
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  }
  const unknown = !!prefs?.image_model && !images.some(item=>item.model_id===prefs.image_model);
  const manual = custom || unknown;
  const customOption = '__manual_image_model__';
  return <section className="study-tool-pane hosted-tools">{prefs && <fieldset disabled={saving}>
    {prefs.available.map(tool => {
      const image = tool === 'image_generation';
      const Icon = image ? Image : Globe;
      const label = image ? '提供方内置生图' : '读取网页';
      return <div className="tool-card" key={tool}>
        <label className="tool-toggle-row"><span className="tool-toggle-left">
          <span className="tool-toggle-icon"><Icon size={17}/></span><span className="tool-toggle-copy"><strong>{label}</strong>
          <span>{image?'允许模型在回复中直接生成图片':'允许模型读取链接中的网页内容'}</span></span></span>
          <input type="checkbox" className="sp-switch" role="switch" aria-label={label} checked={prefs[tool]} onChange={e=>void save({[tool]:e.target.checked})}/>
        </label>
        {image && prefs.image_generation && <div className="tool-subpanel"><strong>工具型号</strong>
          <SearchSelect label="工具型号" disabled={saving} value={manual?customOption:prefs.image_model} options={[
            modelOption('','使用提供方默认型号','image'),
            ...images.map(item=>modelOption(item.model_id,item.display_name||item.model_id,'image',profile,item)),
            modelOption(customOption,'手动输入自定义型号…','image')]} onChange={id=>{
              if (id===customOption) {setToolId(unknown?prefs.image_model:'');setCustom(true);}
              else {setCustom(false);void save({image_model:id});}
            }}/>
          {manual && <div className="tool-sub-row"><input aria-label="自定义工具型号" maxLength={160} value={toolId} onChange={e=>setToolId(e.target.value)}/>
            <button type="button" className="tool-save-btn" disabled={!toolId.trim() || toolId.trim()===prefs.image_model} onClick={()=>void save({image_model:toolId.trim()})}>保存</button></div>}
          <p className="tool-sub-hint">跨提供方生图，请前往「默认模型和提示词 → 图像生成模型」。</p>
        </div>}
      </div>;
    })}
    {!prefs.available.length && <p>当前连接没有可配置的提供方内置工具。</p>}
  </fieldset>}{!prefs && !error && <p role="status">正在读取…</p>}{error && <p role="alert">{error}</p>}</section>;
}
