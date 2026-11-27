import './styles/settings-subpages.css';
import { Cpu, Eye, EyeOff, KeyRound, Layers } from 'lucide-react';
import { useState } from 'react';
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
  const [showKey, setShowKey] = useState(false);
  return <section id="generative-ui-settings" className="generative-settings sp-surface sp-subpage sp-stack">
    <div className="sp-sec"><div className="sp-sec-head" id="generative-mode"><span><b>01</b> // 呈现方式</span></div>
      <fieldset disabled={disabled} aria-labelledby="generative-mode">
        {(['model', 'jev'] as const).map(mode => <label key={mode} className={value.mode === mode ? 'is-selected' : ''}>
          <input type="radio" name="generative-decision" value={mode} checked={value.mode === mode}
            onChange={() => onChange({ ...value, mode, ...(mode === 'jev' ? { clear_api_key: false } : {}) })} />
          <span className="generative-icon">{mode === 'model' ? <Cpu size={17} /> : <Layers size={17} />}</span>
          <span className="sp-row-main"><strong>{mode === 'model' ? '当前对话模型' : 'Jev 决策服务'}</strong>
            <small className="sp-row-sub">{mode === 'model' ? '由当前模型直接生成互动内容' : '由 Jev 选择呈现方式，再由模型生成'}</small></span>
        </label>)}
      </fieldset>
    </div>
    {value.mode === 'jev' && <div className="sp-sec"><div className="sp-sec-head"><span><b>02</b> // Jev 密钥</span></div>
      <div className="sp-card is-pad">
        <label className="sp-field-label" htmlFor="generative-key-input">Jev API 密钥{value.key_configured && ' · 已保存'}</label>
        <div className="generative-key-input"><KeyRound size={16} />
          <input id="generative-key-input" type={showKey ? 'text' : 'password'} autoComplete="new-password" maxLength={4096}
            required={!value.key_configured} value={value.api_key} disabled={disabled} onChange={event => onChange({ ...value, api_key: event.target.value })}
            placeholder={value.key_configured ? '填写新密钥以替换' : '输入密钥'} />
          <button type="button" disabled={disabled} className="text-button" aria-label={showKey ? '隐藏密钥' : '显示密钥'} onClick={() => setShowKey(!showKey)}>{showKey ? <EyeOff size={16} /> : <Eye size={16} />}</button>
        </div>
        <p className="sp-hint">Jev 会读取本轮问题和最近对话。</p>
      </div>
    </div>}
    {value.mode === 'model' && value.key_configured && <details className="sp-card sp-fold"><summary>Jev 密钥</summary>
      <button type="button" className="button sp-danger" disabled={disabled} onClick={() => onChange({ ...value, clear_api_key: !value.clear_api_key, api_key: '' })}>{value.clear_api_key ? '撤销移除' : '移除已保存密钥'}</button>
    </details>}
  </section>;
}
