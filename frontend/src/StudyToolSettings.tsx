import {useEffect, useState} from 'react';
import {ArrowLeft} from 'lucide-react';
import {listAiProviders, type AiProvider} from './api';
import {imageModel, type ImageSelection} from './study-tools-api';
import {ModelToolStatus} from './ProviderExtras';
import StudyToolResources from './StudyToolResources';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect from './SearchSelect';
import './styles/study-tool-settings.css';

const noImage: ImageSelection = {provider_profile_id:null, provider_model_id:null};
function ToolConnections() {
  const [profiles,setProfiles]=useState<AiProvider[]>([]), [image,setImage]=useState<ImageSelection>(noImage);
  const [model,setModel]=useState(''), [loading,setLoading]=useState(true), [saving,setSaving]=useState(false), [error,setError]=useState('');
  useEffect(()=>{
    let live=true;
    Promise.all([listAiProviders(),imageModel()]).then(([items,selection])=>{
      if(!live)return;
      setProfiles(items);setImage(selection);
      const primary=items.find(p=>p.is_default)||items[0];setModel(primary?.default_model_id||primary?.models?.[0]?.id||'');
    }).catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setLoading(false);});
    return()=>{live=false;};
  },[]);
  const models=profiles.flatMap(profile=>(profile.models||[]).map(record=>({value:record.id,label:profile.display_name+' · '+record.display_name,profile,record})));
  const selected=models.find(item=>item.value===model);
  async function choose(value:string){
    const item=models.find(row=>row.value===value);setSaving(true);setError('');
    try{setImage(await imageModel(item?{provider_profile_id:item.profile.id,provider_model_id:item.value}:noImage));}
    catch(e){setError((e as Error).message);}finally{setSaving(false);}
  }
  const imageOptions=models.filter(m=>m.profile.enabled&&m.record.enabled);
  const missing=image.provider_model_id&&!imageOptions.some(m=>m.value===image.provider_model_id);
  return <><h4>应用生图工具</h4><SearchSelect label="图像模型" disabled={loading||saving} value={image.provider_model_id||''}
    options={[{value:'',label:'未配置'},...(missing?[{value:image.provider_model_id!,label:'原模型不可用',disabled:true}]:[]),...imageOptions]}
    onChange={v=>void choose(v)}/>
    <p className="study-note">对话模型需要画图时调用。未配置时会收到原因，随后继续回答。</p>
    <h4>提供方内置工具</h4>
    {models.length>0?<><SearchSelect label="对话模型" value={model} options={models} onChange={setModel}/>
      <ModelToolStatus provider={selected?.profile.id} model={selected?.value}/></>:<p>{loading?'正在读取模型…':'请先添加模型提供方。'}</p>}
    {error&&<p role="alert">{error}</p>}</>;
}
export function StudyToolsPanel(){
  return <section className="study-tool-pane" aria-label="学习室工具"><ToolConnections/><StudyToolResources/></section>;
}
export function StudyToolsDrawer({onClose}:{onClose:()=>void}){
  return <ComposerDrawer open title="学习室工具" onClose={onClose} className="pm-form sp-surface" layerClassName="provider-sheet-layer sp-surface">
    <header><button aria-label="返回" onClick={onClose}><ArrowLeft/></button><h2>学习室工具</h2></header>
    <div className="pm-scroll"><StudyToolsPanel/></div>
  </ComposerDrawer>;
}
