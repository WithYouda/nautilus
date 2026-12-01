import {useState} from 'react';
import {Box, Image, ScanText} from 'lucide-react';
import {getProviderConnection, listAiProviders, type AiProvider, type AiProviderModel, type ModelOptions} from './api';
import {modelBrand} from './modelBrand';
import type {SelectOption} from './SearchSelect';
import './styles/function-models.css';

export function isImageModel(model:AiProviderModel, options?:ModelOptions) {
  return options?.type === 'image' || (options?.outputs ?? model.capabilities.output_modalities)?.includes('image') || /^(gpt-image|dall-e)/i.test(model.model_id);
}

export async function loadFunctionModels() {
  const profiles = await listAiProviders();
  const groups = await Promise.all(profiles.map(async profile => {
    const options = (await getProviderConnection(profile.id)).model_options ?? {};
    return (profile.models ?? []).map(model => {
      const saved = options[model.model_id];
      const protocol = saved?.route?.protocol ?? profile.api_protocol ?? 'openai_compatible';
      return {profile,model,options, image:isImageModel(model,saved),
        chat:(saved?.type ?? (/^(gpt-image|dall-e)/i.test(model.model_id)?'image':/embedding/i.test(model.model_id)?'embedding':'chat')) === 'chat',
        enabled:profile.enabled && profile.has_api_key && model.enabled && model.discovery_status !== 'unavailable',
        imagesApi:protocol === 'openai_compatible' || protocol === 'openai_responses'};
    });
  }));
  return groups.flat();
}
export type FunctionModels = Awaited<ReturnType<typeof loadFunctionModels>>;
type IconKind = 'model' | 'image' | 'ocr';
function Brand({brand,kind}:{brand:string|null;kind:IconKind}) {
  const [failed,setFailed] = useState<string|null>(null);
  const Icon = kind==='image'? Image : kind==='ocr'? ScanText : Box;
  if (!brand || failed === brand) return <span className={'brand-slot is-fallback'+(kind==='image'?' is-img':'')}><Icon aria-hidden="true"/></span>;
  return <span className="brand-slot"><img alt="" src={'/model-icons/'+brand+'.svg'} className={['grok','openai'].includes(brand)?'is-mono':''} onError={()=>setFailed(brand)}/></span>;
}
export function modelOption(value:string,label:string, kind:IconKind, profile?:AiProvider, model?:AiProviderModel):SelectOption {
  const icon = <Brand brand={modelBrand(model?.model_id,profile,profile?.api_protocol)} kind={kind}/>;
  return {value,label,content:<span className="fm-select-val">{icon}<span className="fm-select-text">{profile && profile.display_name+' · '}{label}</span></span>,
    selectedContent:<span className="fm-select-val">{icon}<span className="fm-select-text">{label}{profile && <small>{profile.display_name}</small>}</span></span>};
}
