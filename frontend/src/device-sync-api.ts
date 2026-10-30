import { learningRequest } from './api';
export type SyncPeer = {id:string;name:string;pairing_id:string;local_confirmed?:boolean;connected?:boolean;error?:string|null};
export type DeviceSyncState = {available:boolean;bound?:boolean;running?:boolean;device_name?:string;invitation?:string|null;peers?:SyncPeer[];pending?:SyncPeer[];revocations_pending?:number;error?:string|null};
export type SyncReview = {digest:string;peer_name:string|null;conversations:number;material_versions:number;settings:number};
export const getDeviceSync = () => learningRequest<DeviceSyncState>('/api/sync/devices');
export const deviceSyncCommand = (action:string,values:Record<string,string>={}) => learningRequest<{status:DeviceSyncState;review?:SyncReview}>('/api/sync/devices',{method:'POST',body:JSON.stringify({action,...values})});
