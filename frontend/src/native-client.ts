export const isAndroidClient = /NautilusAndroid\/\d+/.test(navigator.userAgent);
export function openServiceConnection() { window.location.assign('nautilus://connection'); }

export const isLocalAndroid = /NautilusLocal\/\d+/.test(navigator.userAgent);
