import { TRIP_ANIMATOR_SCRIPT } from "./trip-animator";
import {
  THEME_CSS,
  SVG_CLASSES_CSS,
  FORM_STYLES_WITH_STAGGER_CSS,
} from "./design-system";

export const RESIZE_MESSAGE_TYPE = "__ogui_resize";

export const PREVIEW_FRAME_CONTENT = "<head></head><body></body>";

const NAUTILUS_THEME = `:root { --color-background-primary:#fff; --color-background-secondary:#f5f6fb;
  --color-background-tertiary:#eff2f7; --color-text-primary:#19191d; --color-text-secondary:#7d7d85;
  --color-text-tertiary:#9297a1; --color-text-info:#397cb7; --color-background-info:#edf3fc;
  --color-text-danger:#b83c2d; --color-background-danger:#fff1ee;
  --color-border-primary:#aebdcd; --color-border-secondary:#ced8e2; --color-border-tertiary:#e0e7eb; }
  body { margin:0; background:var(--color-background-primary); }`;
const DESIGN_SYSTEM_CSS = `${THEME_CSS}\n${SVG_CLASSES_CSS}\n${FORM_STYLES_WITH_STAGGER_CSS}\n${NAUTILUS_THEME}`;
const DESIGN_SYSTEM_STYLE_TAG = `<style>${DESIGN_SYSTEM_CSS}</style>`;
const OVERFLOW_HIDDEN_STYLE_TAG =
  "<style>html, body { overflow: hidden !important; }</style>";

// Nautilus keeps the generated document offline and opaque to its host.
// Websandbox's bootstrap/evaluation runs inside this iframe only; no same-origin.
export const CSP_META_TAG = `<meta http-equiv="Content-Security-Policy" content="
  default-src 'none'; script-src 'unsafe-inline' blob:;
  style-src 'unsafe-inline'; img-src data: blob:; font-src data:;
  connect-src 'none'; frame-src 'none'; worker-src 'none';
  object-src 'none'; base-uri 'none'; form-action 'none';
">`;

export function ensureHead(html: string): string {
  if (/<head[\s>]/i.test(html)) return html;
  return `<head></head>${html}`;
}

/**
 * Final sandbox document: CSP meta first, then importmap (must precede any
 * scripts so module resolution works), then design-system styles, then the
 * generated css, then the generated html. Head content is injected right
 * after the opening <head> tag so it precedes anything the generated document
 * put in its own head.
 */
export function buildFinalFrameContent(html: string, css?: string, hostHead = ""): string {
  const headContent =
    CSP_META_TAG +
    hostHead +
    TRIP_ANIMATOR_SCRIPT +
    DESIGN_SYSTEM_STYLE_TAG +
    (css ? `<style>${css}</style>` : "");
  // Establish policy before any generated markup, including malformed full
  // documents whose body appears before a later head tag.
  return `<!doctype html><html><head>${headContent}</head><body>${html}</body></html>`;
}

/**
 * Preview sandbox head: design-system styles, the generated css param, and any
 * complete <style> tags already extracted from the partial html.
 */
export function buildPreviewHeadContent(
  css?: string,
  previewStyles?: string
): string {
  const parts = [CSP_META_TAG, OVERFLOW_HIDDEN_STYLE_TAG, DESIGN_SYSTEM_STYLE_TAG];
  if (css) parts.push(`<style>${css}</style>`);
  if (previewStyles) parts.push(previewStyles);
  return parts.join("");
}

/**
 * Preview body update: morph via Idiomorph (preserves existing nodes, no
 * flicker), falling back to a plain innerHTML assignment if Idiomorph is
 * unavailable or throws. New element nodes are tagged with morph-enter
 * (legacy bridge parity) so the design system's fadeSlideIn animation plays
 * as streamed content appears. (The #content.initial-render stagger rules in
 * FORM_STYLES_WITH_STAGGER_CSS apply only to documents that wrap content in
 * #content — i.e. the MCP rail — and are inert here.)
 */
export function buildPreviewBodyMorph(body: string): string {
  return `(function() {
  var html = ${JSON.stringify(body)};
  if (typeof Idiomorph !== "undefined" && Idiomorph && Idiomorph.morph) {
    try {
      Idiomorph.morph(document.body, html, {
        morphStyle: 'innerHTML',
        callbacks: {
          beforeNodeAdded: function(node) {
            if (node.nodeType === 1) {
              node.classList.add('morph-enter');
              node.addEventListener('animationend', function() {
                node.classList.remove('morph-enter');
              }, { once: true });
            }
          }
        }
      });
    } catch (err) {
      document.body.innerHTML = html;
    }
  } else {
    document.body.innerHTML = html;
  }
})();`;
}

/**
 * Continuous autosize, forked from the legacy widget renderer bridge: a
 * ResizeObserver on document.body plus a window resize listener report the
 * content height to the parent on every change. Body height is forced to auto
 * so the reading can shrink below the current iframe viewport.
 */
export const MEASUREMENT_JS = `
(function() {
  if (window.__oguiResizeInstalled) return;
  window.__oguiResizeInstalled = true;
  var style = document.createElement('style');
  style.textContent = 'html, body { overflow: hidden !important; height: auto !important; min-height: 0 !important; }';
  document.head.appendChild(style);
  function reportHeight() {
    var h = document.body.scrollHeight;
    var cs = getComputedStyle(document.body);
    h += parseFloat(cs.marginTop) || 0;
    h += parseFloat(cs.marginBottom) || 0;
    parent.postMessage({ type: '${RESIZE_MESSAGE_TYPE}', height: Math.ceil(h) }, '*');
  }
  var ro = new ResizeObserver(reportHeight);
  ro.observe(document.body);
  window.addEventListener('resize', reportHeight);
  window.addEventListener('load', reportHeight);
  var interval = setInterval(reportHeight, 200);
  setTimeout(function() { clearInterval(interval); }, 3000);
  reportHeight();
})();
`;
