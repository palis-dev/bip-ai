#!/usr/bin/env node
/* Verificador da Casa 3D (roda no Node, sem navegador): monta cada móvel do catálogo em vários tamanhos e confere o contrato
 * de furniture/estar.js — cabe na caixa pedida, ocupa a caixa, fica apoiado no chão, só usa materiais do kit. Com --house,
 * também monta a arquitetura (house.js) de uma planta.
 *
 *   node tests/js/casa3d_check.mjs                       # todos os tipos do catálogo
 *   node tests/js/casa3d_check.mjs --only sofa,tv        # só alguns
 *   node tests/js/casa3d_check.mjs --catalog cat.json    # catálogo já em JSON (o pytest passa assim)
 *   node tests/js/casa3d_check.mjs --house plan.json     # + arquitetura dessa planta
 *
 * Sai com código 1 se algo falhar. */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import { register } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

register('./casa3d_hooks.mjs', import.meta.url);
const ROOT = path.resolve(import.meta.dirname, '../..');
const STATIC = path.join(ROOT, 'brain/web/static/casa3d');
const args = process.argv.slice(2);
const opt = (name) => { const i = args.indexOf(name); return i >= 0 ? args[i + 1] : null; };

function loadCatalog() {
  const file = opt('--catalog');
  if (file) return JSON.parse(fs.readFileSync(file, 'utf8'));
  const code = 'import json; from brain.map3d.catalog import catalog_json; print(json.dumps(catalog_json()))';
  for (const py of [path.join(ROOT, '.venv/bin/python'), 'python3', 'python']) {
    try { return JSON.parse(execFileSync(py, ['-c', code], { cwd: ROOT, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })); } catch { /* tenta o próximo */ }
  }
  throw new Error('não consegui ler o catálogo (brain.map3d.catalog): passe --catalog <arquivo.json>');
}

const THREE = await import('three');
const { BUILDERS, buildItem, hasBuilder } = await import(pathToFileURL(path.join(STATIC, 'furniture/index.js')).href);
const catalog = loadCatalog();
const only = opt('--only') ? new Set(opt('--only').split(',')) : null;
// tipos que, por natureza, não enchem a caixa em algum eixo (fios, hastes, copas): o mínimo de ocupação é menor
const SPARSE = new Set(['luminaria_piso', 'varal', 'rede', 'cabideiro', 'bicicleta', 'moto', 'lustre', 'ventilador_teto', 'ventilador', 'arvore', 'planta',
  'mesa_externa', 'tabua_passar', 'escada', 'toalheiro', 'pet', 'aspirador', 'espreguicadeira', 'banqueta', 'cadeira', 'cadeira_escritorio', 'bebedouro']);
// o que pode passar da caixa [x, z, y], em metros: nas mesas, w × d × h é a MESA e as cadeiras ficam em volta; nas camas, h é o topo do
// colchão e a cabeceira sobe; pias e tanques têm a torneira acima do tampo; a penteadeira tem o espelho acima da mesa
const OVER = { mesa_jantar: [0.35, 0.35, 0.3], mesa_redonda: [0.35, 0.35, 0.3], mesa_externa: [0.35, 0.35, 0.3], cama_casal: [0, 0, 0.6], cama_solteiro: [0, 0, 0.6],
  penteadeira: [0, 0, 0.75], pia_cozinha: [0, 0, 0.35], pia_banheiro: [0, 0, 0.35], tanque: [0, 0, 0.35], banheira: [0, 0, 0.25],
  prateleira: [0, 0, 0.25], escada: [0, 0, 0.95] };  // livros em cima da prateleira; o corrimão sobe acima do último degrau
const failures = [];
const fail = (type, msg) => failures.push(`${type}: ${msg}`);
let built = 0, meshesTotal = 0;

const missing = catalog.kinds.filter((k) => !hasBuilder(k.key)).map((k) => k.key);
const unknown = Object.keys(BUILDERS).filter((k) => !catalog.kinds.some((c) => c.key === k));
if (unknown.length) failures.push(`construtores sem tipo no catálogo: ${unknown.join(', ')}`);

for (const kind of catalog.kinds) {
  if (only && !only.has(kind.key)) continue;
  if (!hasBuilder(kind.key)) continue;
  const variants = [[1, 1, 1], [0.7, 0.75, 0.8], [1.4, 1.3, 1.2], [1.25, 0.8, 1]];
  for (const [kw, kd, kh] of variants) {
    const item = { id: `teste_${kind.key}`, type: kind.key, w: +(kind.w * kw).toFixed(3), d: +(kind.d * kd).toFixed(3), h: +(kind.h * kh).toFixed(3),
      color: kw > 1 ? '#7a8f6a' : null, color2: kd < 1 ? '#c9982f' : null, seats: kh > 1 ? 4 : null, label: kind.label };
    const tagName = `${kind.key} ${item.w}×${item.d}×${item.h}`;
    let obj;
    const warn = console.warn; let warned = null; console.warn = (...a) => { warned = a.map(String).join(' '); };
    try { obj = buildItem(item); } catch (err) { fail(tagName, `exceção ${err.message}`); console.warn = warn; continue; }
    console.warn = warn;
    if (warned) { fail(tagName, `o construtor lançou erro (caiu na caixa de reserva): ${warned.slice(0, 200)}`); continue; }
    built += 1;
    obj.updateMatrixWorld(true);
    let meshes = 0; let bad = null;
    obj.traverse((o) => {
      if (!o.isMesh) return;
      meshes += 1;
      const mats = Array.isArray(o.material) ? o.material : [o.material];
      for (const m of mats) if (!m || !m.isMeshStandardMaterial) bad = `material fora do kit em ${o.type}`;
      const pos = o.geometry.getAttribute('position');
      if (!pos || !pos.count) bad = 'malha sem vértices';
      else for (let i = 0; i < pos.array.length; i += 97) if (!Number.isFinite(pos.array[i])) { bad = 'vértice NaN'; break; }
    });
    meshesTotal += meshes;
    if (!meshes) { fail(tagName, 'não devolveu nenhuma malha'); continue; }
    if (bad) fail(tagName, bad);
    if (meshes > 420) fail(tagName, `malhas demais (${meshes}): junte ou simplifique`);
    const b = new THREE.Box3().setFromObject(obj, true);
    const tol = (v) => 0.025 + v * 0.02;
    const { w, d, h } = item;
    const [ox, oz, oy] = OVER[kind.key] || [0, 0, 0];
    if (b.min.x < -w / 2 - tol(w) - ox || b.max.x > w / 2 + tol(w) + ox) fail(tagName, `passa da largura: x de ${b.min.x.toFixed(3)} a ${b.max.x.toFixed(3)} (pedido ±${(w / 2).toFixed(3)})`);
    if (b.min.z < -d / 2 - tol(d) - oz || b.max.z > d / 2 + tol(d) + oz) fail(tagName, `passa da profundidade: z de ${b.min.z.toFixed(3)} a ${b.max.z.toFixed(3)} (pedido ±${(d / 2).toFixed(3)})`);
    if (b.min.y < -tol(h) || b.max.y > h + tol(h) + oy) fail(tagName, `passa da altura: y de ${b.min.y.toFixed(3)} a ${b.max.y.toFixed(3)} (pedido 0..${h})`);
    const min = SPARSE.has(kind.key) ? 0.35 : 0.7;
    const fill = [(b.max.x - b.min.x) / w, (b.max.z - b.min.z) / d, (b.max.y - b.min.y) / h];
    ['largura', 'profundidade', 'altura'].forEach((axis, i) => {
      if (fill[i] < min) fail(tagName, `ocupa só ${(fill[i] * 100).toFixed(0)}% da ${axis} pedida (mínimo ${min * 100}%)`);
    });
    if (kind.mount === 'piso' && b.min.y > 0.03) fail(tagName, `não toca o chão (começa em y=${b.min.y.toFixed(3)})`);
  }
}

if (opt('--house')) {
  const plan = JSON.parse(fs.readFileSync(opt('--house'), 'utf8'));
  try {
    const { buildHouse } = await import(pathToFileURL(path.join(STATIC, 'house.js')).href);
    const house = buildHouse(plan, {});
    if (!house || !house.group || !house.group.isObject3D) fail('house', 'buildHouse não devolveu {group}');
    else {
      house.group.updateMatrixWorld(true);
      let meshes = 0; house.group.traverse((o) => { if (o.isMesh) meshes += 1; });
      if (!meshes) fail('house', 'nenhuma malha na arquitetura');
      for (const key of ['rooms', 'segments', 'colliders', 'doorways']) if (house[key] === undefined) fail('house', `falta ${key} no retorno de buildHouse`);
      const rooms = house.rooms instanceof Map ? house.rooms.size : Object.keys(house.rooms || {}).length;
      if (rooms !== plan.rooms.length) fail('house', `rooms tem ${rooms} entradas, a planta tem ${plan.rooms.length} cômodos`);
      const b = new THREE.Box3().setFromObject(house.group);
      console.log(`house: ${meshes} malhas, caixa x ${b.min.x.toFixed(2)}..${b.max.x.toFixed(2)} y ${b.min.y.toFixed(2)}..${b.max.y.toFixed(2)} z ${b.min.z.toFixed(2)}..${b.max.z.toFixed(2)}, ` +
        `${(house.segments || []).length} trechos de parede, ${(house.colliders || []).length} colisores, ${(house.doorways || []).length} passagens`);
    }
  } catch (err) { fail('house', `exceção: ${err.stack || err.message}`); }
}

console.log(`móveis: ${Object.keys(BUILDERS).length} construtores, ${built} montagens, ${meshesTotal} malhas`);
if (missing.length) console.log(`SEM CONSTRUTOR (${missing.length}): ${missing.join(', ')}`);
if (failures.length) { console.log(`\nFALHAS (${failures.length}):\n- ${failures.join('\n- ')}`); process.exit(1); }
if (missing.length && !only && !args.includes('--allow-missing')) process.exit(1);
console.log('ok');
