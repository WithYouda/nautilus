import type { TeachingMethod } from './api';
import type { SearchSelection } from './SearchControls';

export type ConflictPolicy = 'ask' | 'balanced' | 'materials';
export type AuxiliaryModel = { provider_profile_id: string; provider_model_id: string };
export type PromptKey = 'title' | 'chat' | 'suggestion' | 'ocr';
export const defaultOverrides: Record<PromptKey,string|null> = {title:null, chat:null, suggestion:null, ocr:null};
export type UserPreferences = { prompts?:Record<PromptKey,string|null>; default_prompts?:Record<PromptKey,string>; suggestion_model?: AuxiliaryModel | null; title_model?: AuxiliaryModel | null; show_answer_metrics?: boolean; teacher_display_name?: string; statistics_timezone?: string | null; teaching_mode: TeachingMethod; conflict_policy: ConflictPolicy; search: Pick<SearchSelection, 'mode' | 'service_id' | 'parameters'> };

async function preferencesRequest(init?: RequestInit): Promise<UserPreferences> {
  let response: Response;
  try {
    response = await fetch('/api/preferences', {
      ...init,
      credentials: 'include',
      headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}), ...init?.headers },
    });
  } catch {
    throw new Error('无法连接本地服务，请检查服务状态。');
  }
  const body = await response.json().catch(() => null) as { detail?: string } | UserPreferences | null;
  if (!response.ok) throw new Error(body && 'detail' in body && typeof body.detail === 'string' ? body.detail : `学习设置请求失败（${response.status}）。`);
  if (!body || !('conflict_policy' in body) || !('search' in body)) throw new Error('学习设置返回了无法读取的结果。');
  const value = body as UserPreferences;
  return { ...value, teaching_mode: value.teaching_mode ?? 'stepwise' };
}

let reading:Promise<UserPreferences>|undefined;
export function getPreferences(){
  if(!reading){
    const request=preferencesRequest().finally(()=>{if(reading===request)reading=undefined;});
    reading=request;
  }
  return reading;
}
export async function savePreferences(value: UserPreferences): Promise<UserPreferences> {
  const saved = await preferencesRequest({ method: 'PUT', body: JSON.stringify({...value,default_prompts:undefined}) });
  window.dispatchEvent(new CustomEvent<UserPreferences>('nautilus:preferences-changed', { detail: saved }));
  return saved;
}
