import './styles/generative-settings.css';

export type GenerativeSettingsValue = { mode: 'model' | 'jev'; key_configured: boolean; revision: number };
export type GenerativeSettingsDraft = GenerativeSettingsValue & { api_key: string; clear_api_key: boolean };
export const generativeDraft = (value: GenerativeSettingsValue): GenerativeSettingsDraft => ({ ...value, api_key: '', clear_api_key: false });
export async function getGenerativeSettings(): Promise<GenerativeSettingsValue> { return request(); }
export async function saveGenerativeSettings(value: GenerativeSettingsDraft): Promise<GenerativeSettingsValue> {
  return request({ mode: value.mode, revision: value.revision, ...(value.clear_api_key ? { clear_api_key: true } : value.api_key.trim() ? { api_key: value.api_key.trim() } : {}) });
}
async function request(payload?: Record<string, unknown>): Promise<GenerativeSettingsValue> {
  const response = await fetch('/api/generative-ui', { credentials: 'include',
    ...(payload ? { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) } : {}) });
  const value = await response.json();
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : '交互演示设置未能保存');
  return value;
}

export default function GenerativeSettings({ value, disabled, onChange }: {
  value: GenerativeSettingsDraft; disabled?: boolean; onChange: (value: GenerativeSettingsDraft) => void;
}) {
  return <section id="generative-ui-settings" className="generative-settings">
    <h3>交互演示</h3>
    <fieldset disabled={disabled}><legend>此设备的判断方式</legend>
      <label className={value.mode === 'model' ? 'is-selected' : ''}><input type="radio" name="generative-decision" value="model" checked={value.mode === 'model'} onChange={() => onChange({ ...value, mode: 'model' })} /><span><strong>当前对话模型</strong><small>由回答问题的模型判断是否需要交互，以及怎样呈现。</small></span></label>
      <label className={value.mode === 'jev' ? 'is-selected' : ''}><input type="radio" name="generative-decision" value="jev" checked={value.mode === 'jev'} onChange={() => onChange({ ...value, mode: 'jev', clear_api_key: false })} /><span><strong>Jev 决策服务</strong><small>先由 Jev 选择呈现方式，再由当前模型生成内容。</small></span></label>
    </fieldset>
    {value.mode === 'jev' && <div className="generative-key">
      <p>Jev 会接收本轮问题和最近对话，用于选择呈现方式。</p>
      <label className="field"><span>Jev API 密钥{value.key_configured ? ' · 已保存' : ''}</span><input type="password" autoComplete="new-password" maxLength={4096} required={!value.key_configured} value={value.api_key} disabled={disabled} onChange={event => onChange({ ...value, api_key: event.target.value })} placeholder={value.key_configured ? '填写新密钥以替换' : '填写后启用 Jev'} /></label>
    </div>}
    {value.mode === 'model' && value.key_configured && <details><summary>Jev 密钥</summary><button type="button" className="button button--quiet button--compact" disabled={disabled} onClick={() => onChange({ ...value, clear_api_key: !value.clear_api_key, api_key: '' })}>{value.clear_api_key ? '撤销移除' : '移除已保存的密钥'}</button></details>}
  </section>;
}
