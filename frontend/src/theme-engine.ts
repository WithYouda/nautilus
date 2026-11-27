import { flushSync } from 'react-dom';
import { playLiquidSound, stopLiquidSound } from './liquid-audio';

export type Theme = 'day' | 'night';
export type TransitionMode = 't1' | 't2' | 't4' | 't5';
type Cutout = { present: boolean; cx: number; top: number; bottom: number; radius: number };
type ThemeWindow = Window & {
  NautilusTheme?: { setTheme?(theme: Theme): void };
  __NAUTILUS_DISPLAY_CUTOUT__?: Cutout;
};
const native = window as ThemeWindow;
const root = document.documentElement;
const listeners = new Set<(theme: Theme) => void>();
let sequence = 0;
let activeTarget: Theme | null = null;
let pendingTheme: Theme | null = null;
export function getTheme(): Theme {
  return root.dataset.nautilusTheme === 'night' ? 'night' : 'day';
}
export function subscribeTheme(cb: (theme: Theme) => void) {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}
function readMode(): TransitionMode {
  try {
    const value = localStorage.getItem('nautilus.ui.transition');
    if (value === 't1' || value === 't2' || value === 't4') return value;
  } catch {
    /* Storage can be unavailable in an embedded browser. */
  }
  return 't5';
}
let modePreference = readMode();
export function getTransitionMode() {
  return modePreference;
}
export function setTransitionMode(mode: TransitionMode) {
  modePreference = mode;
  try {
    localStorage.setItem('nautilus.ui.transition', mode);
  } catch {
    /* session only */
  }
}
function syncNativeTheme(theme: Theme) {
  try {
    native.NautilusTheme?.setTheme?.(theme);
  } catch {
    /* bridge is optional */
  }
}
function applyTheme(theme: Theme, syncNative = true) {
  root.dataset.nautilusTheme = theme;
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute('content', theme === 'night' ? '#0f1722' : '#ffffff');
  try {
    localStorage.setItem('nautilus.ui.theme', theme);
  } catch {
    /* session only */
  }
  if (syncNative) syncNativeTheme(theme);
  flushSync(() => {
    for (const cb of listeners) cb(theme);
  });
}

let freezeSheet: CSSStyleSheet | null = null;
function getFreezeSheet() {
  if (!freezeSheet) {
    freezeSheet = new CSSStyleSheet();
    freezeSheet.replaceSync(
      '*,*::before,*::after{animation:none!important;transition:none!important;will-change:auto!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;}' +
        '.settings-directory,.settings-detail,.home-body,.composer-drawer{overflow:hidden!important;}' +
        '.composer-drawer-layer{position:absolute!important;inset:0!important;background:transparent!important;}',
    );
  }
  return freezeSheet;
}

// Keep the old theme's tokens, SVG IDs, portals and scroll positions isolated from the live document.
function snapshot(theme: Theme, sheets: CSSStyleSheet[]) {
  const host = document.createElement('div');
  host.className = 'theme-snap-clone';
  host.style.background = theme === 'night' ? '#0f1722' : '#ffffff';
  host.inert = true;
  host.setAttribute('aria-hidden', 'true');
  const shadow = host.attachShadow({ mode: 'open' });
  shadow.adoptedStyleSheets = [...sheets, getFreezeSheet()];
  const html = root.cloneNode(false) as HTMLElement;
  html.dataset.nautilusTheme = theme;
  const inherited = getComputedStyle(root);
  for (const property of inherited)
    if (property.startsWith('--')) html.style.setProperty(property, inherited.getPropertyValue(property));
  html.style.cssText += `;height:100%;overflow:clip;position:relative;background:${theme === 'night' ? '#0f1722' : '#ffffff'}`;
  const body = document.body.cloneNode(false) as HTMLElement;
  body.style.background = 'transparent';
  html.append(body);
  shadow.append(html);
  const scrollers: [Element, number, number][] = [];
  const children = Array.from(document.body.children).filter(
    (node): node is HTMLElement =>
      node instanceof HTMLElement && !node.matches('script,style,link,.theme-trans-layer'),
  );
  // Skip cloning hidden layers underneath an opaque full-screen overlay (e.g. mobile Settings).
  const vw = root.clientWidth;
  const vh = window.innerHeight;
  let startIndex = 0;
  for (let i = children.length - 1; i >= 0; i--) {
    const child = children[i];
    if (child.classList.contains('is-closing')) continue;
    if (child.matches('.app-settings-layer,.provider-page-layer,.search-management-layer')) {
      const panel = child.querySelector<HTMLElement>('.composer-drawer');
      const rect = panel?.getBoundingClientRect();
      if (rect && rect.width >= vw - 2 && rect.height >= vh - 2) {
        startIndex = i;
        break;
      }
    }
  }
  for (let idx = startIndex; idx < children.length; idx++) {
    const source = children[idx];
    const copy = source.cloneNode(true) as HTMLElement;
    const originals = [source, ...source.querySelectorAll('*')];
    const copies = [copy, ...copy.querySelectorAll('*')];
    originals.forEach((node, i) => {
      if (node.scrollTop || node.scrollLeft) scrollers.push([copies[i], node.scrollLeft, node.scrollTop]);
      if (node instanceof HTMLSelectElement)
        (copies[i] as HTMLSelectElement).selectedIndex = node.selectedIndex;
    });
    copy.querySelectorAll('iframe,script,video,audio').forEach((node) => node.remove());
    body.append(copy);
  }
  const syncScroll = () => {
    html.scrollTop = window.scrollY;
    for (const [el, x, y] of scrollers) el.scrollTo(x, y);
  };
  return { host, syncScroll };
}
// Production CSS is immutable. Reuse parsed sheets on subsequent toggles.
const sheetCache = new WeakMap<CSSStyleSheet, CSSStyleSheet>();
function snapshotSheets() {
  return Array.from(document.styleSheets, (sheet) => {
    const cached = sheetCache.get(sheet);
    if (cached) return cached;
    const copy = new CSSStyleSheet();
    copy.replaceSync(
      Array.from(sheet.cssRules, (rule) => rule.cssText)
        .join('\n')
        .replace(/:root\b/g, 'html'),
    );
    sheetCache.set(sheet, copy);
    return copy;
  });
}
export function toggleThemeWithTransition(opts: { originEl?: HTMLElement | null; nextTheme?: Theme } = {}) {
  const previous = getTheme();
  const intended = pendingTheme ?? activeTarget ?? previous;
  const targetTheme = opts.nextTheme ?? (intended === 'day' ? 'night' : 'day');
  if (activeTarget) {
    pendingTheme = targetTheme;
    return;
  }
  if (previous === targetTheme) return;
  if (document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    applyTheme(targetTheme);
    return;
  }
  let sheets: CSSStyleSheet[];
  try {
    sheets = snapshotSheets();
  } catch {
    applyTheme(targetTheme);
    return;
  }
  const mode = getTransitionMode();
  const trigger = opts.originEl ?? document.querySelector('.ak-blade-theme');
  const rect = trigger?.getBoundingClientRect();
  const W = root.clientWidth,
    H = window.innerHeight;
  const origin = rect?.width
    ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, bottom: rect.bottom }
    : { x: W - 64, y: 58, bottom: 70 };
  const revealRadius = Math.hypot(W, H);
  const dirCls = targetTheme === 'night' ? 'to-night' : 'to-day';
  const snapshots: ReturnType<typeof snapshot>[] = [];
  const clone = (theme: Theme) => {
    const result = snapshot(theme, sheets);
    snapshots.push(result);
    return result.host;
  };
  // Single-clone architecture: snapshot ONLY the old theme and reveal the live new-theme DOM underneath.
  const oldClone = clone(previous);
  const secondPlate = mode === 't4' ? clone(previous) : null;
  const layer = document.createElement('div');
  layer.className = `theme-trans-layer trans-${mode}`;
  layer.setAttribute('aria-hidden', 'true');
  layer.inert = true;
  layer.style.setProperty('--ox', origin.x + 'px');
  layer.style.setProperty('--oy', origin.y + 'px');
  layer.style.setProperty('--reveal-radius', revealRadius + 'px');
  let raf = 0,
    timer = 0,
    cancelled = false,
    themeApplied = false;
  activeTarget = targetTheme;
  const onVisibilityChange = () => {
    if (document.hidden) {
      if (mode === 't5') stopLiquidSound();
      finish();
    }
  };
  const finish = () => {
    if (cancelled) return;
    cancelled = true;
    document.removeEventListener('visibilitychange', onVisibilityChange);
    cancelAnimationFrame(raf);
    clearTimeout(timer);
    layer.remove();
    document.getElementById('root')?.classList.remove('t4-under-settle');
    if (themeApplied) syncNativeTheme(targetTheme);
    else applyTheme(targetTheme);
    activeTarget = null;
    const next = pendingTheme;
    pendingTheme = null;
    if (next && next !== getTheme()) {
      toggleThemeWithTransition({ originEl: opts.originEl, nextTheme: next });
    }
  };
  const attach = () => {
    document.body.append(layer);
    snapshots.forEach((item) => item.syncScroll());
  };
  const applyMask = (el: HTMLElement, uid: string) => {
    const ref = `url(#${uid})`;
    el.style.maskImage = ref;
    (el.style as CSSStyleDeclaration & { webkitMaskImage?: string }).webkitMaskImage = ref;
  };

  let startReveal: () => void = () => {};

  if (mode === 't1') {
    // T1: Single-clone Origin-Locked Prism Ripple (expanding SVG mask hole + vermilion/cyan wavefront)
    const maskUid = `t1-mask-${++sequence}`;
    oldClone.classList.add('t1-old-mask');
    const prismSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    prismSvg.setAttribute('class', 't1-prism-svg');
    prismSvg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    prismSvg.setAttribute('preserveAspectRatio', 'none');
    const cyanStroke = targetTheme === 'night' ? '#66d6ff' : '#d6f4ff';
    prismSvg.innerHTML = `<defs><mask id="${maskUid}" maskUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}"><rect x="0" y="0" width="${W}" height="${H}" fill="white"/><circle data-t1-hole cx="${origin.x.toFixed(1)}" cy="${origin.y.toFixed(1)}" r="0" fill="black"/></mask></defs><circle data-t1-red cx="${origin.x.toFixed(1)}" cy="${origin.y.toFixed(1)}" r="0" fill="none" stroke="#ef442d" stroke-width="5" opacity="0"/><circle data-t1-cyan cx="${origin.x.toFixed(1)}" cy="${origin.y.toFixed(1)}" r="0" fill="none" stroke="${cyanStroke}" stroke-width="3.5" opacity="0"/>`;
    const holeEl = prismSvg.querySelector('[data-t1-hole]')!;
    const redEl = prismSvg.querySelector('[data-t1-red]')!;
    const cyanEl = prismSvg.querySelector('[data-t1-cyan]')!;
    const flash = document.createElement('div');
    flash.className = `t1-origin-flash ${dirCls}`;
    applyMask(oldClone, maskUid);
    layer.append(oldClone, prismSvg, flash);
    startReveal = () => {
      layer.classList.add('is-playing');
      const durMs = 560;
      const t0 = performance.now();
      const step = (now: number) => {
        if (cancelled) return;
        const p = Math.min(1, (now - t0) / durMs);
        const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2.2) / 2;
        const r = ease * revealRadius;
        const fade = p > 0.8 ? Math.max(0, 1 - (p - 0.8) / 0.2) : 1;
        holeEl.setAttribute('r', r.toFixed(1));
        redEl.setAttribute('r', (r + 5).toFixed(1));
        cyanEl.setAttribute('r', (r + 2).toFixed(1));
        redEl.setAttribute('opacity', fade.toFixed(2));
        cyanEl.setAttribute('opacity', fade.toFixed(2));
        if (p < 1) raf = requestAnimationFrame(step);
        else finish();
      };
      raf = requestAnimationFrame(step);
    };
  } else if (mode === 't2') {
    oldClone.style.clipPath = 'polygon(0px 0px, 100% 0px, 100% 100%, 0px 100%)';
    const ns = 'http://www.w3.org/2000/svg';
    const blades = document.createElementNS(ns, 'svg');
    blades.setAttribute('class', `t2-blades ${dirCls}`);
    blades.setAttribute('viewBox', `0 0 ${W} ${H}`);
    blades.setAttribute('preserveAspectRatio', 'none');
    const band = document.createElementNS(ns, 'g');
    const pitch = Math.min(80, W * 0.16) / 16;
    for (let i = 0; i < 16; i++) {
      const blade = document.createElementNS(ns, 'polygon');
      // Leave half a stroke inside the revealed side, even at the tip.
      const x = i * pitch + 0.5;
      const width = pitch * 0.75;
      blade.setAttribute('points', `${x},0 ${x + width},${H * 0.09} ${x + width * 0.72},${H * 0.91} ${x},${H}`);
      band.append(blade);
    }
    band.setAttribute('visibility', 'hidden');
    blades.append(band);
    layer.append(oldClone, blades);
    startReveal = () => {
      const durMs = 580;
      const slant = W * 0.28;
      const t0 = performance.now();
      const tickCut = (now: number) => {
        if (cancelled) return;
        const p = Math.min(1, Math.max(0, (now - t0) / durMs));
        if (p >= 1) {
          oldClone.style.clipPath = 'polygon(0px 0px, 0px 0px, 0px 0px, 0px 0px)';
          band.setAttribute('visibility', 'hidden');
          raf = requestAnimationFrame(finish);
          return;
        }
        const ease = p < 0.5 ? 2 * p * p : 1 - 2 * (1 - p) * (1 - p);
        const top = Math.max(0, W + slant - ease * (W + slant)).toFixed(1);
        const bottom = Math.max(0, W - ease * (W + slant)).toFixed(1);
        oldClone.style.clipPath = `polygon(0px 0px, ${top}px 0px, ${bottom}px ${H}px, 0px ${H}px)`;
        // Shear a single painted band along exactly the same rounded cut endpoints.
        band.setAttribute('transform', `matrix(1 0 ${(Number(bottom) - Number(top)) / H} 1 ${top} 0)`);
        const strength = Math.min(1, ease * 16, (1 - ease) * 12);
        band.setAttribute('fill-opacity', String(0.32 * strength));
        band.setAttribute('stroke-opacity', String(0.24 * strength));
        band.setAttribute('visibility', 'visible');
        raf = requestAnimationFrame(tickCut);
      };
      raf = requestAnimationFrame(tickCut);
    };
  } else if (mode === 't4') {
    // T4: Diagonal Split-Aperture Shear (-18deg crease slash + dual old plates shearing apart)
    const plateA = oldClone;
    const plateB = secondPlate!;
    plateA.classList.add('t4-plate-a');
    plateB.classList.add('t4-plate-b');
    const seamStroke = targetTheme === 'night' ? '#62daff' : '#ef442d';
    const seamGlow = targetTheme === 'night' ? 'rgba(98,218,255,0.85)' : 'rgba(239,68,45,0.85)';
    const seamSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    seamSvg.setAttribute('class', 't4-seam-svg');
    seamSvg.setAttribute('viewBox', '0 0 412 915');
    seamSvg.setAttribute('preserveAspectRatio', 'none');
    seamSvg.innerHTML = `
      <line class="t4-seam-glow" x1="355" y1="0" x2="57" y2="915" stroke="${seamGlow}" stroke-width="7"/>
      <line class="t4-seam-line" x1="355" y1="0" x2="57" y2="915" stroke="${seamStroke}" stroke-width="2.4"/>
      <line class="t4-seam-line" x1="355" y1="0" x2="57" y2="915" stroke="#ffffff" stroke-width="1"/>
    `;
    layer.append(plateA, plateB, seamSvg);
    startReveal = () => {
      document.getElementById('root')?.classList.add('t4-under-settle');
      layer.classList.add('is-playing');
      timer = window.setTimeout(finish, 640);
    };
  } else {
    // T5: Single-clone Liquid Theme Reveal — SVG <mask> punches a clean boolean-union liquid hole in oldClone!
    oldClone.classList.add('t5-old-mask');
    const maskUid = `liq-mask-${++sequence}`;
    const specSvg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    specSvg.setAttribute('class', 't5-specular-svg');
    specSvg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    specSvg.setAttribute('preserveAspectRatio', 'none');
    const meniscusStroke =
      targetTheme === 'night' ? 'rgba(116, 206, 255, 0.58)' : 'rgba(255, 255, 255, 0.85)';
    specSvg.innerHTML = `<defs><mask id="${maskUid}" maskUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}"><rect x="0" y="0" width="${W}" height="${H}" fill="white"/><path data-liq-stream fill="black" d=""/><path data-liq-drops fill="black" d=""/><path data-liq-pool fill="black" d=""/></mask></defs><path data-liq-meniscus fill="none" stroke="${meniscusStroke}" stroke-width="2" stroke-linecap="round" d=""/>`;
    const maskStreamEl = specSvg.querySelector('[data-liq-stream]')!;
    const maskDropsEl = specSvg.querySelector('[data-liq-drops]')!;
    const maskPoolEl = specSvg.querySelector('[data-liq-pool]')!;
    const meniscusEl = specSvg.querySelector('[data-liq-meniscus]')!;

    applyMask(oldClone, maskUid);
    layer.append(oldClone, specSvg);

    const cutout = native.__NAUTILUS_DISPLAY_CUTOUT__;
    const spout =
      cutout?.present && Number.isFinite(cutout.cx) && Number.isFinite(cutout.bottom)
        ? {
            x: cutout.cx,
            y: Number.isFinite(cutout.top)
              ? cutout.top + (cutout.bottom - cutout.top) * 0.52
              : Math.max(0, cutout.bottom - (cutout.radius || 9)),
            r: Math.max(6.5, Math.min(11, cutout.radius || 8.5)),
            fromCutout: true,
          }
        : { x: origin.x, y: origin.bottom, r: 7.2, fromCutout: false };
    const ox = spout.x,
      oy = spout.y,
      durMs = 1120;
    const droplets = [
      { off: -5, lag: 0.03, r: 4.2 },
      { off: 4, lag: 0.08, r: 3.3 },
      { off: -2, lag: 0.14, r: 2.8 },
    ];
    const splashes = [
      { vx: -92, vy: -145, r: 4.5, d: 0.0 },
      { vx: -52, vy: -180, r: 3.6, d: 0.02 },
      { vx: -18, vy: -130, r: 2.8, d: 0.04 },
      { vx: 26, vy: -150, r: 3.2, d: 0.01 },
      { vx: 68, vy: -175, r: 4.2, d: 0.03 },
      { vx: 108, vy: -125, r: 3.0, d: 0.05 },
    ];

    const circlePath = (cx: number, cy: number, r: number) => {
      if (r <= 0.4) return '';
      return `M ${(cx - r).toFixed(1)} ${cy.toFixed(1)} a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(2 * r).toFixed(1)} 0 a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(-2 * r).toFixed(1)} 0 `;
    };

    function buildLiquidFrame(p: number) {
      let streamD = '';
      const dropParts: string[] = [];
      let poolD = '';
      let meniscusD = '';

      const hitP = 0.25;
      const hitBottom = p >= hitP;
      const fillT = Math.max(0, Math.min(1, (p - hitP) / (1 - hitP)));
      const fillEase = fillT < 0.5 ? 2 * fillT * fillT : 1 - Math.pow(-2 * fillT + 2, 2.15) / 2;
      const baseY = hitBottom ? H + 14 - fillEase * (H + 56) : H + 20;

      const streamDropT = Math.min(1, p / hitP);
      const streamDropEase = streamDropT * streamDropT;
      const tipY = oy + streamDropEase * (H - oy + 8);
      const streamFade = p < 0.72 ? 1 : Math.max(0, 1 - (p - 0.72) / 0.14);
      const streamEndY = hitBottom ? Math.max(oy + 4, baseY + 14) : tipY;

      if (streamFade > 0.03 && streamEndY > oy + 3) {
        const segs = 14;
        const leftPts = [],
          rightPts = [];
        for (let i = 0; i <= segs; i++) {
          const u = i / segs;
          const y = oy + u * (streamEndY - oy);
          const sway = Math.sin(u * 6.5 - p * 16.0) * u * (3.2 + u * 5.0) * streamFade;
          const topHalfW = spout.fromCutout ? spout.r * 0.94 : 7.2;
          const baseHalfW = (topHalfW * (1 - u * 0.54) + Math.sin(u * 10 - p * 22) * 1.35) * streamFade;
          const tipTaper = !hitBottom && u > 0.82 ? (1 - (u - 0.82) / 0.18) * 0.65 + 0.35 : 1;
          const hw = Math.max(1.8, baseHalfW * tipTaper);
          const cx = ox + sway;
          leftPts.push([cx - hw, y]);
          rightPts.push([cx + hw, y]);
        }
        let d = `M ${leftPts[0][0].toFixed(1)} ${leftPts[0][1].toFixed(1)} `;
        for (let i = 1; i < leftPts.length; i++)
          d += `L ${leftPts[i][0].toFixed(1)} ${leftPts[i][1].toFixed(1)} `;
        for (let i = rightPts.length - 1; i >= 0; i--)
          d += `L ${rightPts[i][0].toFixed(1)} ${rightPts[i][1].toFixed(1)} `;
        d += 'Z ';
        streamD = d;
        dropParts.push(circlePath(ox, oy, (spout.fromCutout ? spout.r * 1.04 : 7.5) * streamFade));

        if (!hitBottom || p < 0.42) {
          droplets.forEach((dr) => {
            const dp = Math.max(0, p - dr.lag);
            const dy = oy + Math.pow(Math.min(1.1, dp / hitP), 1.85) * (H - oy + 12);
            if (dy > oy + 20 && dy < baseY - 6) {
              const dx = ox + dr.off + Math.sin(dp * 28 + dr.off) * 4;
              dropParts.push(circlePath(dx, dy, dr.r * streamFade));
            }
          });
        }
      }

      if (hitBottom && p < 0.6) {
        const st = (p - hitP) / 0.34;
        splashes.forEach((sp) => {
          const tLoc = st - sp.d;
          if (tLoc > 0 && tLoc < 0.82) {
            const sx = ox + sp.vx * tLoc;
            const sy = Math.min(H - 2, baseY + sp.vy * tLoc + 320 * tLoc * tLoc);
            const sr = sp.r * (1 - tLoc * 0.85);
            if (sy < baseY + 6) dropParts.push(circlePath(sx, sy, sr));
          }
        });
      }

      if (hitBottom) {
        const waveAmp =
          (1 - Math.pow(Math.max(0, (fillT - 0.78) / 0.22), 1.6)) * (13 + Math.sin(p * 12) * 3.5);
        const rippleAmp = p < 0.62 ? (1 - (p - hitP) / 0.38) * 14 : 0;
        const steps = 28;
        let pd = `M -8 ${(H + 24).toFixed(1)} L -8 `;
        const mPts = [];
        for (let i = 0; i <= steps; i++) {
          const x = -8 + (i / steps) * (W + 16);
          const nx = x / W;
          const w1 = Math.sin(nx * Math.PI * 2.4 - p * 15.0) * waveAmp;
          const w2 = Math.sin(nx * Math.PI * 5.2 + p * 19.5) * (waveAmp * 0.42);
          const dist = Math.abs(x - ox);
          const impactWave =
            rippleAmp > 0.2
              ? Math.cos(dist * 0.085 - (p - hitP) * 34) * Math.exp(-dist * 0.011) * rippleAmp
              : 0;
          const y = baseY + w1 + w2 + impactWave;
          if (i === 0) pd += `${y.toFixed(1)} `;
          else pd += `L ${x.toFixed(1)} ${y.toFixed(1)} `;
          mPts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
        }
        pd += `L ${(W + 8).toFixed(1)} ${(H + 24).toFixed(1)} Z `;
        poolD = pd;
        if (baseY > -6 && baseY < H + 6) meniscusD = 'M ' + mPts.join(' L ');
      }

      maskStreamEl.setAttribute('d', streamD);
      maskDropsEl.setAttribute('d', dropParts.join(''));
      maskPoolEl.setAttribute('d', poolD);
      meniscusEl.setAttribute('d', meniscusD);
      return hitBottom;
    }

    startReveal = () => {
      layer.classList.add('is-playing');
      const startTime = performance.now();
      const soundSess = playLiquidSound(dirCls);
      const tick = (now: number) => {
        if (cancelled) return;
        const p = Math.min(1, (now - startTime) / durMs);
        const hitBottom = buildLiquidFrame(p);
        soundSess?.onProgress(p, hitBottom);
        if (p < 1) {
          raf = requestAnimationFrame(tick);
        } else {
          soundSess?.finish();
          finish();
        }
      };
      buildLiquidFrame(0);
      raf = requestAnimationFrame(tick);
    };
  }

  // Allow a paint between mounting the opaque snapshot and updating the page,
  // and another while the new theme is still completely covered.
  const afterTwoFrames = (action: () => void) => {
    raf = requestAnimationFrame(() => {
      raf = requestAnimationFrame(action);
    });
  };
  document.addEventListener('visibilitychange', onVisibilityChange);
  attach();
  afterTwoFrames(() => {
    applyTheme(targetTheme, false);
    themeApplied = true;
    afterTwoFrames(startReveal);
  });
}
