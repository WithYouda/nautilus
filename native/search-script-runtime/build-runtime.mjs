#!/usr/bin/env node
// Rebuilds the offline browser module from exact npm versions in package-lock.
import { build } from "esbuild";
import { createHash } from "node:crypto";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const project = path.dirname(fileURLToPath(import.meta.url));
const repository = path.resolve(project, "../..");
const output = path.resolve(process.argv[2] ?? path.join(repository, "tmp/nautilus-search-runtime"));
await mkdir(output, { recursive: true });
await build({
  absWorkingDir: project,
  entryPoints: ["bundle-entry.js"],
  outfile: path.join(output, "quickjs.js"),
  bundle: true,
  format: "esm",
  platform: "browser",
  target: "es2020",
  minify: true,
  legalComments: "eof",
});
const packages = ["quickjs-emscripten-core", "@jitl/quickjs-singlefile-browser-release-sync"];
const versions = {};
const licenses = [];
for (const name of packages) {
  const directory = path.join(project, "node_modules", name);
  versions[name] = JSON.parse(await readFile(path.join(directory, "package.json"), "utf8")).version;
  licenses.push(`${name}\n${await readFile(path.join(directory, "LICENSE"), "utf8")}`);
}
await writeFile(path.join(output, "LICENSE.txt"), licenses.join("\n\n"));
const files = [];
for (const file of ["quickjs.js", "LICENSE.txt"]) {
  const data = await readFile(path.join(output, file));
  files.push({ file, bytes: data.length, sha256: createHash("sha256").update(data).digest("hex") });
}
const manifest = {
  source: "https://github.com/justjake/quickjs-emscripten",
  versions,
  entry_point: "quickjs.js",
  format: "browser-esm-singlefile-inline-wasm",
  total_bytes: files.reduce((sum, file) => sum + file.bytes, 0),
  files,
};
const encoded = JSON.stringify(manifest, null, 2) + "\n";
await writeFile(path.join(project, "runtime-manifest.json"), encoded);
await writeFile(path.join(output, "runtime-manifest.json"), encoded);
console.log(`Built ${files.length} files (${manifest.total_bytes.toLocaleString()} bytes): ${output}`);
