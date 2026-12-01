import {useState} from 'react';
import {ChevronDown} from 'lucide-react';
import {modelOption, type FunctionModels} from './FunctionModelChoices';
import SearchSelect from './SearchSelect';
import {defaultOverrides, type PromptKey, type UserPreferences} from './preferences';
import type {ImageSelection} from './study-tools-api';

export const noSelection:ImageSelection = {provider_profile_id:null, provider_model_id:null};
export type MediaModels = {image:ImageSelection; ocr:ImageSelection};
const cards = [
  ['suggestion_model','建议生成模型','生成下一步学习建议'],
  ['title_model','标题生成模型','自动概括并命名新的学习对话'],
  ['image','图像生成模型','对话模型需要画图时调用此模型生成图片'],
  ['ocr','默认 OCR 模型','所选对话模型不支持识图时，自动调用此模型提取文字'],
] as const;
const prompts:Record<PromptKey,string> = {title:'标题生成提示词',chat:'聊天回复提示词',suggestion:'建议生成提示词',ocr:'OCR 识别提示词'};

export default function FunctionModelSettings({models,draft,change,media,setMedia,disabled}:{
  models:FunctionModels; draft:UserPreferences; change:(v:UserPreferences)=>void;
  media:MediaModels; setMedia:(v:MediaModels)=>void; disabled:boolean;
}) {
  const [open,setOpen] = useState<PromptKey|null>(null);
  const [blank,setBlank] = useState<PromptKey|null>(null);
  function edit(key:PromptKey, value:string) {
    const override = value.trim() && value !== draft.default_prompts?.[key] ? value : null;
    change({...draft,prompts:{...defaultOverrides,...draft.prompts,[key]:override}});
  }
  return <div className="function-models"><section className="sp-sec"><h3 className="sp-sec-head"><span><b>01</b> // 默认模型</span></h3>
    <div className="sec-stack">{cards.map(([key,title,hint])=>{
      const separate = key==='image'||key==='ocr';
      const selected = separate ? media[key] : draft[key];
      const value = selected?.provider_model_id ?? '';
      const kind = separate ? key : 'model';
      const rows = models.filter(row=> key==='ocr'?row.enabled && row.model.capabilities.supports_image_input===true:true);
      if (key==='image') rows.sort((a,b)=>Number(b.image)-Number(a.image));
      const options = [modelOption('', separate?'未配置':'跟随当前对话模型',kind),...rows.map(row=>({
        ...modelOption(row.model.id,row.model.display_name||row.model.model_id,kind,row.profile,row.model),
        disabled:!row.enabled || key==='image' && !row.imagesApi,
        group:key==='image'?row.image?'图像模型':'其他模型':undefined
      }))];
      if (value && !options.some(o=>o.value===value)) options.push({...modelOption(value,'原模型不可用',kind),disabled:true});
      return <div className={'fm-card'+(key==='image'?' is-accent-red':'')} key={key}>
        <div className="fm-head"><div className="fm-copy"><strong>{title}</strong><span>{hint}</span></div>
          <span className={'fm-status'+(value?' is-set':'')}>{value?'已指定':separate?'未配置':'跟随对话'}</span></div>
        <SearchSelect label={title} value={value} options={options} disabled={disabled} onChange={id=>{
          const row = models.find(r=>r.model.id===id);
          const choice = row ? {provider_profile_id:row.profile.id,provider_model_id:id} : null;
          if (separate) setMedia({...media,[key]:choice ?? noSelection});
          else change({...draft,[key]:choice});
        }}/>
      </div>;
    })}</div></section>
    <section className="sp-sec"><h3 className="sp-sec-head"><span><b>02</b> // 提示词</span></h3><div className="sec-stack">
      {(Object.keys(prompts) as PromptKey[]).map(key=>{
        const value = draft.prompts?.[key] ?? draft.default_prompts?.[key] ?? '';
        const custom = !!draft.prompts?.[key] && value !== draft.default_prompts?.[key];
        return <div className="prompt-card" key={key}><button type="button" className="prompt-head" aria-expanded={open===key} onClick={()=>setOpen(open===key?null:key)}>
          <span className="prompt-head-left"><strong>{prompts[key]}</strong><small>{value.trim().split('\n')[0]}</small></span>
          <span className="prompt-head-right"><span className={'fm-status'+(custom?' is-set':'')}>{custom?'已自定义':'默认'}</span><ChevronDown className="prompt-chevron"/></span>
        </button>{open===key && <div className="prompt-editor"><textarea className="prompt-textarea" aria-label={prompts[key]} disabled={disabled}
          value={blank===key?'':value} onBlur={()=>setBlank(null)} onChange={e=>{setBlank(e.target.value===''?key:null);edit(key,e.target.value);}}/><div className="prompt-bar"><span className="prompt-count">{blank===key?0:Array.from(value).length} 字</span>
          <button type="button" className="btn-reset" disabled={!custom || disabled} onClick={()=>edit(key,'')}>恢复默认</button>
        </div></div>}</div>;
      })}</div></section></div>;
}
