export function deviceTimeZone(): string {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  // Some Android WebViews return a numeric zero offset for the device's UTC
  // zone. The API stores IANA names; UTC preserves the exact same dates/times.
  return !zone || zone === '+00:00' || zone === '-00:00' ? 'UTC' : zone;
}
