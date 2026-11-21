import type { AuthStatus } from './api';
import type { CoachView } from './background-coach-api';
import type { HomeOverview, Statistics } from './home-api';
import type { UserPreferences } from './preferences';

export type ColdBootPayload = {
  device_zone?: string;
  stats_zone?: string;
  anchor?: string;
  auth?: AuthStatus;
  preferences?: UserPreferences;
  overview?: HomeOverview;
  stats?: Statistics;
  coach?: CoachView | null;
};

type BootWindow = Window & {
  __NAUTILUS_BOOT__?: ColdBootPayload;
  NautilusStartup?: { mark: (stage: string) => void };
};

function consumeBoot(): ColdBootPayload | null {
  if (typeof window === 'undefined') return null;
  const w = window as BootWindow;
  const payload = w.__NAUTILUS_BOOT__ ?? null;
  if (payload) {
    try {
      delete w.__NAUTILUS_BOOT__;
    } catch {
      w.__NAUTILUS_BOOT__ = undefined;
    }
  }
  return payload;
}

export const initialBoot: ColdBootPayload | null = consumeBoot();

let visualMarked = false;
export function markVisualReady(stage: 'home-visual-ready' | 'app-visual-ready'): void {
  if (visualMarked || typeof window === 'undefined') return;
  visualMarked = true;
  const notify = () => {
    try {
      (window as BootWindow).NautilusStartup?.mark(stage);
    } catch {
      /* optional native startup bridge */
    }
  };
  const schedule = () => {
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => notify());
    } else {
      notify();
    }
  };
  if (stage === 'home-visual-ready' && typeof document !== 'undefined' && document.fonts?.ready) {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      schedule();
    };
    const timer = window.setTimeout(finish, 150);
    void document.fonts.ready.then(() => {
      window.clearTimeout(timer);
      finish();
    }, finish);
  } else {
    schedule();
  }
}

export function markStartupStage(stage: 'home-data-ready' | 'home-refresh-ready'): void {
  if (typeof window === 'undefined') return;
  try {
    (window as BootWindow).NautilusStartup?.mark(stage);
  } catch {
    /* optional native startup bridge */
  }
}
