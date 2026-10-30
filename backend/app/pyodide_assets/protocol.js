// Only these primitive result fields may leave the untrusted execution tree.
(() => {
  'use strict';
  const encoder = new TextEncoder();
  const capacityMessage = '本机当前可用内存不足以完整处理本次运行的输出，请缩小输出范围后重试。原始内容没有截断。';
  const failure = message => ({exit_code: 1, stdout: '', stderr: message, figures: []});

  function validate(value, maximum) {
    if (!Number.isSafeInteger(maximum) || maximum <= 0) throw new Error('invalid capacity');
    if (!value || typeof value !== 'object' || !Number.isSafeInteger(value.exit_code)
        || typeof value.stdout !== 'string' || typeof value.stderr !== 'string'
        || !Array.isArray(value.figures)) throw new Error('invalid result');
    // UTF-8 takes at least one byte per UTF-16 code unit. Check before encoding.
    let lowerBound = value.stdout.length + value.stderr.length;
    if (lowerBound > maximum || value.figures.length > maximum / 44) throw new RangeError('capacity');
    const figures = [];
    for (const encoded of value.figures) {
      if (typeof encoded !== 'string') throw new Error('invalid figure');
      lowerBound += encoded.length;
      if (lowerBound > maximum) throw new RangeError('capacity');
      if (encoded.length < 44 || encoded.length % 4 !== 0
          || !/^[A-Za-z0-9+/]*={0,2}$/.test(encoded)) throw new Error('invalid PNG');
      const header = atob(encoded.slice(0, 44));
      if (!header.startsWith('\x89PNG\r\n\x1a\n') || header.slice(12, 16) !== 'IHDR') throw new Error('invalid PNG');
      const uint32 = offset => (header.charCodeAt(offset) * 16777216
        + header.charCodeAt(offset + 1) * 65536 + header.charCodeAt(offset + 2) * 256
        + header.charCodeAt(offset + 3));
      const width = uint32(16), height = uint32(20);
      if (uint32(8) !== 13 || !width || !height) throw new Error('invalid PNG');
      if (width * height * 4 > maximum) throw new RangeError('capacity');
      figures.push(encoded);
    }
    const result = {exit_code: value.exit_code, stdout: value.stdout, stderr: value.stderr, figures};
    if (encoder.encode(JSON.stringify(result)).byteLength > maximum) throw new RangeError('capacity');
    return result;
  }

  function checked(value, maximum) {
    try { return validate(value, maximum); }
    catch (error) {
      return failure(error instanceof RangeError ? capacityMessage : 'Python 执行器返回了无效结果。');
    }
  }
  Object.defineProperty(globalThis, 'PythonExecutionProtocol', {
    value: Object.freeze({checked, failure}), writable: false, configurable: false,
  });
})();
