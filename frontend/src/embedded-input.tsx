import { createContext, useContext } from 'react';

type EmbeddedInputControl = { focus: (source: string, active: boolean) => void };
export const EmbeddedInputContext = createContext<EmbeddedInputControl>({ focus: () => {} });
export const useEmbeddedInput = () => useContext(EmbeddedInputContext);

export function isTextInput(target: EventTarget | null): target is HTMLElement {
  return target instanceof HTMLElement && (target.matches('textarea,[contenteditable="true"],[contenteditable=""]')
    || target instanceof HTMLInputElement && ['text', 'number', 'search', 'email', 'url', 'tel', 'password'].includes(target.type));
}
