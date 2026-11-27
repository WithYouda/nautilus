const LIQUID_AUDIO_KEY = 'nautilus.ui.liquidAudio';
const liquidAudioState = { enabled: false, volume: 0.55 };
try {
  const saved = JSON.parse(localStorage.getItem(LIQUID_AUDIO_KEY) || 'null');
  if (saved && typeof saved.enabled === 'boolean') liquidAudioState.enabled = saved.enabled;
  if (saved && typeof saved.volume === 'number')
    liquidAudioState.volume = Math.max(0, Math.min(1, saved.volume));
} catch {}
function persistLiquidAudio() {
  try {
    localStorage.setItem(LIQUID_AUDIO_KEY, JSON.stringify(liquidAudioState));
  } catch {}
}

export function getLiquidAudioPrefs() {
  return { ...liquidAudioState };
}
export function setLiquidAudioPrefs(patch: Partial<typeof liquidAudioState>) {
  if (typeof patch.enabled === 'boolean') liquidAudioState.enabled = patch.enabled;
  if (typeof patch.volume === 'number' && Number.isFinite(patch.volume))
    liquidAudioState.volume = Math.max(0, Math.min(1, patch.volume));
  if (!liquidAudioState.enabled || !liquidAudioState.volume) stopLiquidSound();
  persistLiquidAudio();
}
type Direction = 'to-night' | 'to-day';
type SoundSession = {
  ctx: AudioContext;
  flowGain: GainNode;
  flowSrc: AudioBufferSourceNode;
  master: GainNode;
  onProgress(progress: number, hitBottom: boolean): void;
  finish(): void;
};
let ctx: AudioContext | null = null;
let activeSession: SoundSession | null = null;
let previewTimer = 0;
let endTimer = 0;
function ensureContext() {
  const AC = window.AudioContext;
  if (!AC) return null;
  if (!ctx) ctx = new AC();
  if (ctx.state === 'suspended') ctx.resume().catch(() => {});
  return ctx;
}

function makeNoiseBuffer(audioCtx: AudioContext, sec = 1.6) {
  const len = Math.floor(audioCtx.sampleRate * sec);
  const buf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
  const data = buf.getChannelData(0);
  let b0 = 0,
    b1 = 0,
    b2 = 0;
  for (let i = 0; i < len; i++) {
    const w = Math.random() * 2 - 1;
    b0 = 0.997 * b0 + w * 0.029;
    b1 = 0.985 * b1 + w * 0.032;
    b2 = 0.95 * b2 + w * 0.048;
    data[i] = (b0 + b1 + b2 + w * 0.09) * 0.65;
  }
  return buf;
}

function stopActive(interrupted = true) {
  window.clearInterval(previewTimer);
  window.clearTimeout(endTimer);
  if (!activeSession) return;
  const s = activeSession;
  activeSession = null;
  try {
    const now = s.ctx.currentTime;
    if (s.flowGain) {
      s.flowGain.gain.cancelScheduledValues(now);
      s.flowGain.gain.setTargetAtTime(0.0001, now, interrupted ? 0.03 : 0.08);
    }
    setTimeout(
      () => {
        try {
          s.flowSrc?.stop();
        } catch {}
        try {
          s.master?.disconnect();
        } catch {}
      },
      interrupted ? 90 : 220,
    );
  } catch {}
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopActive(true);
});

function startPour(toNight: boolean, preview = false) {
  stopActive(true);
  if ((!preview && !liquidAudioState.enabled) || liquidAudioState.volume <= 0.001) return null;
  let audioCtx;
  try {
    audioCtx = ensureContext();
  } catch {
    return null;
  }
  if (!audioCtx) return null;

  try {
    const master = audioCtx.createGain();
    master.gain.value = liquidAudioState.volume * 0.36;
    master.connect(audioCtx.destination);
    const now = audioCtx.currentTime;
    const baseFreq = toNight ? 320 : 510; // Day->Night deeper, Night->Day brighter

    // Stage 1: short droplet/pour onset
    const osc = audioCtx.createOscillator();
    const g1 = audioCtx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(baseFreq * 1.15, now);
    osc.frequency.exponentialRampToValueAtTime(baseFreq * 0.62, now + 0.11);
    g1.gain.setValueAtTime(0.0001, now);
    g1.gain.linearRampToValueAtTime(0.45, now + 0.015);
    g1.gain.exponentialRampToValueAtTime(0.0001, now + 0.14);
    osc.connect(g1).connect(master);
    osc.start(now);
    osc.stop(now + 0.15);

    // Continuous low-volume liquid flow bed modulated by real rise progress
    const noiseBuf = makeNoiseBuffer(audioCtx, 2.2);
    const flowSrc = audioCtx.createBufferSource();
    flowSrc.buffer = noiseBuf;
    flowSrc.loop = true;
    const bp = audioCtx.createBiquadFilter();
    bp.type = 'bandpass';
    bp.frequency.setValueAtTime(toNight ? 480 : 760, now);
    bp.Q.value = 1.9;
    const flowGain = audioCtx.createGain();
    flowGain.gain.setValueAtTime(0.0001, now);
    flowGain.gain.linearRampToValueAtTime(0.24, now + 0.14);
    flowSrc.connect(bp).connect(flowGain).connect(master);
    flowSrc.start(now);

    const session = {
      ctx: audioCtx,
      master,
      flowSrc,
      bp,
      flowGain,
      toNight,
      splashed: false,
      finished: false,
      onProgress(p: number, hitBottom: boolean) {
        if (activeSession !== session) return;
        if ((!preview && !liquidAudioState.enabled) || liquidAudioState.volume <= 0.001) {
          stopActive(true);
          return;
        }
        const t = audioCtx.currentTime;
        master.gain.setTargetAtTime(liquidAudioState.volume * 0.36, t, 0.04);
        // Stage 2: Bottom splash burst triggered by real animation progress!
        if (hitBottom && !session.splashed) {
          session.splashed = true;
          [0, 0.032, 0.068].forEach((dt, idx) => {
            const bOsc = audioCtx.createOscillator();
            const bg = audioCtx.createGain();
            const f0 = (toNight ? 280 : 460) * (1 + idx * 0.24);
            bOsc.type = 'sine';
            bOsc.frequency.setValueAtTime(f0, t + dt);
            bOsc.frequency.exponentialRampToValueAtTime(f0 * 1.55, t + dt + 0.065);
            bg.gain.setValueAtTime(0.0001, t + dt);
            bg.gain.linearRampToValueAtTime(0.28 - idx * 0.05, t + dt + 0.012);
            bg.gain.exponentialRampToValueAtTime(0.0001, t + dt + 0.085);
            bOsc.connect(bg).connect(master);
            bOsc.start(t + dt);
            bOsc.stop(t + dt + 0.09);
          });
        }
        // Stage 3: Rising wave pitch gently climbs as liquid fills viewport
        const targetFreq = (toNight ? 420 : 680) + p * (toNight ? 360 : 520);
        bp.frequency.setTargetAtTime(targetFreq, t, 0.06);
        const env = p > 0.85 ? Math.max(0.02, (1 - p) / 0.15) * 0.28 : 0.28;
        flowGain.gain.setTargetAtTime(env, t, 0.05);
      },
      finish() {
        if (activeSession !== session || session.finished) return;
        session.finished = true;
        const t = audioCtx.currentTime;
        // Stage 4: brief gentle settle chime (only on normal completion!)
        const endOsc = audioCtx.createOscillator();
        const eg = audioCtx.createGain();
        const fEnd = toNight ? 392 : 659;
        endOsc.type = 'sine';
        endOsc.frequency.setValueAtTime(fEnd, t);
        endOsc.frequency.exponentialRampToValueAtTime(fEnd * 1.12, t + 0.14);
        eg.gain.setValueAtTime(0.0001, t);
        eg.gain.linearRampToValueAtTime(0.22, t + 0.02);
        eg.gain.exponentialRampToValueAtTime(0.0001, t + 0.19);
        endOsc.connect(eg).connect(master);
        endOsc.start(t);
        endOsc.stop(t + 0.21);
        stopActive(false);
      },
    };
    activeSession = session;
    endTimer = window.setTimeout(() => session.finish(), 1500);
    return session;
  } catch {
    return null;
  }
}

export function playLiquidSound(direction: Direction) {
  return startPour(direction === 'to-night');
}
export function stopLiquidSound() {
  stopActive(true);
}
export function playLiquidTestSound() {
  const session = startPour(document.documentElement.dataset.nautilusTheme !== 'night', true);
  if (!session) return;
  const start = performance.now();
  previewTimer = window.setInterval(() => {
    const progress = Math.min(1, (performance.now() - start) / 770);
    session.onProgress(progress, progress >= 0.25);
    if (progress === 1) session.finish();
  }, 55);
}
