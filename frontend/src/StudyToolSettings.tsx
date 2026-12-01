import {useEffect, useState} from 'react';
import {ArrowLeft} from 'lucide-react';
import {loadFunctionModels, type FunctionModels} from './FunctionModelChoices';
import {imageModel, type ImageSelection} from './study-tools-api';
import {ModelToolStatus} from './ProviderExtras';
import StudyToolResources from './StudyToolResources';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect from './SearchSelect';
import './styles/study-tool-settings.css';

const noImage: ImageSelection = {provider_profile_id:null, provider_model_id:null};
function ToolConnections() {
  const [rows,setRows]=useState<FunctionModels>([]), [image,setImage]=useState<ImageSelection>(noImage);
  const [model,setModel]=useState(''), [loading,setLoading]=useState(true), [saving,setSaving]=useState(false), [error,setError]=useState('');
  useEffect(()=>{
    let live=true;
    Promise.all([loadFunctionModels(),imageModel()]).then(([items,selection])=>{
      if(!live)return;
      setRows(items);setImage(selection);
      const chat=items.filter(row=>row.chat);const first=chat.find(row=>row.profile.is_default && row.profile.default_model_id===row.model.id)??chat[0];setModel(first?.model.id??'');
    }).catch(e=>{if(live)setError(e.message);}).finally(()=>{if(live)setLoading(false);});
    return()=>{live=false;};
  },[]);
  const models=rows.map(row=>({...row,value:row.model.id,label:row.profile.display_name+' · '+row.model.display_name}));
  const chats=models.filter(row=>row.chat);
  const selected=chats.find(item=>item.value===model);
  async function choose(value:string){
    const item=models.find(row=>row.value===value);setSaving(true);setError('');
    try{setImage(await imageModel(item?{provider_profile_id:item.profile.id,provider_model_id:item.value}:noImage));}
    catch(e){setError((e as Error).message);}finally{setSaving(false);}
  }
  const imageOptions=models.filter(m=>m.enabled && m.imagesApi);
  const missing=image.provider_model_id&&!imageOptions.some(m=>m.value===image.provider_model_id);
  return <><h4>应用生图工具</h4><SearchSelect label="图像模型" disabled={loading||saving} value={image.provider_model_id||''}
    options={[{value:'',label:'未配置'},...(missing?[{value:image.provider_model_id!,label:'原模型不可用',disabled:true}]:[]),...imageOptions]}
    onChange={v=>void choose(v)}/>
    <p className="study-note">对话模型需要画图时调用。未配置时会收到原因，随后继续回答。</p>
    <h4>提供方内置工具</h4>
    {chats.length>0?<><SearchSelect label="对话模型" value={model} options={chats} onChange={setModel}/>
      <ModelToolStatus profile={selected?.profile} options={selected?.options} model={selected?.value}/></>:<p>{loading?'正在读取模型…':'请先添加模型提供方。'}</p>}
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
