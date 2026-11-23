"""Casa 3D — o lado do navegador, conferido no Node: cada construtor de móvel do catálogo e a arquitetura da casa de exemplo
(`tests/js/casa3d_check.mjs`), a sintaxe de todos os módulos de `web/static/casa3d/` e os arquivos que eles importam.

ATENÇÃO: no Node 23, `node --check arquivo.js` com sintaxe de módulo ES não acusa erro nenhum (sai 0 até com o arquivo cortado
no meio); com a extensão .mjs ele confere de verdade — por isso cada arquivo é copiado para um .mjs antes."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from brain.map3d.catalog import catalog_json
from brain.map3d.demo import demo_plan

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "brain" / "web" / "static"
CASA3D = STATIC / "casa3d"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="sem o Node no PATH")
MODULES = sorted(CASA3D.rglob("*.js"))

# import estático (`import x from '…'`, `export … from '…'`, `import '…'`), dinâmico com texto fixo e endereços /static/… escritos
# no código (a tela carrega o visualizador por um deles)
STATIC_IMPORT = re.compile(r"""\b(?:import|export)\s+[\w*{}\s,$]*?\s*from\s*['"]([^'"]+)['"]|\bimport\s*['"]([^'"]+)['"]""")
DYNAMIC_IMPORT = re.compile(r"""\bimport\(\s*['"`]([^'"`$]+)['"`]\s*\)""")
STATIC_URL = re.compile(r"""['"`](/static/[^'"`?#\s$]+\.m?js)['"`]""")


def _node(*args: str, timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run([NODE, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _resolve(spec: str, origin: Path) -> Path:
    """Onde o navegador vai buscar o módulo (o import map da página: `three` e `three/addons/` ficam em vendor/three)."""
    if spec == "three":
        return STATIC / "vendor" / "three" / "three.module.js"
    if spec.startswith("three/addons/"):
        return STATIC / "vendor" / "three" / "addons" / spec[len("three/addons/"):]
    if spec.startswith("/static/"):
        return STATIC / spec[len("/static/"):]
    return (origin.parent / spec).resolve()


@needs_node
def test_every_catalog_kind_and_the_demo_house_build_in_node(tmp_path):
    catalog, house = tmp_path / "catalogo.json", tmp_path / "casa.json"
    catalog.write_text(json.dumps(catalog_json(), ensure_ascii=False), encoding="utf-8")
    house.write_text(json.dumps(demo_plan(), ensure_ascii=False), encoding="utf-8")
    out = _node("tests/js/casa3d_check.mjs", "--catalog", str(catalog), "--house", str(house))
    assert out.returncode == 0, f"casa3d_check.mjs falhou (código {out.returncode}):\n{out.stdout[-6000:]}\n{out.stderr[-3000:]}"


@needs_node
@pytest.mark.parametrize("path", MODULES, ids=lambda p: str(p.relative_to(CASA3D)))
def test_casa3d_module_parses_as_an_es_module(path, tmp_path):
    copy = tmp_path / f"{path.stem}.mjs"
    shutil.copyfile(path, copy)
    out = _node("--check", str(copy), timeout=60.0)
    assert out.returncode == 0, f"{path.relative_to(ROOT)} não é um módulo válido:\n{out.stderr.replace(str(copy), str(path))[-3000:]}"


def test_casa3d_imports_point_to_files_that_exist():
    assert MODULES, "brain/web/static/casa3d está vazia"
    missing = []
    for path in MODULES:
        src = path.read_text(encoding="utf-8")
        specs = [s for pair in STATIC_IMPORT.findall(src) for s in pair if s] + DYNAMIC_IMPORT.findall(src) + STATIC_URL.findall(src)
        for spec in dict.fromkeys(specs):
            if not _resolve(spec, path).is_file():
                missing.append(f"{path.relative_to(CASA3D)} → {spec}")
    assert not missing, "módulos que o navegador não vai achar:\n" + "\n".join(missing)


def _run_module(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    """Roda um trecho de módulo ES no Node com o `three` do painel (os ganchos de tests/js/casa3d_hooks.mjs) e os módulos da
    Casa 3D à mão em `S` (decor_geral, house, viewer-walk e viewer-edit). O trecho imprime "ok" no fim quando tudo confere."""
    script = tmp_path / "conferencia.mjs"
    head = f"""import {{ register }} from 'node:module';
import {{ pathToFileURL }} from 'node:url';
register(pathToFileURL({json.dumps(str(ROOT / 'tests' / 'js' / 'casa3d_hooks.mjs'))}).href, import.meta.url);
const at = (p) => pathToFileURL({json.dumps(str(CASA3D))} + '/' + p).href;
const S = {{ decor: await import(at('furniture/decor_geral.js')), house: await import(at('house.js')), walk: await import(at('viewer-walk.js')), edit: await import(at('viewer-edit.js')) }};
const fail = (msg, info) => {{ console.log('FALHA ' + msg + ' ' + JSON.stringify(info ?? null)); process.exitCode = 1; }};
"""
    script.write_text(head + body, encoding="utf-8")
    return _node(str(script))


@needs_node
def test_straight_stair_along_a_wall_runs_along_it_and_links_the_floors(tmp_path):
    # a planta monta a escada de parede como os outros móveis de parede: a largura ao longo da parede, as costas nela. Subindo
    # pela profundidade (contra a parede) ela seria uma "parede de degraus" de 6 cm de piso; o lance tem de correr ao longo dela
    body = """
const item = { id: 'escada', type: 'escada', room: 'sala', label: 'Escada reta de granito, encostada na parede', w: 3.2, d: 0.95, h: 2.9, x: 3.5, z: 0.535, rot: 0, wall: 'n' };
const lay = S.decor.stairLayout(item), f = lay.flights[0];
if (lay.shape !== 'reta' || Math.abs(Math.abs(f.ang) - Math.PI / 2) > 1e-9) fail('a reta encostada não corre ao longo da parede', { shape: lay.shape, ang: f.ang });
if (!(f.G >= 0.19 && lay.rise <= 0.185)) fail('degrau desconfortável', { G: f.G, R: lay.rise });
const rails = lay.rails(0.05).rails;
if (rails.length !== 1 || !rails[0].pts.every((p) => p[2] > 0)) fail('o guarda-corpo vai só na frente, longe da parede', rails);
const deep = S.decor.stairLayout({ type: 'escada', label: 'escada reta', w: 1, d: 3.6, h: 2.9, x: 1, z: 2, rot: 0 });
if (deep.flights[0].ang !== 0 || deep.approach) fail('a reta numa caixa funda continua subindo de +Z para −Z', deep.flights[0].ang);
const plan = S.edit.ensurePlan({ levels: [{ id: 't', elevation: 0 }, { id: 's', elevation: 2.9 }],
  rooms: [{ id: 'sala', level: 't', x: 0, z: 0, w: 7, d: 6, h: 2.7 }, { id: 'hall', level: 's', x: 0, z: 0, w: 7, d: 6, h: 2.7 }],
  openings: [{ id: 'p', kind: 'porta', room: 'sala', wall: 's', offset: 5.5, width: 0.9, main: true }], items: [item] });
const house = S.house.buildHouse(plan, {}), it = plan.items[0];
const wide = (lv) => house.colliders.filter((q) => q.level === lv && Math.min(q.maxX - q.minX, q.maxZ - q.minZ) > 0.21);
if (!wide('s').length) fail('sem o vão no piso de cima', house.colliders.length);
const c = { id: it.id, room: 'sala', from: 't', to: 's', y0: 0, y1: 2.9, cx: it.x, cz: it.z, rot: 0, w: it.w, d: it.d, layout: S.decor.stairLayout(it) };
const walls = (lv) => house.colliders.filter((q) => q.level === lv && Math.min(q.maxX - q.minX, q.maxZ - q.minZ) <= 0.21);
const things = (lv) => wide(lv).concat(lv === 't' ? S.walk.stairBoxes(c) : []);
const navs = new Map(), nav = (lv) => navs.get(lv) || navs.set(lv, S.walk.buildNav(house.bounds, walls(lv), [], 0.15, S.walk.BODY, lv === 's' ? plan.rooms.filter((r) => r.level === 's') : null, things(lv))).get(lv);
const links = S.walk.stairLinks([c], { nav, walls });
if (links.length !== 1 || links[0].line.pts.length < 10) fail('a escada não liga os pavimentos pelos degraus', links.map((L) => L.line.pts.length));
else {
  const w = new S.walk.Walker(), L = links[0];
  w.world = { boxes: (lv) => walls(lv).concat(things(lv)), supported: (lv, x, z) => lv === 't' || !!S.edit.roomAt(plan, lv, x, z, 0.03), links: () => links };
  w.place(L.bottom[0], L.bottom[1], 't', 0, S.walk.yawOf(L.foot[0] - L.bottom[0], L.foot[1] - L.bottom[1]));
  for (let t = 0; t < 9; t += 1 / 60) w.step(1 / 60, { x: -Math.sin(w.yaw) * w.pace.walk, z: -Math.cos(w.yaw) * w.pace.walk });
  if (w.level !== 's' || Math.abs(w.y - 2.9) > 1e-6) fail('segurando a tecla, quem anda não chega lá em cima', { level: w.level, y: w.y });
}
if (!process.exitCode) console.log('ok');
"""
    out = _run_module(tmp_path, body)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), f"{out.stdout[-4000:]}\n{out.stderr[-3000:]}"


@needs_node
def test_moving_a_stair_or_furniture_by_a_door_rebuilds_the_architecture(tmp_path):
    # o vão no piso de cima segue o desenho da escada e a folha da porta abre até o móvel mais perto (house.js): o que o viewer
    # compara para remontar a arquitetura (archKey) tem de mudar com eles — e não com um móvel longe de qualquer porta
    body = """
const plan = S.edit.ensurePlan({ levels: [{ id: 't', elevation: 0 }, { id: 's', elevation: 2.9 }],
  rooms: [{ id: 'sala', level: 't', x: 0, z: 0, w: 7, d: 6, h: 2.7 }, { id: 'quarto', level: 't', x: 7, z: 0, w: 4, d: 6, h: 2.7 }, { id: 'hall', level: 's', x: 0, z: 0, w: 7, d: 6, h: 2.7 }],
  openings: [{ id: 'p', kind: 'porta', room: 'sala', wall: 'l', offset: 3, width: 0.8, to: 'quarto' }],
  items: [{ id: 'escada', type: 'escada', room: 'sala', label: 'escada reta', w: 1, d: 3, h: 2.9, x: 1, z: 2, rot: 0 },
    { id: 'bau', type: 'bau', room: 'quarto', w: 0.8, d: 0.45, h: 0.5, x: 3, z: 5, rot: 0 },
    { id: 'vaso', type: 'vaso', room: 'sala', w: 0.4, d: 0.4, h: 0.6, x: 3, z: 5.5, rot: 0 }] });
const key = (p) => S.edit.archKey(p), base = key(plan), copy = () => JSON.parse(JSON.stringify(plan)), item = (p, id) => p.items.find((i) => i.id === id);
let p = copy(); item(p, 'escada').x += 0.5;
if (key(p) === base) fail('mover a escada não muda a arquitetura (o vão ficaria no lugar velho)');
p = copy(); item(p, 'escada').label = 'escada em L, vira à direita';
if (key(p) === base) fail('mudar a forma da escada pelo texto não muda a arquitetura');
p = copy(); Object.assign(item(p, 'bau'), { x: 0.5, z: 3.2 });
if (key(p) === base) fail('o baú levado para junto da porta não refaz a folha');
p = copy(); item(p, 'vaso').x = 3.3;
if (key(p) !== base) fail('um vaso longe de qualquer porta não muda a arquitetura');
const moved = S.edit.diffItems(plan, (() => { const q = copy(); item(q, 'escada').z += 0.3; return q; })());
if (!moved.rebuilt.some((i) => i.id === 'escada')) fail('a escada movida não é montada de novo (o lado livre e o corrimão dependem do lugar)', moved);
if (!process.exitCode) console.log('ok');
"""
    out = _run_module(tmp_path, body)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), f"{out.stdout[-4000:]}\n{out.stderr[-3000:]}"
