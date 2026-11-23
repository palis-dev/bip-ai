/* Casa 3D — o índice dos móveis: junta os construtores de cada categoria e monta o móvel de um item da planta.
 * O contrato dos construtores está no topo de estar.js. */
import { hex, mat, rbox, rng } from '../kit.js';
import { BUILDERS as banhoServico } from './banho_servico.js';
import { BUILDERS as cozinha } from './cozinha.js';
import { BUILDERS as decorGeral } from './decor_geral.js';
import { BUILDERS as estar } from './estar.js';
import { BUILDERS as externo } from './externo.js';
import { BUILDERS as jantar } from './jantar.js';
import { BUILDERS as quarto } from './quarto.js';

export const BUILDERS = { ...estar, ...jantar, ...cozinha, ...quarto, ...banhoServico, ...externo, ...decorGeral };

export function hasBuilder(type) {
  return typeof BUILDERS[type] === 'function';
}

const size = (v, fallback) => (Number.isFinite(+v) && +v > 0 ? Math.max(0.01, +v) : fallback);

/** O item como os construtores o recebem: medidas válidas, cores em '#rrggbb' (ou null) e o acaso estável `rnd`. */
export function normalizeItem(item) {
  return {
    ...item,
    w: size(item.w, 0.5), d: size(item.d, 0.5), h: size(item.h, 0.5),
    color: item.color ? hex(item.color, null) : null,
    color2: item.color2 ? hex(item.color2, null) : null,
    material: String(item.material || ''),
    seats: Number.isFinite(+item.seats) && +item.seats > 0 ? Math.round(+item.seats) : null,
    label: String(item.label || ''), details: String(item.details || ''),
    rnd: rng(`${item.id || item.type}:${item.type}`),
  };
}

function fallbackBox(it) {
  return rbox(it.w, it.h, it.d, mat.basic(it.color || '#b9b3a6', 0.7), 0, 0, 0, 0.03);
}

/** Monta o móvel (um THREE.Group na convenção de estar.js). Tipo desconhecido ou construtor com erro → uma caixa do tamanho certo. */
export function buildItem(item) {
  const it = normalizeItem(item);
  let object;
  try {
    object = (BUILDERS[it.type] || BUILDERS.objeto || fallbackBox)(it);
  } catch (err) {
    console.warn(`casa3d: o móvel “${it.type}” falhou ao montar`, err);
    object = fallbackBox(it);
  }
  if (!object || !object.isObject3D) object = fallbackBox(it);
  object.name = `item:${item.id || it.type}`;
  object.userData.itemId = item.id || null;
  object.userData.type = it.type;
  return object;
}
