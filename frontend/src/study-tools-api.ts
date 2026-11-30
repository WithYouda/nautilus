import { learningRequest } from './api';

export type ImageSelection = { provider_profile_id: string | null; provider_model_id: string | null };
export type HostedPrefs = { image_generation: boolean; url_context: boolean; image_model: string };
export type HostedStatus = HostedPrefs & { available: ('image_generation' | 'url_context')[] };
export type Grant = { role: string; remote: string };
export type ToolOverview = {
  memories: { topic: string; content: string }[];
  skills: { id: string; name: string; content: string; enabled: boolean }[];
  workspace: { root: string; allow_proposals: boolean } | null;
  proposals: { id: string; path: string; content: string }[];
  servers: { id: string; name: string; selections: Grant[] }[];
};
export const imageModel = (value?: ImageSelection) => learningRequest<ImageSelection>('/api/ai/image-generation-model',
  value && { method: 'PUT', body: JSON.stringify(value) });
export function modelToolSettings(provider: string, model: string, settings?: HostedPrefs) {
  const query = new URLSearchParams({ provider_profile_id: provider, provider_model_id: model });
  return learningRequest<HostedStatus>('/api/ai/hosted-tools?' + query,
    settings && { method: 'PUT', body: JSON.stringify(settings) });
}
export const learningToolOverview = () => learningRequest<ToolOverview>('/api/study-tools');
export function changeStudyTool<T = unknown>(path: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', data?: unknown) {
  return learningRequest<T>('/api/study-tools/' + path, { method, body: data === undefined ? undefined : JSON.stringify(data) });
}
