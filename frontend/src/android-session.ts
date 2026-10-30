declare global {
  interface Window { NautilusSession?: { enter(requestId: string): boolean; restartForImport?(token: string): boolean } }
}

/** Ask the trusted native host to set its HttpOnly cookie; no token enters the page. */
export function enterAndroidSession(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const requestId = crypto.randomUUID();
    const failure = () => new Error('本机服务暂时无法授权，请重新打开应用。');
    function cleanup() {
      window.removeEventListener('nautilus-session-ready', receive);
      signal.removeEventListener('abort', abort);
    }
    function abort() { cleanup(); reject(new DOMException('Canceled', 'AbortError')); }
    function receive(event: Event) {
      const detail = (event as CustomEvent).detail;
      if (!detail || detail.requestId !== requestId) return;
      cleanup();
      if (detail.ready === true) resolve(); else reject(failure());
    }
    if (signal.aborted) { abort(); return; }
    window.addEventListener('nautilus-session-ready', receive);
    signal.addEventListener('abort', abort, { once: true });
    if (!window.NautilusSession?.enter(requestId)) { cleanup(); reject(failure()); }
  });
}
