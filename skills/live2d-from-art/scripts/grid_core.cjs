'use strict';
// Private Node worker for render_grid.py. stdin: JSON. stdout: LE header + geometry, no files.
const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const {setTimeout: wait} = require('node:timers/promises');
const check = (ok, message) => { if (!ok) throw Error(message); };

async function loadCore(filename) {
  // Only the caller-selected, trusted external SDK is code. Do not require the model directory.
  const source = fs.readFileSync(filename, 'utf8');
  const mod = {exports: {}};
  const load = Function('require', 'module', 'exports', '__dirname', '__filename', 'fetch',
    source + '\nreturn typeof Live2DCubismCore !== "undefined" ? Live2DCubismCore : module.exports;');
  const C = load(createRequire(filename), mod, mod.exports, path.dirname(filename), filename, undefined);
  check(C?.Moc?.prototype?.hasMocConsistency && C.Utils?.hasIsVisibleBit && C.Version?.csmGetVersion,
    '需要支持一致性检查、可在 Node 运行的官方 Cubism Core JS');
  for (let i = 0; i < 200; i++) {
    try { if (C.Version.csmGetVersion()) return C; } catch { /* pending embedded Wasm */ }
    await wait(25);
  }
  throw Error('Core 初始化超时，请使用内嵌 Wasm 的可信版本');
}

function plan(p, config) {
  const index = new Map(p.ids.map((id, i) => [id, i]));
  check(index.size === p.count, '参数 ID 重复');
  const defaults = Float32Array.from(p.defaultValues);
  const axes = [config.x, config.y].map(id => {
    const i = index.get(id);
    check(i !== undefined, `缺少 ${id}，请用 --x-id / --y-id 指定两条头部轴`);
    const pivot = defaults[i];
    const scale = v => Math.fround(pivot + config.amount * (v - pivot));
    const levels = [scale(p.minimumValues[i]), pivot, scale(p.maximumValues[i])];
    check(levels.every(Number.isFinite) && levels[0] < pivot && levels[2] > pivot,
      `${id} 缺少默认值两侧的有效范围，不能生成九向`);
    return {i, levels};
  });
  check(axes[0].i !== axes[1].i, 'X、Y 不能使用同一参数');
  for (const [id, value] of Object.entries(config.fixed)) {
    const i = index.get(id), f = Math.fround(value);
    check(i !== undefined && axes.every(a => a.i !== i) && f >= p.minimumValues[i] && f <= p.maximumValues[i],
      `--set 参数不存在、与姿态冲突或超出范围：${id}`);
    defaults[i] = f;
  }
  const [x, y] = axes;
  const poses = [];
  for (const pitch of [...y.levels].reverse()) {
    for (const yaw of x.levels) {
      const values = defaults.slice();
      values[x.i] = yaw;
      values[y.i] = pitch;
      poses.push({yaw, pitch, values});
    }
  }
  return poses;
}

function sample(C, model, config) {
  const d = model.drawables, p = model.parameters, c = model.canvasinfo;
  const canvas = [c.CanvasWidth, c.CanvasHeight, c.CanvasOriginX, c.CanvasOriginY, c.PixelsPerUnit];
  check(canvas.every(Number.isFinite) && canvas[0] > 0 && canvas[1] > 0 && canvas[4] > 0, '画布或 PPU 无效');
  check(!model.offscreens?.count && d.count > 0 && d.count <= 20000, '不支持离屏混合、空模型或超过 20000 个网格');
  check(d.multiplyColors?.length === 4*d.count && d.screenColors?.length === 4*d.count,
    'Core 未提供 Multiply/Screen 颜色，请使用兼容的 5.x Core');
  const poses = plan(p, config);
  const header = {version: C.Version.csmGetVersion().toString(16), canvas, items: [], frames: []};
  const chunks = [];
  const append = a => chunks.push(Buffer.from(a.buffer, a.byteOffset, a.byteLength));
  const n = d.vertexCounts.reduce((s, v) => s+v, 0);
  const ni = d.indexCounts.reduce((s, v) => s+v, 0);
  check(n > 0 && n <= 2000000 && ni > 0 && ni <= 12000000, '网格为空或几何数据超过内存限制');
  const uv = new Float32Array(n*2), indices = new Uint32Array(ni);
  let v = 0, offset = 0;
  for (let i = 0; i < d.count; i++) {
    const tex = d.textureIndices[i], flags = d.constantFlags[i];
    const masks = Array.from(d.masks[i]);
    const count = d.vertexCounts[i], tri = d.indices[i];
    check(tex >= 0 && tex < config.numTextures, `网格 ${i} 纹理索引超出清单`);
    check(!(flags & ~15) && (flags & 3) !== 3, `网格 ${i} 的混合标志不受支持：${flags}`);
    check(masks.length === d.maskCounts[i] && masks.every(j => j >= 0 && j < d.count && j !== i),
      `网格 ${i} 蒙版引用无效`);
    check(masks.every(j => !d.maskCounts[j]), `网格 ${i} 使用嵌套蒙版，当前不支持`);
    check(tri.length === d.indexCounts[i] && !(tri.length % 3) && tri.every(j => j >= 0 && j < count),
      `网格 ${i} 三角索引无效`);
    check(d.vertexUvs[i].length === count*2 && d.vertexUvs[i].every(Number.isFinite), `网格 ${i} UV 无效`);
    header.items.push({tex, flags, masks, offset, length: tri.length});
    uv.set(d.vertexUvs[i], v*2);
    for (let k = 0; k < tri.length; k++) indices[offset+k] = v+tri[k];
    v += count;
    offset += tri.length;
  }
  header.vertices = n;
  header.indices = ni;
  append(uv);
  append(indices);
  for (const {yaw, pitch, values} of poses) {
    p.values.set(values);
    d.resetDynamicFlags();
    model.update();
    const order = Array.from(d.renderOrders);
    check(new Set(order).size === d.count, 'Core 返回的渲染顺序重复，无法确定前后层次');
    const sorted = order.map((_, i) => i).sort((a, b) => order[a] - order[b]);
    header.frames.push({yaw, pitch, sorted});
    // Copy each pose before the next Core update reuses the Wasm views.
    const xy = new Float32Array(2*n), colors = new Float32Array(7*d.count);
    let pos = 0;
    for (let i = 0; i < d.count; i++) {
      const points = d.vertexPositions[i];
      check(points.length === d.vertexCounts[i]*2, `网格 ${i} 顶点数不一致`);
      xy.set(points, pos);
      pos += points.length;
      colors[7*i] = C.Utils.hasIsVisibleBit(d.dynamicFlags[i]) ? d.opacities[i] : 0;
      colors.set(d.multiplyColors.subarray(i*4, i*4+3), 7*i+1);
      colors.set(d.screenColors.subarray(i*4, i*4+3), 7*i+4);
    }
    check(xy.every(Number.isFinite) && colors.every(Number.isFinite), 'Core 返回非有限顶点或颜色');
    append(xy);
    append(colors);
  }
  const meta = Buffer.from(JSON.stringify(header));
  const length = Buffer.alloc(4);
  length.writeUInt32LE(meta.length);
  return Buffer.concat([length, meta, ...chunks]);
}

async function main() {
  console.log = console.info = console.error; // reserve stdout for geometry, including on SDK startup
  const config = JSON.parse(fs.readFileSync(0, 'utf8'));
  check(require('node:os').endianness() === 'LE', '需要小端环境');
  const C = await loadCore(config.core);
  const file = fs.readFileSync(config.moc);
  check(file.length >= 64 && file.toString('ascii', 0, 4) === 'MOC3', 'MOC3 头无效');
  check(file[4] >= 1 && file[4] <= 5 && file[5] === 0, '仅支持小端 MOC3 版本字节 1～5；不支持新版离屏或扩展混合');
  const bytes = file.buffer.slice(file.byteOffset, file.byteOffset+file.length);
  check(C.Moc.prototype.hasMocConsistency(bytes) === 1, 'Core 一致性检查未通过，请核对模型与 Core 版本');
  const moc = C.Moc.fromArrayBuffer(bytes);
  check(moc, 'Core 无法加载 moc3');
  let model;
  try {
    model = C.Model.fromMoc(moc);
    check(model, 'Core 无法初始化模型');
    process.stdout.write(sample(C, model, config));
  } finally {
    model?.release();
    moc._release();
  }
}
main().catch(err => { console.error(err.message); process.exitCode = 2; });
