declare global {
  interface Window { NautilusVault?: { choose(requestId: string): boolean } }
}

export function chooseAndroidVault(signal: AbortSignal): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const requestId = crypto.randomUUID();
    function cleanup() {
      window.removeEventListener('nautilus-vault-picked', receive);
      signal.removeEventListener('abort', abort);
    }
    function abort() { cleanup(); reject(new DOMException('Canceled', 'AbortError')); }
    function receive(event: Event) {
      const detail = (event as CustomEvent).detail;
      if (!detail || detail.requestId !== requestId) return;
      cleanup();
      if (typeof detail.error === 'string') reject(new Error(detail.error));
      else resolve(typeof detail.path === 'string' ? detail.path : null);
    }
    if (signal.aborted) { abort(); return; }
    window.addEventListener('nautilus-vault-picked', receive);
    signal.addEventListener('abort', abort, { once: true });
    if (!window.NautilusVault?.choose(requestId)) {
      cleanup(); reject(new Error('android_vault_picker_unavailable'));
    }
  });
}
