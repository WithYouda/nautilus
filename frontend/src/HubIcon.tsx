const paths = {
  plus:'M12 5v14M5 12h14', search:'m21 21-4.3-4.3M19 10.8a8.2 8.2 0 1 1-16.4 0 8.2 8.2 0 0 1 16.4 0',
  filter:'M3 7h8m4 0h6M3 17h3m4 0h11 M15.3 7a2.3 2.3 0 1 1-4.6 0 2.3 2.3 0 0 1 4.6 0M10.3 17a2.3 2.3 0 1 1-4.6 0 2.3 2.3 0 0 1 4.6 0',
  add:'M3 6a2 2 0 0 1 2-2h4l2.5 3H19a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 13h6m-3-3v6',
  archive:'M3 4h18v4H3zM5 8v12h14V8m-10 4h6', trash:'M3 6h18M9 6V3h6v3m-10 0 1 14h12l1-14m-9 4v6m4-6v6',
  more:'M6 12a1 1 0 1 1-2 0 1 1 0 0 1 2 0m7 0a1 1 0 1 1-2 0 1 1 0 0 1 2 0m7 0a1 1 0 1 1-2 0 1 1 0 0 1 2 0',
  pin:'m8 3 9 0-2 5 3 4v2H6v-2l4-4zM12 14v7', category:'M3 7.5h7l2-3h4l2 3h3v12H3zM9 13h6',
  reorder:'M8 5v14m-4-4 4 4 4-4M14 6h7m-7 5h5m-5 5h3', grip:'M5 8h14M5 12h14M5 16h14',
  rename:'m4 16 12-12 4 4L8 20l-5 1zM14 6l4 4', restore:'M4 7h9a6 6 0 0 1 0 12M8 3 4 7l4 4',
  back:'m14 5-7 7 7 7', next:'m9 5 7 7-7 7', check:'m4.5 12 5 5 10-11'
};
export type HubIconName = keyof typeof paths;
export default function HubIcon({name,className}:{name:HubIconName;className?:string}) {
  return <svg aria-hidden="true" className={className} width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]}/></svg>;
}
