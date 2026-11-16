import { deviceTimeZone } from './device-timezone';
import { PythonSettings } from "./PythonCode";
import PersonaSettings from './PersonaSettings';
import { useEffect, useState, type FormEvent } from 'react';
import { listAiProviders, type AiProvider, type TeachingMethod } from './api';
import DialogPortal from './DialogPortal';
import SearchControls from './SearchControls';
import { getPreferences, savePreferences, type ConflictPolicy, type UserPreferences } from './preferences';
import './styles/settings.css';
import { DiagnosticSettings } from './Diagnostics';
import ObsidianSettings from './ObsidianSettings';
import ImageModelSettings from './ImageModelSettings';
import TeachingRecordSettings from './TeachingRecordSettings';
import AdaptiveLearningSettings from './AdaptiveLearningSettings';
import BackgroundCoachSettings from './BackgroundCoachSettings';
import CoachReminderSettings from './CoachReminderSettings';
import GenerativeSettings, { generativeDraft, getGenerativeSettings, saveGenerativeSettings, type GenerativeSettingsDraft, type GenerativeSettingsValue } from './GenerativeSettings';

export type SettingsSection = 'general' | 'search' | 'provider' | 'coach' | 'reminders' | 'statistics' | 'diagnostics';
const initial: UserPreferences = { teaching_mode: 'stepwise', conflict_policy: 'ask', search: { mode: 'off' } };

export default function Settings({ open, section, provider, onClose, onOpenSearchSettings, onOpenProviderSettings }: {
  open: boolean; section: SettingsSection; provider: AiProvider | null; onClose: () => void;
  onOpenSearchSettings: () => void; onOpenProviderSettings: () => void;
}) {
  const [providers, setProviders] = useState<AiProvider[]>([]);
  const [draft, setDraft] = useState<UserPreferences>(initial);
  const [baseline, setBaseline] = useState<UserPreferences>(initial);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [generativeBaseline, setGenerativeBaseline] = useState<GenerativeSettingsValue>({ mode: 'model', key_configured: false, revision: 0 });
  const [generative, setGenerative] = useState<GenerativeSettingsDraft>(() => generativeDraft(generativeBaseline));
  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true); setLoaded(false); setError('');
    void Promise.all([getPreferences(), listAiProviders(), getGenerativeSettings()]).then(([value, models, generated]) => { if (active) { setDraft(value); setBaseline(value); setProviders(models); setGenerativeBaseline(generated); setGenerative(generativeDraft(generated)); setLoaded(true); } })
      .catch(cause => { if (active) setError(cause instanceof Error ? cause.message : '无法读取学习设置。'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open]);
  useEffect(() => { if (open && loaded) { const id = {coach:'background-coach-settings', reminders:'coach-reminder-settings', statistics:'statistics-settings', provider:'auxiliary-model-settings', diagnostics:'diagnostic-settings'}[section as 'coach' | 'reminders' | 'statistics' | 'provider' | 'diagnostics']; if(id) document.getElementById(id)?.scrollIntoView({ block: 'start' }); } }, [open, loaded, section]);
  if (!open) return null;
  const preferencesDirty = JSON.stringify(draft) !== JSON.stringify(baseline);
  const generativeDirty = generative.mode !== generativeBaseline.mode || Boolean(generative.api_key.trim()) || generative.clear_api_key;
  const dirty = preferencesDirty || generativeDirty;
  const close = () => { if (!dirty || window.confirm('有未保存的设置，确定放弃修改吗？')) { setGenerative(generativeDraft(generativeBaseline)); onClose(); } };
  const save = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setError('');
    try {
      if (preferencesDirty) { const value = await savePreferences(draft); setDraft(value); setBaseline(value); }
      if (generativeDirty) { const value = await saveGenerativeSettings(generative); setGenerativeBaseline(value); setGenerative(generativeDraft(value)); }
    }
    catch (cause) { setError(cause instanceof Error ? cause.message : '保存失败。'); }
    finally { setSaving(false); }
  };
  return <DialogPortal><div className="dialog-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
    <section className="unified-settings-dialog" role="dialog" aria-modal="true" aria-labelledby="unified-settings-title">
      <header className="dialog-header"><div><p className="eyebrow">NAUTILUS SETTINGS</p><h2 id="unified-settings-title">设置</h2></div><button className="icon-button" type="button" onClick={close} aria-label="关闭设置">×</button></header>
      {loading ? <p className="unified-settings-loading">正在加载设置…</p> : !loaded ? <p className="form-error unified-settings-error" role="alert">{error || '无法读取学习设置。'}请关闭后重试。</p> : <form onSubmit={event => void save(event)}>
        <div className="unified-settings-body">
          <section id="statistics-settings" className={section === 'statistics' ? 'is-target' : ''}><h3>学习记录</h3>
            <label className="field"><span>统计时区</span><select value={draft.statistics_timezone == null ? 'device' : 'custom'} onChange={event=>setDraft(current=>({...current,statistics_timezone:event.target.value==='device'?null:deviceTimeZone()}))}><option value="device">跟随当前设备</option><option value="custom">指定时区</option></select></label>
            {draft.statistics_timezone != null && <label className="field"><span>指定时区</span><input list="statistics-timezones" value={draft.statistics_timezone} onChange={event=>setDraft(current=>({...current,statistics_timezone:event.target.value}))}/><datalist id="statistics-timezones">{['Asia/Shanghai','Asia/Tokyo','Europe/London','America/New_York','Australia/Lord_Howe','UTC'].map(zone=><option key={zone} value={zone}/>)}</datalist></label>}
            <details><summary>统计说明</summary><p>时长来自主动开始、暂停和结束的计时。暂停不计入，重叠区间只计算一次；结束后进入历史统计。</p><p>有有效计时时长的日期计为学习一天。跨日按查看时区划分；夏令时重复时段合并，明细保留时区偏移。修改查看时区不改原始记录。</p><p>日视图每根刻度为1小时；周视图每天6个4小时时段，共42根；月视图按日，年视图按月。过去没有有效计时区间的记录保留，但不补算时长。</p></details>
          </section>
          <section><h3>学习偏好</h3>
            <label className="field"><span>老师展示名</span><input maxLength={40} value={draft.teacher_display_name ?? "老师"} onChange={event => setDraft(current => ({ ...current, teacher_display_name: event.target.value }))} placeholder="老师" /></label>
            <small className="form-hint">留空恢复为“老师”。</small>
            <label className="field"><span>默认学习方式</span><select value={draft.teaching_mode} onChange={event => setDraft(current => ({ ...current, teaching_mode: event.target.value as TeachingMethod }))}>
              <option value="stepwise">分步讲解</option><option value="socratic">提问引导</option><option value="feynman">费曼复述</option><option value="practice_first">练习优先</option><option value="project">项目实践</option><option value="adaptive">个人自适应</option>
            </select></label>
            {draft.teaching_mode === 'feynman' && <p>先用自己的话解释，再根据反馈补充。</p>}
            {draft.teaching_mode === 'practice_first' && <p>先做一道题，根据反馈补充；点“下一题”才继续。</p>}
            {draft.teaching_mode === 'project' && <p>围绕一个小作品实践，根据反馈修改；点“下一步”才继续。</p>}
            {draft.teaching_mode === 'adaptive' && <p>按当前任务和已确认偏好选择教法，新的偏好建议会在这里等待确认。</p>}
            <small className="form-hint">用于之后未单独调整的对话请求；已保存的回答保持原样。</small>
            <AdaptiveLearningSettings />
            <TeachingRecordSettings provider={provider} />
          </section>
          <section><h3>对话显示</h3><label className="answer-metrics-setting"><input type="checkbox" checked={Boolean(draft.show_answer_metrics)} onChange={event => setDraft(current => ({ ...current, show_answer_metrics: event.target.checked }))}/>在每条回答底部显示生成信息</label></section>
          <PersonaSettings />
          <PythonSettings />
          <CoachReminderSettings />
          <BackgroundCoachSettings />
          <section className={section === 'general' ? 'is-target' : ''}><h3>资料与回答</h3><p>新上传且读取成功的资料会成为当前对话可参考来源。遇到影响答案的实质冲突时，默认怎样处理？</p>
            <label className="field"><span>资料冲突默认方式</span><select value={draft.conflict_policy} onChange={event => setDraft(current => ({ ...current, conflict_policy: event.target.value as ConflictPolicy }))}>
              <option value="ask">询问我（推荐）</option><option value="balanced">由 AI 综合判断</option><option value="materials">以所选资料为准</option>
            </select></label><small className="form-hint">对话中的选择可覆盖此默认值。资料优先表示本次学习口径，并不代表资料一定正确。</small>
          </section>
          <section className={section === 'search' ? 'is-target' : ''}><h3>联网搜索</h3><p>上传或选用资料不会自动关闭联网。这里设置未单独调整的对话所用默认模式；对话中仍可单独调整。</p>
            <div className="unified-search-choice"><span>默认模式</span><SearchControls value={draft.search} onChange={search => setDraft(current => ({ ...current, search }))} providerKind={provider?.api_protocol} provider={provider} modelId={provider?.default_model?.model_id || provider?.model} modelDisplayName={provider?.default_model?.display_name} onOpenSettings={onOpenSearchSettings} /></div>
            <button className="button button--quiet" type="button" onClick={onOpenSearchSettings}>管理搜索服务与高级设置</button>
          </section>
          <section id="auxiliary-model-settings"><h3>功能模型</h3>
            {(['suggestion_model', 'title_model'] as const).map(key => {
              const selected = draft[key];
              const value = selected ? `${selected.provider_profile_id}:${selected.provider_model_id}` : '';
              const exists = providers.some(p => p.models?.some(m => `${p.id}:${m.id}` === value));
              return <label className="field" key={key}><span>{key === 'suggestion_model' ? '建议生成模型' : '标题生成模型'}</span>
                <select value={value} onChange={event => { const [provider_profile_id, provider_model_id] = event.target.value.split(':'); setDraft(current => ({ ...current, [key]: event.target.value ? { provider_profile_id, provider_model_id } : null })); }}>
                  <option value="">跟随当前对话模型</option>
                  {value && !exists && <option value={value} disabled>原模型已不可用</option>}
                  {providers.map(p => <optgroup key={p.id} label={p.display_name}>{p.models?.map(m => <option key={m.id} value={`${p.id}:${m.id}`} disabled={!p.enabled || !p.has_api_key || !m.enabled || m.discovery_status === 'unavailable'}>{m.display_name || m.model_id}</option>)}</optgroup>)}
                </select>
              </label>;
            })}
          </section>
          <GenerativeSettings value={generative} disabled={saving} onChange={setGenerative} />
          <section className={section === 'provider' ? 'is-target' : ''}><h3>AI 提供方</h3><p>配置模型、协议与凭据。</p><button className="button button--quiet" type="button" onClick={onOpenProviderSettings}>打开提供方设置</button></section>
          <section id="diagnostic-settings"><DiagnosticSettings expanded={section === 'diagnostics'} onOpen={() => { if (!dirty || window.confirm('有未保存的设置，确定放弃修改吗？')) { onClose(); window.dispatchEvent(new Event('nautilus:open-diagnostics')); } }} /></section>
          <ImageModelSettings />
          <ObsidianSettings />
        </div>
        {error && <p className="form-error unified-settings-error" role="alert">{error}</p>}
        <footer className="dialog-actions unified-settings-actions"><span>{dirty ? '有未保存的修改' : '设置已保存'}</span><button className="button button--quiet" type="button" onClick={close}>关闭</button><button className="button button--dark" type="submit" disabled={saving || !dirty}>{saving ? '保存中…' : '保存默认设置'}</button></footer>
      </form>}
    </section></div></DialogPortal>;
}
