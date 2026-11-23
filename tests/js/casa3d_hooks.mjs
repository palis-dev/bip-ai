// Resolve os imports 'three' e 'three/addons/…' para a cópia do three.js que vem com o painel (o navegador usa um import map).
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const VENDOR = path.resolve(import.meta.dirname, '../../brain/web/static/vendor/three');

export async function resolve(specifier, context, nextResolve) {
  if (specifier === 'three') return { url: pathToFileURL(path.join(VENDOR, 'three.module.js')).href, shortCircuit: true };
  if (specifier.startsWith('three/addons/')) return { url: pathToFileURL(path.join(VENDOR, 'addons', specifier.slice('three/addons/'.length))).href, shortCircuit: true };
  return nextResolve(specifier, context);
}
