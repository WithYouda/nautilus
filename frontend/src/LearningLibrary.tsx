import { useSyncRefresh } from './SyncUpdates';
import { useEffect, useState } from 'react';
import { getMaterialLibrary, type MaterialVersion, type LearningRoomBrief } from './api';
import LearningRecords from './LearningRecords';
import { StudyImageRoom, StudyMarkdownImage } from "./StudyImageRoom";
import LearningMarkdown from './LearningMarkdown';
export default function LearningLibrary({ onClose, onLearning }: { onClose: () => void; onLearning: (brief: LearningRoomBrief) => void }) {
  const query=new URLSearchParams(window.location.search);
  const [tab,setTab]=useState<'records'|'materials'>(()=>query.get('library')==='materials'?'materials':'records');
  const [materials,setMaterials]=useState<MaterialVersion[]|null>(null),[error,setError]=useState(''),[reload,setReload]=useState(0);
  useSyncRefresh(() => setReload(n => n + 1));
  useEffect(()=>{if(tab!=='materials')return;let alive=true;setError('');void getMaterialLibrary().then(v=>{if(alive)setMaterials(v.versions);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[tab,reload]);
  return <div className="workspace-library"><nav className="library-tabs" aria-label="学习库内容"><button aria-pressed={tab==='records'} onClick={()=>setTab('records')}>成果与记录</button><button aria-pressed={tab==='materials'} onClick={()=>setTab('materials')}>资料</button></nav>{tab==='records'?<LearningRecords onClose={onClose} onLearning={onLearning}/>:<section className="workspace-page"><h1>资料</h1>{error?<p role="alert">{error} <button onClick={()=>setReload(n=>n+1)}>重试</button></p>:!materials?<p>正在读取资料…</p>:!materials.length?<p>还没有保存到资料库的内容。可以在学习对话中保存资料。</p>:materials.map(m=><details className="library-material" key={m.id}><summary>{m.title||'未命名资料'} <small>v{m.version}</small></summary>{m.original?.media_type.startsWith('image/') ? <StudyImageRoom kind="conversation" id={null}><StudyMarkdownImage src={'/api/materials/library/versions/' + encodeURIComponent(m.id) + '/image'} alt={m.original.filename}/></StudyImageRoom> : m.content?<LearningMarkdown>{m.content}</LearningMarkdown>:<p>正文当前不可读取。</p>}</details>)}</section>}</div>;
}
