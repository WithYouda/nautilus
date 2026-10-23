import { learningRequest, type AiContextScope, type LearningRoomBrief } from './api';
export type ResumeEntry = { conversation_id: string; title: string; scope: AiContextScope; target_id: string | null; brief: LearningRoomBrief | null; anchor: NonNullable<LearningRoomBrief['path_anchor']>; preview: { message_id: string; content: string } | null };
export type HomeItem = { id: string; kind: 'task' | 'review'; title: string; plan_id: string | null; plan_title: string | null; action_id: string | null; due_at: string; status: string; estimate_min: number | null; estimate_max: number | null };
export type HomeOverview = { today: string; items: HomeItem[]; overdue: HomeItem[]; resume: ResumeEntry | null };
export type ClockState = { revision: number; period: { id: string; status: 'running' | 'paused'; seconds: number; started_at: string } | null; server_now: string };
export type Period = 'day' | 'week' | 'month' | 'year' | 'range';
export type Statistics = { kind: Period; first: string; last: string; timezone: string; span_seconds: number; seconds: number; days: number; bins: { seconds: number; segments: { start: string; end: string; seconds: number }[] }[] };
const base = '/api/learning/home';
export const homeOverview = (timezone: string) => learningRequest<HomeOverview>(`${base}/overview?${new URLSearchParams({ timezone })}`, { cache: 'no-store' });
export const resolveResume = (id: string) => learningRequest<ResumeEntry>(`${base}/resume/${encodeURIComponent(id)}`, { cache: 'no-store' });
export const getClock = () => learningRequest<ClockState>(`${base}/clock`, { cache: 'no-store' });
export const changeClock = (operation: string, expected_revision: number, request_key: string) => learningRequest<ClockState>(`${base}/clock`, { method: 'POST', body: JSON.stringify({ operation, expected_revision, request_key }) });
export const getStatistics = (kind: Period, anchor: string, timezone: string, end?: string) => learningRequest<Statistics>(`${base}/statistics?${new URLSearchParams({ kind, anchor, timezone, ...(end ? { end } : {}) })}`, { cache: 'no-store' });
export const localDate = (timezone: string) => new Intl.DateTimeFormat('en-CA', { timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date());
export const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
export const timeText = (seconds: number) => {
  const n = Math.max(0, Math.floor(seconds));
  return `${Math.floor(n / 3600).toString().padStart(2, '0')}:${Math.floor(n / 60 % 60).toString().padStart(2, '0')}:${(n % 60).toString().padStart(2, '0')}`;
};
