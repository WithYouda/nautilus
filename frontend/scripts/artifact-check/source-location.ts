// Only the private verifier labels a disposable copy of the inspected original.
import type { GenerativeSpec } from '../../src/interactive-learning';

const scripts = new Map<string, { field: string; code: string }>();

export function inspectionSpec(spec: GenerativeSpec) {
  scripts.clear();
  const nonce = crypto.getRandomValues(new Uint32Array(4)).join('-');
  function label(field: string, code: string) {
    if (!code || /[#@]\s*source(?:Mapping)?URL\s*=/.test(code)) return code;
    const url = `nautilus-check://original/${nonce}/${field}`;
    scripts.set(url, {field, code});
    return code + '\n//# sourceURL=' + url;
  }
  return {...spec, jsFunctions: label('jsFunctions', spec.jsFunctions),
    jsExpressions: spec.jsExpressions.map((code, i) => label('jsExpressions.' + i, code))};
}

export function sourceLocation(filename: string, line: number, column: number) {
  const script = scripts.get(filename);
  if (!script || !Number.isInteger(line) || !Number.isInteger(column) || line < 1 || column < 1) return null;
  const text = script.code.split(/\r\n|[\r\n\u2028\u2029]/)[line - 1];
  if (!text || column > text.length) return null;
  const start = Math.max(0, column - 101);
  return {field: script.field, line, column, excerpt_column: start + 1, excerpt: text.slice(start, start + 240)};
}
