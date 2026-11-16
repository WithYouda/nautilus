export default function SearchModeArt({ mode, brand, modelName }: {
  mode: 'off' | 'external' | 'native'; brand: string | null; modelName?: string | null;
}) {
  if (mode === 'native') {
    return brand ? <img className="search-model-brand" src={`/model-icons/${brand}.svg`} alt={modelName || '当前模型'}/>
      : <span className="search-model-monogram" aria-label={modelName || '未选择模型'}>{modelName?.slice(0, 2).toUpperCase() || '–'}</span>;
  }
  return <svg className="search-mode-art" viewBox="0 0 80 72" aria-hidden="true">
    {mode === 'off' ? <><g transform="rotate(-34 41 35)" stroke="#3b526f" strokeLinecap="round" strokeLinejoin="round"><path d="M8 36h12" fill="none" strokeWidth="3"/><path d="M21 26h13v20H21q-5 0-5-6v-8q0-6 5-6Z" fill="#d9e4f2" strokeWidth="2.4"/><path d="M34 30h8m-8 10h8" strokeWidth="3.3"/><path d="M55 24h8q5 0 5 6v12q0 6-5 6h-8Z" fill="#efe2e9" strokeWidth="2.4"/><path d="M68 36h7" strokeWidth="3"/></g><path d="m46 17 1-6m9 11 5-3" fill="none" stroke="#be5368" strokeLinecap="round" strokeWidth="2.6"/></> : <><rect x="12" y="25" width="41" height="30" rx="4" fill="#ccd8ef" stroke="#506a98" strokeWidth="2.3"/><rect x="19" y="17" width="43" height="30" rx="4" fill="#f8faff" stroke="#455e8e" strokeWidth="2.3"/><path d="M20 25h40" stroke="#778cb5" strokeWidth="1.9"/><circle cx="25" cy="21" r="1.3" fill="#a3637e"/><circle cx="30" cy="21" r="1.3" fill="#8999b8"/><path d="M32 38h9" stroke="#8496b7" strokeWidth="2" strokeLinecap="round"/><path d="m48 38 19-19m-13 0h13v13" fill="none" stroke="#f5f7fd" strokeWidth="7.5" strokeLinecap="round" strokeLinejoin="round"/><path d="m48 38 19-19m-13 0h13v13" fill="none" stroke="#b04e6b" strokeWidth="3.3" strokeLinecap="round" strokeLinejoin="round"/></>}
  </svg>;
}
