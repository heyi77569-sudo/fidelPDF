import { registerHooks } from "node:module";
import { existsSync, statSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { dirname, resolve } from "node:path";

const webSrcRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..", "src");

function resolveCandidate(basePath) {
  for (const cand of [basePath, `${basePath}.ts`, `${basePath}.tsx`, resolve(basePath, "index.ts")]) {
    if (existsSync(cand) && statSync(cand).isFile()) return pathToFileURL(cand).href;
  }
  return null;
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.startsWith("@/")) {
      const hit = resolveCandidate(resolve(webSrcRoot, specifier.slice(2)));
      if (hit) return { url: hit, shortCircuit: true };
    }
    if ((specifier.startsWith("./") || specifier.startsWith("../")) && context.parentURL?.startsWith("file:")) {
      const hit = resolveCandidate(resolve(dirname(fileURLToPath(context.parentURL)), specifier));
      if (hit) return { url: hit, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});
