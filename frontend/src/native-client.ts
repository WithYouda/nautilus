export const isAndroidClient = /NautilusAndroid\/\d+/.test(navigator.userAgent);
export function openServiceConnection() { window.location.assign('nautilus://connection'); }
