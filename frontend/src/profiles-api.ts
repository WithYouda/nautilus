import { learningRequest } from './api';
import { COACH_SESSION_KEY } from './coach-conversation-api';

export type LocalProfile = {
  id: string;
  name: string;
  is_active: boolean;
  created_at: string;
  dossier: {
    started_date: string | null;
    days_since_start: number;
    total_minutes: number;
    active_days: number;
    session_count: number;
    daily_avg_minutes: number;
    top_topic: string | null;
  };
};
export type ProfileDirectory = { active_profile_id: string; profiles: LocalProfile[] };
type Handoff = { active_profile_id: string; switched: boolean; requires_native_restart: boolean };
const path = '/api/profiles';
export const listProfiles = () => learningRequest<ProfileDirectory>(path);
export async function renameProfile(id: string, name: string) {
  const result = await learningRequest<LocalProfile | { profile: LocalProfile }>(path + '/' + encodeURIComponent(id), {
    method: 'PATCH', body: JSON.stringify({ name }),
  });
  return 'profile' in result ? result.profile : result;
}
export const createProfile = (name: string, switchNow: boolean) =>
  learningRequest<Handoff & { profile: LocalProfile }>(path, {
    method: 'POST', body: JSON.stringify({ name, switch: switchNow }),
  });
export const switchProfile = (id: string) =>
  learningRequest<Handoff>(path + '/' + encodeURIComponent(id) + '/switch', { method: 'POST' });

export function enterProfile(result: Handoff) {
  if (!result.switched) return;
  try {
    for (const key of ['nautilus.ai.learning-room', COACH_SESSION_KEY, 'nautilus.coach.conversation']) {
      sessionStorage.removeItem(key);
    }
  } catch { /* WebViews with disabled storage have no persisted drafts. */ }
  if (result.requires_native_restart) {
    const bridge = (window as Window & { NautilusSession?: { restartForProfile?: (id: string) => void } }).NautilusSession;
    if (!bridge?.restartForProfile) throw new Error('当前应用无法切换用户，请更新后重试。');
    bridge.restartForProfile(result.active_profile_id);
  } else {
    window.location.replace('/?view=home');
  }
}
