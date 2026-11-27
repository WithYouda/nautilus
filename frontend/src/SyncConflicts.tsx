import './styles/settings-subpages.css';
import { useSyncRefresh } from './SyncUpdates';
import { useEffect, useRef, useState } from 'react';
import DialogPortal from './DialogPortal';
import DeviceSync from './DeviceSync';
import { getDeviceSync, type DeviceSyncState } from './device-sync-api';
import CoreConflictHistory from './CoreConflictHistory';
import { getConflicts, getConflict, resolveConflict, type Conflict, type ConflictPreview } from './sync-conflicts-api';
import { getPreferences } from './preferences';
import './styles/sync-conflicts.css';

const names: Record<string, string> = { business_setting: '学习设置', reading_state: '阅读与资料选择', criterion_availability: '验证标准', display_profile: '个人信息', dashboard_layout: '首页布局', conversation: '对话', material_membership: '资料归属', reminder_preferences: '提醒设置', learning_stream: '学习记录' };
const labels: Record<string, string> = {
  value: '设置', family: '设置类别', display_name: '展示名', timezone: '时区', teacher_display_name: '老师展示名', statistics_timezone: '统计时区', teaching_mode: '学习方式', conflict_policy: '资料与通用知识不一致时', search: '搜索', mode: '模式', result_size: '搜索结果数', max_requests: '搜索次数', knowledge_max_requests: '知识库检索次数',
  title: '标题', status: '状态', deleted_at: '移除时间', title_source: '标题来源', context_scope: '上下文', kind: '类型', target_id: '关联内容', plan_id: '计划', task_id: '任务', links: '关联内容', link_role: '用途', conversation_id: '对话',
  scope_kind: '范围', scope_id: '关联内容', state: '当前选择', leaf_id: '回答', paths: '分支', source_scope: '资料范围', version_ids: '资料', image_version_ids: '图片资料', knowledge_base: '知识库', search_override: '本次搜索',
  reason: '可用状态', changed_at: '变更时间', in_library: '保留在资料库', library_created_at: '加入时间', library_removed_at: '移除时间', native_versions: '原始资料', version_id: '资料版本',
  settings: '设置', followup_enabled: '追加提醒', quiet_enabled: '免打扰', study_times: '学习时间', weekdays: '星期', time: '时间', followup_delay_minutes: '追加间隔（分钟）', max_per_day: '每日上限', quiet_start: '免打扰开始', quiet_end: '免打扰结束',
  config: '当前布局', templates: '保存的布局', modules: '模块', source_template_id: '使用的布局', type: '类型', visible: '显示', enabled: '启用', order: '顺序', width: '宽度', height: '高度', x: '横向位置', y: '纵向位置',
  rules: '已确认偏好', configuration: '偏好', scenario: '场景', method: '方法', start: '开始方式', help: '帮助方式', history: '历史', suppressed: '停用的偏好', handled: '已处理建议', dismissed: '已忽略建议', reconsidered: '重新考虑的建议', source: '来源', candidate_id: '原建议', end: '结束位置',
  active_id: '当前人格', profiles: '人格', versions: '版本', assignments: '指定范围', name: '名称', description: '说明', style: '风格', character_name: '角色名', identity: '身份', scenario_rules: '场景规则', address: '称呼', tone: '语气', phrasing: '表达', detail: '详略', reminders: '提醒风格', traits: '特点', version: '版本', model: '生成时模型',
  origin: '分支来源', origins: '分支来源', merges: '合并来源', merge: '合并', run_id: '回答记录', format: '格式', provider_profile_id: '提供方', provider_model_id: '模型',
};
const values: Record<string, string> = { 'learning-preferences': '学习偏好', 'search-settings': '搜索偏好', 'adaptive-learning': '自适应偏好', 'persona-profiles': '人格', stepwise: '逐步讲解', socratic: '启发式提问', feynman: '费曼学习', practice_first: '先练后学', project: '项目实践', adaptive: '个人自适应', ask: '先询问', balanced: '综合考虑', materials: '以资料为准', off: '关闭', native: '模型内置搜索', external: '联网搜索', unspecified: '未指定', reference: '参考', only: '仅使用选定资料', active: '使用中', archived: '已归档', retired: '已停用', available: '可用', manual: '手动命名', ai: '自动命名', fallback: '从问题生成', placeholder: '默认标题', conversation: '对话', discussion: '讨论', plan: '计划', task: '任务', primary: '主要关联', obsidian_local: 'Obsidian', independent: '独立学习' };
const hidden = new Set(['owner_id', 'id', 'schema_version', 'revision', 'created_at', 'updated_at', 'last_message_at', 'title_generated_at', 'title_revision', 'title_proof', 'conversation_kind', 'source_kind', 'conversation_schema', 'reading_schema', 'material_schema', 'assessment_schema', 'evidence_schema', 'selection_schema', 'native_history', 'replaces', 'baseline_fences', 'private_dispositions', 'claim_dispositions', 'material_tombstones', 'message_tombstones', 'turn_tombstones', 'erased_runs', 'cleared_versions']);
type Field = { path: string; label: string; text: string };
function fields(value: unknown, path = '', label = ''): Field[] {
  if (value && typeof value === 'object' && !Array.isArray(value) && 'source_body' in value) return fields(value.source_body, path, label);
  if (value === null || typeof value !== 'object') return [{ path, label, text: value === null ? '未设置' : typeof value === 'boolean' ? (value ? '是' : '否') : values[String(value)] ?? (String(value) || '空') }];
  const entries = Array.isArray(value) ? value.map((item, index) => [String(index), item] as const) : Object.entries(value).filter(([key]) => !hidden.has(key));
  if (!entries.length) return [{ path, label, text: '无' }];
  return entries.flatMap(([key, item]) => fields(item, `${path}/${key}`, [label, Array.isArray(value) ? `第 ${Number(key) + 1} 项` : labels[key] ?? key].filter(Boolean).join(' · ')));
}
function VersionContent({ body, changed }: { body: Record<string, unknown>; changed: Set<string> }) {
  const rows = fields(body), differences = rows.filter(row => changed.has(row.path)), common = rows.filter(row => !changed.has(row.path));
  const render = (items: Field[]) => <dl>{items.map(row => <div key={row.path}><dt>{row.label}</dt><dd>{row.text}</dd></div>)}</dl>;
  return <>{differences.length ? render(differences) : <p>没有不同的内容。</p>}{common.length > 0 && <details><summary>查看相同内容</summary>{render(common)}</details>}</>;
}
function differentFields(preview: ConflictPreview) {
  const maps = preview.versions.map(version => new Map(fields(version.body).map(row => [row.path, row.text])));
  return new Set([...new Set(maps.flatMap(map => [...map.keys()]))].filter(path => new Set(maps.map(map => map.get(path))).size > 1));
}

export default function SyncConflicts() {
  const [devicesState,setDevicesState]=useState<DeviceSyncState|null>(null);
  const [inventory, setInventory] = useState<{ enabled: boolean; items: Conflict[] } | null>(null);
  const [open, setOpen] = useState(false), [target, setTarget] = useState<Conflict | null>(null), [preview, setPreview] = useState<ConflictPreview | null>(null);
  const [listError, setListError] = useState('');
  const [selected, setSelected] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false), [notice, setNotice] = useState('');
  const [epoch, setEpoch] = useState(0), [loading, setLoading] = useState(false);
  const panel = useRef<HTMLElement>(null), trigger = useRef<HTMLButtonElement>(null), operation = useRef(false);
  useSyncRefresh(() => setEpoch(n => n + 1), busy);
  useEffect(()=>{let active=true;getDeviceSync().then(value=>{if(active)setDevicesState(value);}).catch(()=>{});return()=>{active=false;};},[epoch]);
  useEffect(() => { let active = true; getConflicts().then(value => { if (active) { setInventory(value); setListError(''); } }).catch(() => { if (active) setListError('无法读取设备同步状态。'); }); return () => { active = false; }; }, [epoch]);
  useEffect(() => {
    let active = true; setPreview(null); setSelected('');
    if (open && target) { setLoading(true); getConflict(target).then(value => { if (active) { setPreview(value); setError(''); } }).catch(reason => { if (active) setError(reason instanceof Error ? reason.message : '无法读取版本。'); }).finally(() => { if (active) setLoading(false); }); }
    return () => { active = false; };
  }, [open, target, epoch]);
  useEffect(() => { if (open) panel.current?.focus();  }, [open]);
  function close() { if (!operation.current) { setOpen(false); setTarget(null); setNotice(''); setError(''); trigger.current?.focus(); } }
  async function confirm() {
    if (!preview || preview.heads.length < 2 || !selected || operation.current) return;
    operation.current = true; setBusy(true); setError('');
    try {
      await resolveConflict(preview, selected); setNotice('已使用所选版本。'); setTarget(null); setPreview(null); setSelected(''); setEpoch(value => value + 1);
      void getPreferences().then(preferences => window.dispatchEvent(new CustomEvent('nautilus:preferences-changed', { detail: preferences }))).catch(() => {});
    } catch (reason) { setError(reason instanceof Error ? reason.message : '无法应用所选版本。'); setSelected(''); setPreview(null); }
    finally { operation.current = false; setBusy(false); }
  }
  if (inventory && !inventory.enabled && devicesState && !devicesState.available) return <div className="sp-surface sp-subpage sp-sec">
    <div className="sp-sec-head"><span><b>01</b> // 设备同步</span></div><div className="sp-card is-pad"><p className="sp-hint">当前设备暂不支持配对。</p></div>
  </div>;
  if (!inventory && !listError) return null;
  const changed = preview ? differentFields(preview) : new Set<string>();
  const devices = preview ? [...new Set(preview.versions.flatMap(version => [version.revision.origin_device_id, ...(version.history ?? []).map(item => item.source_device_id)]))] : [];
  const shared = new Set((preview?.versions[0]?.history ?? []).map(item => item.event.event_id).filter(id => preview?.versions.every(version => version.history?.some(item => item.event.event_id === id))));
  return <>
    {devicesState?.available && <DeviceSync initial={devicesState} onChanged={() => setEpoch(value => value + 1)} />}
    {(inventory?.enabled || listError) && <button className="sync-settings-link sp-row" ref={trigger} onClick={() => { setOpen(true); setEpoch(value => value + 1); }}>
      <span className="sp-row-title">内容版本冲突</span><span>{listError ? '重新读取' : `${inventory?.items.length ?? 0} 项`}</span>
    </button>}
    {open && <DialogPortal><div className="dialog-backdrop sync-conflict-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}><section className="sync-conflict-dialog sp-surface sp-subpage" role="dialog" aria-modal="true" aria-labelledby="sync-conflict-title" tabIndex={-1} ref={panel} onKeyDown={event => {
      if (event.key === 'Escape') { event.stopPropagation(); close(); }
      if (event.key === 'Tab') { const nodes = [...(panel.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), summary') ?? [])]; const first = nodes[0], last = nodes.at(-1); if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { event.preventDefault(); last?.focus(); } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); } }
    }}>
      <header><h2 id="sync-conflict-title">{target ? names[target.kind] ?? '学习内容' : '内容版本冲突'}</h2><button className="text-button" disabled={busy} onClick={close}>关闭</button></header>
      <div className="sync-conflict-scroll">
        {(error || listError) && <p role="alert" className="form-error">{error || listError} <button className="text-button" disabled={busy} onClick={() => { setError(''); setEpoch(value => value + 1); }}>重新读取</button></p>}
        {notice && <p role="status">{notice}</p>}
        {!target ? <>{inventory?.items.length ? <><p>选择要保留使用的版本。</p><div className="sync-conflict-list">{inventory.items.map((item, index) => <button key={`${item.kind}:${item.object_id}`} onClick={() => { setNotice(''); setError(''); setTarget(item); }} disabled={!item.resolvable}><strong>{names[item.kind] ?? '学习内容'} {index + 1}</strong><span>{item.versions} 个版本{item.resolvable ? ' · 查看差异' : ' · 暂时无法选择'}</span></button>)}</div></> : inventory?.enabled?<p>没有待选择的版本。</p>:null}</> : <>
          {loading ? <p role="status">正在读取版本…</p> : preview && <><p>所选版本将用于后续学习，其他版本仍保留在历史中。</p><div className="sync-conflict-versions">{preview.versions.map((version, index) => <article key={version.revision_id} className={selected === version.revision_id ? 'is-selected' : ''}>
            <label><input type="radio" name="sync-version" checked={selected === version.revision_id} disabled={busy} onChange={() => setSelected(version.revision_id)} /><strong>版本 {index + 1}</strong>{preview.selected === version.revision_id && <span>当前使用</span>}</label>
            <p className="sync-version-origin">设备 {devices.indexOf(version.revision.origin_device_id) + 1} · {new Date(version.revision.created_at).toLocaleString('zh-CN')}</p>
            {preview.kind === 'learning_stream' ? <CoreConflictHistory history={version.history ?? []} shared={shared} devices={devices}/> : <VersionContent body={version.body} changed={changed}/>}
          </article>)}</div></>}
        </>}
      </div>
      <footer><button className="button button--quiet" disabled={busy} onClick={() => { if (target) { setTarget(null); setError(''); } else close(); }}>{target ? '返回列表' : '完成'}</button>{target && <button className="button button--dark" disabled={busy || !preview || preview.heads.length < 2 || !selected || loading} onClick={() => void confirm()}>{busy ? '正在应用…' : '使用所选版本'}</button>}</footer>
    </section></div></DialogPortal>}
  </>;
}
