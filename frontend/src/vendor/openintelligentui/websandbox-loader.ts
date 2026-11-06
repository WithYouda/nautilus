export interface SandboxInstance {
  iframe: HTMLIFrameElement;
  promise: Promise<unknown>;
  run: (code: string) => Promise<unknown>;
  destroy: () => void;
}

export interface WebsandboxModule {
  create: (
    localApi: Record<string, (args: unknown) => unknown>,
    options: {
      frameContainer: HTMLElement;
      frameContent: string;
      allowAdditionalAttributes: string;
    }
  ) => SandboxInstance;
}

type WebsandboxNamespace = {
  default?: WebsandboxModule & { default?: WebsandboxModule };
};

// websandbox ships a UMD bundle with its own webpack `default` export.
// Consumer bundlers wrap CJS under another `.default`, resulting in
// mod.default.default for the actual Websandbox class.
export async function loadWebsandbox(): Promise<WebsandboxModule> {
  const mod = (await import("@jetbrains/websandbox")) as WebsandboxNamespace;
  const original = (mod.default?.default ?? mod.default) as WebsandboxModule;
  return { create(api, options) {
    const sandbox = original.create(api, options);
    // Websandbox resolves RPC names as object paths. Nautilus exports only flat,
    // explicit capabilities; reject prototype paths and remote interface mutation.
    // Install synchronously, before the iframe's first message can be delivered.
    const connection = (sandbox as SandboxInstance & { connection: {
      onMessageListener: (event: MessageEvent) => void;
      callbacks: Record<string, unknown>; localApi: Record<string, unknown>;
    } }).connection;
    const receive = connection.onMessageListener.bind(connection);
    const methods = new Set(Object.keys(api));
    let initialized = false;
    connection.onMessageListener = event => {
      const message = event.data;
      if (!message || typeof message !== 'object' || Array.isArray(message)) return;
      if (message.type === 'response') {
        if (typeof message.callId !== 'string' || !Object.hasOwn(connection.callbacks, message.callId) || typeof message.success !== 'boolean') return;
      } else if (message.type === 'message') {
        if (!methods.has(message.methodName) || !Object.hasOwn(connection.localApi, message.methodName)
          || !Array.isArray(message.arguments) || message.arguments.length !== 1) return;
      } else if (message.type === 'service-message') {
        if (initialized || message.methodName !== 'iframeInitialized' || !Array.isArray(message.arguments) || message.arguments.length) return;
        initialized = true;
      } else return;
      receive(event);
    };
    return sandbox;
  } };
}
