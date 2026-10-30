import variant from "@jitl/quickjs-singlefile-browser-release-sync";
import { newQuickJSWASMModuleFromVariant } from "quickjs-emscripten-core";

let modulePromise;

export function getQuickJS() {
  modulePromise ??= newQuickJSWASMModuleFromVariant(variant);
  return modulePromise;
}
