import { type AiApiProtocol, type ProviderConnection, type shareProvider } from './api';

export type ProviderImport = {
  name: string; url: string; protocol: AiApiProtocol; key: string; model: string; models: string[]; timeout: number; connection: ProviderConnection;
};
const prefix = 'ai-provider:v1:';
const wireType = {openai_compatible:'openai', openai_responses:'openai', google:'google', anthropic:'claude'};
const emptyConnection = (): ProviderConnection => ({headers:{}, model_urls:{}});

export function encodeProvider({ provider, api_key, connection }: Awaited<ReturnType<typeof shareProvider>>) {
  const protocol = provider.api_protocol ?? 'openai_compatible';
  const data = {type:wireType[protocol], id:provider.id, name:provider.display_name, baseUrl:provider.base_url,
    apiKey:api_key, useResponseApi:protocol === 'openai_responses', models:[], enabled:provider.enabled,
    customHeaders:Object.entries(connection.headers).map(([name,value])=>({name,value})),
    nautilus:{model:provider.model, models:provider.models?.filter(m=>m.enabled).map(m=>m.model_id) ?? [provider.model], timeout:provider.request_timeout_seconds, modelUrls:connection.model_urls}};
  const bytes = new TextEncoder().encode(JSON.stringify(data));
  return prefix + btoa(Array.from(bytes, n => String.fromCharCode(n)).join(''));
}

export function decodeProvider(raw: string): ProviderImport {
  const text = raw.trim();
  if (!text.startsWith(prefix) || text.length > 250000) throw Error('无法识别提供方分享码');
  let data;
  try { data = JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(Uint8Array.from(atob(text.slice(prefix.length)), c=>c.charCodeAt(0)))); }
  catch { throw Error('分享码内容不完整'); }
  if (!data || !['openai','claude','google'].includes(data.type)) throw Error('此提供方协议暂不支持');
  const protocol: AiApiProtocol = data.type === 'claude' ? 'anthropic' : data.type === 'google' ? 'google' : data.useResponseApi ? 'openai_responses' : 'openai_compatible';
  const defaults = {anthropic:'https://api.anthropic.com/v1',google:'https://generativelanguage.googleapis.com/v1beta',openai_compatible:'https://api.openai.com/v1',openai_responses:'https://api.openai.com/v1'};
  const url = data.baseUrl ?? defaults[protocol];
  if (typeof url !== 'string' || !/^https?:\/\//i.test(url) || typeof (data.apiKey ?? '') !== 'string') throw Error('提供方连接配置无效');
  const connection = emptyConnection();
  if (data.customHeaders !== undefined && !Array.isArray(data.customHeaders)) throw Error('请求头格式不正确');
  for (const h of data.customHeaders ?? []) {
    if (!h || typeof h.name !== 'string' || typeof h.value !== 'string') throw Error('请求头格式不正确');
    Object.defineProperty(connection.headers,h.name,{value:h.value,enumerable:true,configurable:true});
  }
  const urls=data.nautilus?.modelUrls ?? {};
  if (typeof urls !== 'object' || !urls || Array.isArray(urls) || Object.values(urls).some(v=>typeof v!=='string')) throw Error('模型地址格式不正确');
  connection.model_urls=urls;
  const models=data.nautilus?.models ?? [];
  const timeout=data.nautilus?.timeout ?? 600;
  if (!Array.isArray(models) || models.length>512 || models.some(v=>typeof v!=='string'||!v.trim()||v.length>120) ||
      !Number.isInteger(timeout) || timeout<5 || timeout>600) throw Error('模型清单或超时设置无效');
  return {name:typeof data.name==='string'?data.name:data.type,url,protocol,key:data.apiKey ?? '',
    model:typeof data.nautilus?.model==='string'?data.nautilus.model:'',models,timeout,connection};
}

export async function imageProviderCode(image: HTMLImageElement | HTMLVideoElement) {
  const width = image instanceof HTMLVideoElement ? image.videoWidth : image.naturalWidth;
  const height = image instanceof HTMLVideoElement ? image.videoHeight : image.naturalHeight;
  if (!width || !height) return null;
  const scale = Math.min(1, 1800 / Math.max(width,height));
  const canvas = document.createElement('canvas');
  canvas.width=Math.round(width*scale); canvas.height=Math.round(height*scale);
  const context = canvas.getContext('2d',{willReadFrequently:true});
  if (!context) throw Error('无法读取二维码图像');
  context.drawImage(image,0,0,canvas.width,canvas.height);
  const pixels=context.getImageData(0,0,canvas.width,canvas.height);
  const { default: jsQR } = await import('jsqr');
  return jsQR(pixels.data,pixels.width,pixels.height)?.data ?? null;
}
