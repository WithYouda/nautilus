import {useEffect,useRef,useState} from 'react';
import {Check, CircleAlert} from 'lucide-react';
import {probeConnection,type AiProviderRuntimeInput} from './api';
import ComposerDrawer from './ComposerDrawer';
import { modelBrand } from './modelBrand';
import ProbeModelPicker, { ProbeBrand, type ProbeChoice, type QuotaCache, type useProbePreferences } from './ProbeModelPicker';

const rows=[['plain','非流式响应'],['stream','流式响应'],['tools','工具调用']] as const;
type Result={ok:boolean;text:string};
type Props = {
  providerIcon?: string; providerName: string; choices: ProbeChoice[]; initial: string;
  quotaProvider?: string; quotaCache: QuotaCache; layout: ReturnType<typeof useProbePreferences>;
  runtime: () => Omit<AiProviderRuntimeInput, 'model'> & {provider_id?: string};
  onClose: () => void; onProvider: () => void;
};
export default function ConnectionTestDialog({choices,initial,runtime,onClose,onProvider,...picker}: Props){
  const [model,setModel]=useState(choices.some(v=>v.id===initial)?initial:choices[0]?.id||'');
  const [results,setResults]=useState<Record<string,Result>>({}),[running,setRunning]=useState(false),[error,setError]=useState('');
  const [selecting,setSelecting]=useState(false);
  const current=choices.find(choice=>choice.id===model);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>{active.current?.abort()},[]);
  async function test(){
    if(active.current||!model)return;
    const controller=new AbortController();active.current=controller;setRunning(true);setError('');setResults({});
    try{
      const payload={...runtime(),model};
      await Promise.all(rows.map(async ([mode])=>{
        let r:Result;
        try{r=await probeConnection(mode,payload,controller.signal)}catch(e){r={ok:false,text:(e as Error).message}}
        if(!controller.signal.aborted)setResults(old=>({...old,[mode]:r}));
      }));
    }catch(e){setError((e as Error).message)}finally{active.current=null;if(!controller.signal.aborted)setRunning(false)}
  }
  return <ComposerDrawer open centered onClose={onClose} title="连接测试" className="provider-sheet sp-surface provider-alert" layerClassName="provider-sheet-layer sp-surface">
    <h2>连接测试</h2>{current?<button type="button" className="probe-model-trigger" aria-label={'测试模型：'+current.name} aria-haspopup="dialog" aria-expanded={selecting} disabled={running} onClick={()=>setSelecting(true)}>
      <ProbeBrand name={current.id} fallback={modelBrand(current.name) || picker.providerIcon}/><span>{current.name}</span>
    </button>:<p>请先添加对话模型</p>}
    <div className="probe-results">{rows.map(([key,name])=><div key={key}><span>{name}</span><div>{results[key]?<>{results[key].ok?<Check aria-label="成功"/>:<CircleAlert aria-label="失败"/>}<small>{results[key].text}</small></>:running?<progress aria-label={name}/>:<span>—</span>}</div></div>)}</div>
    {error&&<p role="alert">{error}</p>}<footer><button onClick={onClose}>关闭</button><button disabled={running||!model} onClick={()=>void test()}>测试</button></footer>
    <ComposerDrawer open={selecting} onClose={()=>setSelecting(false)} title="选择测试模型" className="provider-sheet sp-surface probe-picker" layerClassName="provider-sheet-layer sp-surface">
      <ProbeModelPicker {...picker} choices={choices} current={model} onProvider={onProvider}
      onSelect={id=>{
        if(model!==id){setModel(id);setResults({});setError('')}
        setSelecting(false);
      }}/>
    </ComposerDrawer>
  </ComposerDrawer>;
}
