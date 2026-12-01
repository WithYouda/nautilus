import { useCallback, useLayoutEffect, useRef, useState } from 'react';

type Phase = 'idle' | 'starting' | 'listening' | 'countdown' | 'error';
type VoiceState = { phase: Phase; remaining: number; level: number; message: string };
type VoiceEvent = {
  type: 'starting' | 'ready' | 'level' | 'partial' | 'final' | 'error' | 'idle';
  text?: string; level?: number; code?: string | number; error?: string; message?: string;
};
interface VoiceBridge {
  available: boolean | (() => boolean);
  start(): void;
  stop(): void;
  cancel(): void;
  openSettings(): void;
}
interface BrowserRecognizer {
  lang: string;
  interimResults: boolean;
  onstart: (() => void) | null;
  onresult: ((event: { results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
declare global {
  interface Window {
    NautilusVoice?: VoiceBridge;
    SpeechRecognition?: new () => BrowserRecognizer;
    webkitSpeechRecognition?: new () => BrowserRecognizer;
  }
}

const idle: VoiceState = { phase: 'idle', level: 0, remaining: 1, message: '' };
const cjk = /[\p{Script=Han}\p{Script=Hangul}\p{Script=Hiragana}\p{Script=Katakana}\u2e80-\u303f\uff00-\uffef]/u;

export function joinVoiceText(draft: string, spoken: string) {
  const base = draft.trimEnd();
  if (!base || !spoken) return base + spoken;
  const space = cjk.test(Array.from(base).at(-1)!) || cjk.test(Array.from(spoken)[0]) ? '' : ' ';
  return base + space + spoken;
}

export function useStudyVoice(options: {
  enabled: boolean; context?: string; reset: number; draft: string;
  onChange: (text: string) => void; onAutoSend?: (text: string) => void;
}) {
  const [state, setState] = useState<VoiceState>(idle);
  const latest = useRef(options);
  latest.current = options;
  const session = useRef<{ dispose(): void; stop(): void; awaitingNativeResult: boolean; settings?: () => void } | null>(null);

  const cancel = useCallback(() => {
    if (!session.current) return;
    const active = session.current;
    session.current = null;
    active.dispose();
    setState(idle);
  }, []);

  useLayoutEffect(() => {
    if (!options.enabled) return;
    // The Android permission prompt and external recognizer temporarily cover the WebView.
    const hide = () => { if (document.hidden && !session.current?.awaitingNativeResult) cancel(); };
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', cancel);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', cancel);
      cancel();
    };
  }, [options.enabled, options.context, options.reset, cancel]);

  function start() {
    if (!latest.current.enabled) return;
    cancel();
    const base = latest.current.draft;
    let partial = '';
    let frame = 0;
    let timeout = 0;
    let stopInput = () => {};
    let releaseInput = () => {};
    const active = {
      awaitingNativeResult: false,
      stop: () => stopInput(),
      settings: undefined as (() => void) | undefined,
      dispose: () => {
        window.clearTimeout(timeout);
        cancelAnimationFrame(frame);
        releaseInput();
      },
    };
    session.current = active;
    setState({ ...idle, phase: 'starting' });

    function fail(message: string) {
      releaseInput();
      setState({ ...idle, phase: 'error', message });
      timeout = window.setTimeout(cancel, 4000);
    }
    function finish(text: string) {
      if (!text) { fail('没有听清，点此重试'); return; }
      releaseInput();
      const composed = joinVoiceText(base, text);
      latest.current.onChange(composed);
      const deadline = performance.now() + 1500;
      const tick = () => {
        if (session.current !== active) return;
        const remaining = Math.max(0, (deadline - performance.now()) / 1500);
        if (remaining > 0) {
          setState({ ...idle, phase: 'countdown', remaining });
          frame = requestAnimationFrame(tick);
        } else {
          cancel();
          if (latest.current.enabled) latest.current.onAutoSend?.(composed);
        }
      };
      tick();
    }
    function receive(event: VoiceEvent) {
      if (session.current !== active || !event) return;
      switch (event.type) {
        case 'starting': break;
        case 'ready': setState({ ...idle, phase: 'listening' }); break;
        case 'level':
          setState({ ...idle, phase: 'listening', level: Math.min(1, Math.max(0, Number(event.level) || 0)) });
          break;
        case 'partial':
          if (event.text?.trim()) {
            partial = event.text.trim();
            latest.current.onChange(joinVoiceText(base, partial));
          }
          break;
        case 'final': finish(event.text?.trim() || partial); break;
        case 'idle': cancel(); break;
        case 'error': {
          const code = String(event.code ?? event.error ?? '').toLowerCase();
          if (['9', 'permission', 'permission_denied', 'permission-denied', 'not-allowed', 'service-not-allowed'].includes(code)) {
            const bridge = window.NautilusVoice;
            if (bridge?.openSettings) active.settings = () => { cancel(); bridge.openSettings(); };
            fail(active.settings ? '请允许麦克风权限，点此打开设置' : '请在浏览器中允许麦克风，点此重试');
          } else if (partial) finish(partial);
          else {
            const reason = event.message || ({
              'no-speech': '没有听清', 'network': '语音服务连接失败', 'audio-capture': '无法使用麦克风',
            } as Record<string, string>)[code] || '语音识别失败';
            fail(reason.includes('重试') ? reason : reason + '，点此重试');
          }
          break;
        }
      }
    }

    try {
      const bridge = window.NautilusVoice;
      if (bridge && (typeof bridge.available === 'function' ? bridge.available() : bridge.available)) {
        active.awaitingNativeResult = true;
        const event = (e: Event) => receive((e as CustomEvent<VoiceEvent>).detail);
        window.addEventListener('nautilus-voice', event);
        stopInput = () => bridge.stop();
        releaseInput = () => {
          active.awaitingNativeResult = false;
          window.removeEventListener('nautilus-voice', event);
          releaseInput = () => {};
          bridge.cancel();
        };
        bridge.start();
        return;
      }
      const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
      if (!Recognition) { fail('此浏览器不支持语音输入'); return; }
      const recognition = new Recognition();
      recognition.lang = navigator.language || 'zh-CN';
      recognition.interimResults = true;
      recognition.onstart = () => receive({ type: 'ready' });
      recognition.onerror = e => receive({ type: 'error', code: e.error });
      recognition.onend = () => finish(partial);
      recognition.onresult = e => {
        const results = Array.from(e.results);
        receive({ type: results.every(r => r.isFinal) ? 'final' : 'partial', text: results.map(r => r[0].transcript).join('') });
      };
      stopInput = () => recognition.stop();
      releaseInput = () => {
        recognition.onstart = recognition.onend = recognition.onerror = recognition.onresult = null;
        releaseInput = () => {};
        recognition.abort();
      };
      recognition.start();
    } catch { fail('无法启动语音输入，点此重试'); }
  }

  return { ...state, start, cancel, stop: () => session.current?.stop(), retry: () => (session.current?.settings ?? start)() };
}
