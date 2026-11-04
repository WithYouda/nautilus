import { isLocalAndroid } from './native-client';

declare global { interface Window { NautilusClock?: { tick: () => void; notifications: () => void } } }
let last = 0;
export function clockTick() {
  const now = performance.now();
  if (now - last < 40) return;
  last = now;
  if (isLocalAndroid && window.NautilusClock) window.NautilusClock.tick();
  else navigator.vibrate?.(8);
}
export function clockNotifications() { if (isLocalAndroid) window.NautilusClock?.notifications(); }
