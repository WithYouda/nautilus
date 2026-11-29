import { learningRequest } from './api';

const base = '/api/learning/home/conversation-hub';
export type HubSource = 'conversation' | 'discussion';
export type HubKind = 'independent' | 'task' | 'plan' | 'coach' | 'discussion';
export type Collection = 'inbox' | 'archive' | 'trash';
export interface HubConversation {
  id: string;
  source: HubSource;
  title: string;
  kind: HubKind;
  collection: Collection;
  status: 'active' | 'archived';
  created_at: string;
  last_at: string;
  category_id: string | null;
  pinned: boolean;
  rank: number | null;
}
export interface HubFilters {
  categories: string[];
  types: HubKind[];
  days: number;
  sort: 'recent' | 'oldest' | 'newest' | 'first' | 'manual';
}
export type HubCategory = { id: string; name: string };
export type HubData = { items: HubConversation[]; categories: HubCategory[]; filters: HubFilters | null };
const path = (id: string, source: HubSource) => `${base}/${source}/${encodeURIComponent(id)}`;
export const readHub = () => learningRequest<HubData>(base,{ cache:'no-store' });
export const moveHubConversation = (id: string, action: 'archive' | 'unarchive' | 'trash' | 'restore', source: HubSource = 'conversation') =>
  learningRequest<void>(path(id,source)+'/move',{method:'POST',body:JSON.stringify({action})});
export const fileHubConversation = (item: HubConversation, operation:'pin'|'rename'|'category', value:boolean|string|null) =>
  learningRequest<void>(path(item.id,item.source),{method:'PATCH',body:JSON.stringify({operation,value})});
export const purgeHubConversation = (item: HubConversation,digest?:string) =>
  learningRequest<{status:string}>(path(item.id,item.source)+'/purge',{method:'POST',body:JSON.stringify({confirm:true}),headers:digest?{'X-Nautilus-Purge-Scope':digest}:{}});
export const saveCategory = (name:string,id?:string) =>
  learningRequest<{id:string}>(base+'/categories'+(id?'/'+encodeURIComponent(id):''),{method:id?'PATCH':'POST',body:JSON.stringify({name})});
export const deleteCategory = (id:string) =>
  learningRequest<void>(base+'/categories/'+encodeURIComponent(id),{method:'DELETE'});
export const saveFilters = (filters:HubFilters) => learningRequest<void>(base+'/filters',{method:'PUT',body:JSON.stringify(filters)});
export const orderHub = (items:HubConversation[]) =>
  learningRequest<void>(base+'/order',{method:'PUT',body:JSON.stringify({items:items.map(({source,id})=>({source,id}))})});
