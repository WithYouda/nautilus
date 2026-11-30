import {useState, type FormEvent} from 'react';
import SearchSelect from './SearchSelect';
import {changeStudyTool, type ToolOverview, type Grant} from './study-tools-api';
import type {ApplyToolChange} from './StudyToolResources';

const names:Record<string,string>={search_notes:'检索外部笔记',read_note:'读取外部笔记',create_note:'创建外部笔记',dictionary:'查词与翻译',unit_conversion:'单位换算',study_calculation:'学习计算',literature_search:'检索文献',reference_search:'检索参考资料'};
export default function McpStudyConnections({servers,apply}:{servers:ToolOverview['servers'];apply:ApplyToolChange}){
  const [name,setName]=useState(''),[url,setUrl]=useState(''),[token,setToken]=useState(''),[listing,setListing]=useState<Record<string,string[]>|null>(null),[grants,setGrants]=useState<Grant[]>([]);
  const reset=()=>{setListing(null);setGrants([]);};
  function select(remote:string,role:string){setGrants(old=>[...old.filter(item=>item.remote!==remote),...(role?[{remote,role}]:[])]);}
  async function submit(e:FormEvent){
    e.preventDefault();const endpoint={url:url.trim(),token:token||null};
    if(!listing){await apply(async()=>{const response=await changeStudyTool<{tools:Record<string,string[]>}>('mcp/discover','POST',endpoint);setListing(response.tools);});return;}
    if(await apply(()=>changeStudyTool('mcp','POST',{...endpoint,name:name.trim(),selections:grants}))){reset();setName('');setUrl('');setToken('');}
  }
  return <>{servers.map(server=><div className="study-server" key={server.id}><b>{server.name}</b><p>{server.selections.map(g=>g.remote).join('、')}</p>
      <button type="button" onClick={e=>void apply(()=>changeStudyTool('mcp/'+server.id,'DELETE'),e.currentTarget.closest<HTMLElement>('.study-server'))}>断开连接</button></div>)}
    <form onSubmit={e=>void submit(e)}><label>服务名称<input value={name} onChange={e=>setName(e.target.value)}/></label>
      <label>服务地址<input type="url" placeholder="https://" value={url} onChange={e=>{setUrl(e.target.value);reset();}}/></label>
      <label>访问令牌（可选）<input type="password" autoComplete="new-password" value={token} onChange={e=>{setToken(e.target.value);reset();}}/></label>
      {listing&&Object.entries(listing).map(([remote,roles])=><label key={remote}>{remote}<SearchSelect label={remote} value={grants.find(g=>g.remote===remote)?.role||''}
        options={[{value:'',label:'不启用'},...roles.map(value=>({value,label:names[value]||value}))]} onChange={role=>select(remote,role)}/></label>)}
      {listing&&!Object.keys(listing).length&&<p>这个服务没有可接入的学习工具。</p>}
      <button disabled={!url.trim()||(!!listing&&(!name.trim()||!grants.length))}>{listing?'启用所选工具':'读取工具列表'}</button>
    </form></>;
}
