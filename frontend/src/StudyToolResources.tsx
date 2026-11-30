import {useEffect, useRef, useState, type FormEvent} from 'react';
import {FolderOpen, Trash2} from 'lucide-react';
import {changeStudyTool, learningToolOverview, type ToolOverview} from './study-tools-api';
import {chooseAndroidVault} from './android-vault';
import {isLocalAndroid} from './native-client';
import {dissolveElement} from './deleteDissolve';
import McpStudyConnections from './McpStudyConnections';

export type ApplyToolChange = (act:()=>Promise<unknown>, leaving?:HTMLElement|null)=>Promise<boolean>;

function Skills({list,apply}:{list:ToolOverview['skills'];apply:ApplyToolChange}){
  const [name,setName]=useState(''),[body,setBody]=useState('');
  async function add(e:FormEvent){e.preventDefault();
    if(await apply(()=>changeStudyTool('skills','POST',{name:name.trim(),content:body.trim(),enabled:true}))){setName('');setBody('');}
  }
  return <><p>启用后，模型可按需读取技能说明。</p>
    {list.map(skill=><div className="study-resource-row" key={skill.id}><label className="study-toggle">{skill.name}
      <input type="checkbox" checked={Boolean(skill.enabled)} onChange={e=>void apply(()=>changeStudyTool('skills/'+skill.id,'PATCH',{enabled:e.target.checked}))}/></label>
      <button aria-label={'移除技能 '+skill.name} onClick={e=>void apply(()=>changeStudyTool('skills/'+skill.id,'DELETE'),e.currentTarget.closest<HTMLElement>('.study-resource-row'))}><Trash2 size={16}/></button></div>)}
    <form onSubmit={e=>void add(e)}><label>技能名称<input maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>
      <label>技能说明<textarea rows={3} maxLength={16000} value={body} onChange={e=>setBody(e.target.value)}/></label>
      <label className="study-file">导入说明文件<input type="file" accept=".md,.txt,text/plain,text/markdown" onChange={async e=>{
        const file=e.target.files?.[0];e.target.value='';if(!file)return;
        await apply(async()=>{if(file.size>64000)throw Error('技能说明最多 16000 字。');const text=await file.text();
          if(text.length>16000)throw Error('技能说明最多 16000 字。');setBody(text);setName(file.name.replace(/\.(md|txt)$/i,'').slice(0,120));});
      }}/></label>
      <button disabled={!name.trim()||!body.trim()}>添加并启用</button></form></>;
}
function WorkspaceGrant({data,apply}:{data:ToolOverview;apply:ApplyToolChange}){
  const grant=data.workspace;
  const [root,setRoot]=useState(''),[write,setWrite]=useState(false);
  useEffect(()=>{setRoot(grant?.root||'');setWrite(Boolean(grant?.allow_proposals));},[grant?.root,grant?.allow_proposals]);
  const picker=useRef<AbortController|null>(null);
  useEffect(()=>()=>picker.current?.abort(),[]);
  async function pick(){
    const controller=new AbortController();picker.current=controller;
    await apply(async()=>{const chosen=await chooseAndroidVault(controller.signal);if(chosen)await changeStudyTool('workspace','PUT',{root:chosen,allow_proposals:false});});
  }
  return <><p>{grant?'已连接 '+(grant.root.startsWith('content://')?readFolderName(grant.root):grant.root):'选择模型可以读取的学习文件夹。'}</p>
    {isLocalAndroid?<button type="button" onClick={()=>void pick()}><FolderOpen size={16}/>{grant?'更换文件夹':'选择文件夹'}</button>:
    <form onSubmit={e=>{e.preventDefault();void apply(()=>changeStudyTool('workspace','PUT',{root:root.trim(),allow_proposals:write}));}}>
      <label>文件夹路径<input value={root} onChange={e=>setRoot(e.target.value)}/></label>
      <label className="study-toggle">允许提交新文件草稿<input type="checkbox" checked={write} onChange={e=>setWrite(e.target.checked)}/></label>
      <button disabled={!root.trim()}>保存文件夹</button></form>}
    {grant&&<button onClick={()=>void apply(()=>changeStudyTool('workspace','DELETE'))}>断开工作区</button>}
    {data.proposals.map(draft=><article key={draft.id} className="study-proposal"><strong>{draft.path}</strong><pre>{draft.content}</pre>
      <button onClick={()=>void apply(()=>changeStudyTool('proposals/'+draft.id+'/approve','POST'))}>同意写入</button>
      <button onClick={e=>void apply(()=>changeStudyTool('proposals/'+draft.id,'DELETE'),e.currentTarget.closest('article'))}>丢弃草稿</button></article>)}</>;
}
function readFolderName(root:string){try{return decodeURIComponent(root.split('/').at(-1)||root)}catch{return root}}
const learning= [['获取时间','读取设备的日期、时间和时区。'],['标准图表','根据数据绘制折线、柱状或散点图。'],['向我提问','在当前回答中选择，或直接输入自己的回答。'],['JavaScript','在隔离环境中计算并返回结果。']];
const device=[['剪贴板','经你确认后读取或复制文字。'],['朗读','使用系统语音朗读指定文字。'],['屏幕使用时间','读取已授权日期的设备使用统计。'],['系统日历','查询日程，或确认后在所选日历创建事件。'],['手机操作','每次跨应用点按、滑动和输入前，都会显示目标与动作供你确认。']];
function ToolNotes({items}:{items:string[][]}){return <>{items.map(([name,text])=><details key={name}><summary>{name}</summary><p>{text}</p></details>)}</>;}
export default function StudyToolResources(){
  const [data,setData]=useState<ToolOverview|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const mounted=useRef(true),lock=useRef(false);
  useEffect(()=>{let live=true;mounted.current=true;learningToolOverview().then(v=>{if(live)setData(v);}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;mounted.current=false;};},[]);
  const apply:ApplyToolChange=async (act,leaving)=>{
    if(lock.current)return false;lock.current=true;setBusy(true);setError('');
    try{await act();if(!mounted.current)return false;if(leaving?.isConnected)await dissolveElement(leaving);
      const next=await learningToolOverview();if(!mounted.current)return false;setData(next);return true;
    }catch(e){if(mounted.current)setError((e as Error).message);return false;}
    finally{lock.current=false;if(mounted.current)setBusy(false);}
  };
  return <><h4>学习</h4><ToolNotes items={learning}/><h4>我的内容</h4>
    <fieldset disabled={busy}>
      <details><summary>记忆</summary>{data&&(!data.memories.length?<p>还没有保存的记忆。</p>:data.memories.map(m=><div className="study-resource-row" key={m.topic}>
        <div><strong>{m.topic}</strong><p>{m.content}</p></div><button aria-label={'删除记忆 '+m.topic} onClick={e=>void apply(()=>changeStudyTool('memories/remove','POST',{topic:m.topic}),e.currentTarget.closest<HTMLElement>('.study-resource-row'))}><Trash2 size={16}/></button></div>))}</details>
      <ToolNotes items={[[ '对话检索','检索当前身份的普通对话，包含已归档对话，排除垃圾桶。'],['资料检索','搜索本轮选择的资料并查看来源。']]}/>
      <details><summary>工作区</summary>{data&&<WorkspaceGrant data={data} apply={apply}/>}</details>
    </fieldset>
    <h4>设备</h4>{isLocalAndroid?<ToolNotes items={device}/>:<p>剪贴板、朗读、使用统计、系统日历和手机操作可在 Android 版使用。</p>}
    <h4>扩展</h4><fieldset disabled={busy}><details><summary>技能（Skill）</summary>{data&&<Skills list={data.skills} apply={apply}/>}</details>
      <details><summary>MCP 工具</summary>{data&&<McpStudyConnections servers={data.servers} apply={apply}/>}</details></fieldset>
    {!data&&!error&&<p role="status">正在读取…</p>}{error&&<p role="alert">{error}</p>}</>;
}
