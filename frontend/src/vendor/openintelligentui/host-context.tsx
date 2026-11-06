// Nautilus adapter for CopilotKit's sandbox-function context.
import { createContext, useContext } from 'react';
import type { SandboxInstance } from './websandbox-loader';

export type SandboxFunction = { name: string; handler: (args: unknown) => unknown };
export type SandboxHost = {
  functions: readonly SandboxFunction[];
  frameHead: string;
  created?: (sandbox: SandboxInstance) => void;
  ready?: (sandbox: SandboxInstance) => Promise<void>;
  error?: () => void;
};
const empty: SandboxHost = { functions: [], frameHead: '' };
export const SandboxHostContext = createContext<SandboxHost>(empty);
export const useSandboxHost = () => useContext(SandboxHostContext);
export const useSandboxFunctions = () => useSandboxHost().functions;
