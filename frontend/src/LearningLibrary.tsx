import { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { ChevronDown, FileText, Image as ImageIcon, Network, Search, X } from 'lucide-react';
import { getMaterialLibrary, type LearningRoomBrief, type MaterialVersion } from './api';
import LearningRecords from './LearningRecords';
import LearningMarkdown from './LearningMarkdown';
import { StudyImageRoom, StudyMarkdownImage } from './StudyImageRoom';
import { useSyncRefresh } from './SyncUpdates';
import './styles/learning-library.css';

function MaterialCard({ material }: { material: MaterialVersion }) {
  const [expanded, setExpanded] = useState(false);
  const image = material.original?.media_type.startsWith('image/');
  const Icon = image ? ImageIcon : FileText;
  return <article className="lib-material">
    <button type="button" className="lib-material-head" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      <span className={'lib-material-icon' + (image ? ' is-image' : '')}><Icon size={19}/></span>
      <span className="lib-material-name"><strong>{material.title || '未命名资料'}</strong><small>{image ? '图片' : '文本笔记'} <span>v{material.version}</span></small></span>
      <ChevronDown size={16} className="lib-chevron"/>
    </button>
    {image && <StudyImageRoom kind="conversation" id={null}><StudyMarkdownImage className="lib-picture" src={'/api/materials/library/versions/' + encodeURIComponent(material.id) + '/image'} alt={material.original!.filename}/></StudyImageRoom>}
    {expanded ? <div className="lib-material-body">{material.content ? <LearningMarkdown>{material.content}</LearningMarkdown> : <p>{image ? material.original?.filename : '正文当前不可读取。'}</p>}</div>
      : !image && material.content && <div className="lib-excerpt"><ReactMarkdown allowedElements={['p', 'strong', 'em', 'code']} unwrapDisallowed skipHtml>{material.content.slice(0, 400)}</ReactMarkdown></div>}
  </article>;
}

function Materials({ materials, error, retry }: { materials: MaterialVersion[] | null; error: string; retry: () => void }) {
  const [search, setSearch] = useState('');
  const [type, setType] = useState('全部');
  const term = search.trim().toLocaleLowerCase();
  const matches = materials?.filter(m => (type === '全部' || type === (m.original?.media_type.startsWith('image/') ? '图片' : '文本笔记'))
    && [m.title, m.content, m.original?.filename].some(value => !term || value?.toLocaleLowerCase().includes(term)));
  return <section className="lib-materials"><h2 className="lib-sr-only">资料</h2>
    <div className="lib-search"><Search size={16}/><input aria-label="搜索资料" placeholder="搜索资料标题或内容…" value={search} onChange={e => setSearch(e.target.value)}/>
      {search && <button type="button" aria-label="清空搜索" onClick={() => setSearch('')}><X size={16}/></button>}
    </div>
    <div className="lib-filters" role="group" aria-label="资料类型">{['全部', '图片', '文本笔记'].map(label =>
      <button key={label} aria-pressed={type === label} onClick={() => setType(label)}>{label}</button>)}</div>
    {error && <p role="alert">{error} <button className="button" onClick={retry}>重试</button></p>}
    {!materials && !error && <p role="status">正在读取资料…</p>}
    {materials && !matches?.length && <p className="lib-empty">{materials.length ? '没有匹配的资料，试试其他关键词或类型。' : '还没有保存到资料库的内容。可以在学习对话中保存资料。'}</p>}
    <div className="lib-material-grid">{matches?.map(m => <MaterialCard key={m.id} material={m}/>)}</div>
  </section>;
}

export default function LearningLibrary({ onClose, onLearning }: { onClose: () => void; onLearning: (brief: LearningRoomBrief) => void }) {
  const [materials, setMaterials] = useState<MaterialVersion[] | null>(null);
  const [materialError, setMaterialError] = useState('');
  const [reloadMaterials, setReloadMaterials] = useState(0);
  useSyncRefresh(() => setReloadMaterials(n => n + 1));
  useEffect(() => {
    let active = true;
    setMaterialError('');
    getMaterialLibrary().then(value => { if (active) setMaterials(value.versions); }).catch(e => { if (active) setMaterialError(e.message); });
    return () => { active = false; };
  }, [reloadMaterials]);
  return <LearningRecords onClose={onClose} onLearning={onLearning} renderLibrary={({ query, navigate, items, subview, openGraph, records }) => {
    const materialsTab = query.get('library') === 'materials';
    return <div className="workspace-library">
    {!subview && <><header className="lib-header"><h1>学习库</h1>
      <button className="lib-graph-button" onClick={openGraph}><Network size={16}/>成果图</button>
    </header>
    <nav className="library-tabs" aria-label="学习库内容">
      <button aria-pressed={!materialsTab} onClick={() => navigate({ library: null })}>成果与记录 <span className="lib-tab-count" aria-hidden="true">{items?.length ?? '–'}</span></button>
      <button aria-pressed={materialsTab} onClick={() => navigate({ library: 'materials' })}>资料 <span className="lib-tab-count" aria-hidden="true">{materials?.length ?? '–'}</span></button>
    </nav></>}
    {materialsTab && !subview ? <Materials materials={materials} error={materialError} retry={() => setReloadMaterials(n => n + 1)}/> : records}
    </div>;
  }}/>;
}
