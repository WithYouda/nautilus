import { useEffect, useRef, useState } from 'react';
import { Camera, ImagePlus } from 'lucide-react';
import { decodeProvider, imageProviderCode, type ProviderImport } from './providerTransfer';

export default function ProviderImportPanel({ onRead }: { onRead: (value: ProviderImport) => void }) {
  const [text,setText]=useState(''), [scanning,setScanning]=useState(false), [error,setError]=useState('');
  const video=useRef<HTMLVideoElement>(null), file=useRef<HTMLInputElement>(null);
  const read=useRef(onRead); read.current=onRead;
  const alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{
    if (!scanning) return;
    let closed=false, stream:MediaStream|undefined, timer=0;
    const stop=()=>stream?.getTracks().forEach(track=>track.stop());
    async function scan() {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw Error('当前页面无法使用相机，请从图片导入');
        stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}},audio:false});
        if (closed || !video.current) {stop(); return;}
        video.current.srcObject=stream; await video.current.play();
        const frame=async()=>{
          if (closed || !video.current) return;
          try {
            const result=await imageProviderCode(video.current);
            if (closed) return;
            if (result) {read.current(decodeProvider(result)); return;}
            timer=window.setTimeout(()=>void frame(),200);
          } catch(e) {if(!closed){setError(e instanceof Error?e.message:'扫码失败');setScanning(false);}}
        };
        await frame();
      } catch(e) {if(!closed){setError(e instanceof Error && e.name==='NotAllowedError'?'未获得相机权限':e instanceof Error?e.message:'无法启动相机');setScanning(false);}}
    }
    void scan();return()=>{closed=true;clearTimeout(timer);stop();};
  },[scanning]);
  async function imageFile(f:File) {
    const url=URL.createObjectURL(f);
    try {const img=new Image();img.src=url;await img.decode();const result=await imageProviderCode(img);if(!alive.current)return;if(!result)throw Error('图片中没有可识别的二维码');read.current(decodeProvider(result));}
    catch(e){if(alive.current)setError(e instanceof Error?e.message:'图片读取失败');}
    finally {URL.revokeObjectURL(url);}
  }
  return <div className="provider-transfer">
    <div className="provider-import-actions"><button type="button" onClick={()=>{setError('');setScanning(!scanning);}}><Camera size={19}/>{scanning?'停止扫码':'扫码'}</button>
      <button type="button" onClick={()=>{setError('');setScanning(false);file.current?.click();}}><ImagePlus size={19}/>从图片导入</button></div>
    <input ref={file} type="file" accept="image/*" hidden onChange={e=>{const f=e.target.files?.[0];if(f)void imageFile(f);e.target.value='';}}/>
    {scanning && <video ref={video} muted playsInline aria-label="扫码取景"/>}
    <label className="field">分享码<textarea aria-label="分享码" value={text} onChange={e=>setText(e.target.value)} rows={3} autoComplete="off" spellCheck={false}/></label>
    <button type="button" className="provider-primary" disabled={!text.trim()} onClick={()=>{try{onRead(decodeProvider(text));}catch(e){setError(e instanceof Error?e.message:'读取失败');}}}>读取配置</button>
    {error && <p role="alert" className="form-error">{error}</p>}
  </div>;
}
