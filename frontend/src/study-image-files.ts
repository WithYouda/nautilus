import { learningRequest, type MaterialKind, type MaterialVersion } from './api';

export type StudyPicture = { src: string; name: string };
export type ImageScope = { kind: MaterialKind; id: string };

const formats: Record<string, string> = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif', 'image/avif': 'avif' };
const sizeLimit = 32 * 1024 * 1024;
export function pictureName(name: string) {
  return name.replace(/[\\/:*?"<>|\p{Cc}]/gu, '_').trim().slice(0, 170) || '图片';
}
export function pngName(name: string, marked: boolean) {
  return pictureName(name).replace(/\.(png|jpe?g|webp|gif|avif|svg|bmp)$/i, '').replace(/（标注）$/, '') + (marked ? '（标注）.png' : '.png');
}

export async function readPicture(picture: StudyPicture, scope: ImageScope | null, signal: AbortSignal): Promise<File> {
  const url = new URL(picture.src, window.location.href);
  if (!['http:', 'https:', 'blob:'].includes(url.protocol)) throw Error('图片地址不可读取。');
  const local = url.origin === location.origin;
  const originalPath = local && /^\/api\/materials\/(?:conversation|discussion)\/[^/]+\/versions\/[^/]+\/preview\/1$/.test(url.pathname)
    ? url.pathname.replace(/\/preview\/1$/, '/original') : null;
  let response: Response;
  try {
    response = await fetch(originalPath || url.href, { signal, credentials: local ? 'same-origin' : 'omit', referrerPolicy: 'no-referrer' });
    if (!response.ok) throw Error('图片读取失败。');
  } catch (reason) {
    if (signal.aborted || local || !scope) throw reason;
    response = await fetch('/api/materials/' + scope.kind + '/' + encodeURIComponent(scope.id) + '/answer-image', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
      body: JSON.stringify({ url: picture.src }), signal,
    });
    if (!response.ok) throw Error('图片可以查看，暂时无法读取可编辑的原件。');
  }
  if (Number(response.headers.get('content-length')) > sizeLimit) throw Error('这张图太大，暂时无法编辑或保存。');
  const blob = await response.blob();
  if (blob.size > sizeLimit) throw Error('这张图太大，暂时无法编辑或保存。');
  const head = new Uint8Array(await blob.slice(0, 16).arrayBuffer());
  const prefix = String.fromCharCode(...head);
  let type = blob.type.split(';')[0].toLowerCase();
  if (prefix.startsWith('\x89PNG\r\n\x1a\n')) type = 'image/png';
  else if (head[0] === 255 && head[1] === 216 && head[2] === 255) type = 'image/jpeg';
  else if (prefix.startsWith('RIFF') && prefix.slice(8, 12) === 'WEBP') type = 'image/webp';
  else if (/^GIF8[79]a/.test(prefix)) type = 'image/gif';
  if (!type.startsWith('image/')) throw Error('图片文件无法读取。');
  const encodedName = response.headers.get('content-disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let name = picture.name;
  if (encodedName) { try { name = decodeURIComponent(encodedName); } catch { /* Use the visible name. */ } }
  name = pictureName(name);
  const extension = formats[type];
  if (extension && !name.toLowerCase().endsWith('.' + extension) && !(extension === 'jpg' && /\.jpeg$/i.test(name))) {
    name = name.replace(/\.(png|jpe?g|webp|gif|avif)$/i, '') + '.' + extension;
  }
  return new File([blob], name, { type });
}

export function pngFrom(canvas: HTMLCanvasElement, name: string): Promise<File> {
  return new Promise((resolve, reject) => canvas.toBlob(blob => {
    if (blob) resolve(new File([blob], name, { type: 'image/png' }));
    else reject(Error('图片导出失败。'));
  }, 'image/png'));
}

export async function savePicture(scope: ImageScope, file: File, destination: 'room' | 'library') {
  return learningRequest<MaterialVersion>('/api/materials/' + scope.kind + '/' + encodeURIComponent(scope.id) + '/save-image?destination=' + destination, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name) }, body: file,
  });
}

export async function downloadPicture(file: File) {
  const native = (window as Window & { NautilusFiles?: { saveImage?: (name: string, mime: string, data: string) => boolean } }).NautilusFiles;
  if (native) {
    if (!native.saveImage) throw Error('当前客户端无法下载图片，请更新后重试。');
    const data = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(',')[1]);
      reader.onerror = () => reject(Error('图片读取失败。'));
      reader.readAsDataURL(file);
    });
    if (!native.saveImage(file.name, file.type, data)) throw Error('未能下载图片，请重试。');
    return;
  }
  const url = URL.createObjectURL(file);
  const link = document.createElement('a');
  link.href = url; link.download = file.name;
  document.body.append(link); link.click(); link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

export function canStorePicture(file: File) { return !!formats[file.type]; }
