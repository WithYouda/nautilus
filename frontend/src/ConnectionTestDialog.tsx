import {useEffect,useRef,useState} from 'react';
import {Check, CircleAlert} from 'lucide-react';
import {probeConnection,type AiProviderRuntimeInput} from './api';
import ComposerDrawer from './ComposerDrawer';
import SearchSelect from './SearchSelect';

const rows=[['plain','非流式响应'],['stream','流式响应'],['tools','工具调用']] as const;
type Result={ok:boolean;text:string};
export default function ConnectionTestDialog({choices,initial,runtime,onClose}:{choices:{value:string;label:string}[];initial:string;runtime:()=>Omit<AiProviderRuntimeInput,'model'> & {provider_id?:string};onClose:()=>void}){
  const [model,setModel]=useState(choices.some(v=>v.value===initial)?initial:choices[0]?.value||'');
  const [results,setResults]=useState<Record<string,Result>>({}),[running,setRunning]=useState(false),[error,setError]=useState('');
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
  return <ComposerDrawer open centered onClose={onClose} title="连接测试" className="provider-sheet provider-alert" layerClassName="provider-sheet-layer">
    <h2>连接测试</h2>{choices.length?<SearchSelect label="测试模型" value={model} options={choices} disabled={running} onChange={v=>{setModel(v);setResults({});setError('')}}/>:<p>请先添加对话模型</p>}
    <div className="probe-results">{rows.map(([key,name])=><div key={key}><span>{name}</span><div>{results[key]?<>{results[key].ok?<Check aria-label="成功"/>:<CircleAlert aria-label="失败"/>}<small>{results[key].text}</small></>:running?<progress aria-label={name}/>:<span>—</span>}</div></div>)}</div>
    {error&&<p role="alert">{error}</p>}<footer><button onClick={onClose}>关闭</button><button disabled={running||!model} onClick={()=>void test()}>测试</button></footer>
  </ComposerDrawer>;
}
