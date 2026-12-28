#!/usr/bin/env node
'use strict';
// Read-only Cubism Core sampler. Only --core is executable input; supply a trusted local build.
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const usage = 'node scripts/probe.cjs MODEL_DIR --core TRUSTED_CORE_JS --out NEW_REPORT.json [--map MAP.json]';
const groups = ['head', 'neck', 'shoulder', 'collar', 'ears'];
const standard = {x:'ParamAngleX', y:'ParamAngleY', z:'ParamAngleZ',
  bodyX:'ParamBodyAngleX', bodyY:'ParamBodyAngleY', bodyZ:'ParamBodyAngleZ'};
function check(ok, msg) { if (!ok) throw Error(msg); }
function object(v, name, keys) {
  check(v && typeof v === 'object' && !Array.isArray(v), `${name} 应为 JSON 对象`);
  if (keys) for (const k of Object.keys(v)) check(keys.includes(k), `${name} 未知字段: ${k}`);
  return v;
}
function local(s) {
  check(typeof s === 'string' && s.trim() && !/^[\\/]{2}/.test(s) &&
    !s.replace(/^[a-z]:[\\/]/i, '').includes(':'), '只接受本地路径');
  return s;
}
function inside(dir, file) {
  const rel = path.relative(dir, file);
  return !path.isAbsolute(rel) && rel !== '..' && !rel.startsWith('..'+path.sep);
}
function input(s, dir) {
  local(s);
  const file = dir ? path.resolve(dir, s) : path.resolve(s);
  if (dir) check(!path.isAbsolute(s) && inside(dir, file), '模型引用越界');
  const real = local(fs.realpathSync(file));
  check((!dir || inside(dir, real)) && fs.statSync(real).isFile(), `不是目录内的普通文件: ${s}`);
  return real;
}
function json(file) { return JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/, '')); }
function options([folder, ...args]) {
  const flags = new Map();
  for (let i=0; i<args.length; i+=2) {
    const k = args[i];
    check(['--core','--out','--map'].includes(k) && !flags.has(k) && args[i+1], usage);
    flags.set(k, args[i+1]);
  }
  check(folder && flags.has('--core') && flags.has('--out'), usage);
  const dir = local(fs.realpathSync(local(folder)));
  const dest = path.resolve(local(flags.get('--out')));
  const out = path.join(local(fs.realpathSync(path.dirname(dest))), path.basename(dest));
  check(/\.json$/i.test(out) && !inside(dir, out) && !fs.existsSync(out), '--out 须为模型目录外的新 JSON 文件');
  const entries = fs.readdirSync(dir).filter(n => /\.model3\.json$/i.test(n));
  check(entries.length === 1, 'MODEL_DIR 顶层须有且仅有一个 .model3.json');
  const ref = json(input(entries[0], dir)).FileReferences?.Moc;
  check(typeof ref === 'string' && /\.moc3$/i.test(ref), '缺少有效 FileReferences.Moc');
  const mocFile = input(ref, dir);
  const map = flags.has('--map') ? json(input(flags.get('--map'))) : {};
  object(map, 'map', ['axes','set','bodies','groups']);
  object(map.axes ??= {}, 'axes', Object.keys(standard));
  object(map.groups ??= {}, 'groups', groups);
  object(map.set ??= {}, 'set');
  const core = input(flags.get('--core'));
  check(/\.c?js$/i.test(core) && !inside(dir,core) && !inside(dir,path.resolve(flags.get('--core'))), '--core 需要模型目录外的可信 .js 或 .cjs');
  return {out, core, mocFile, map};
}

// The official script defines Live2DCubismCore in its own scope, not necessarily module.exports.
async function load(file) {
  const mod = {exports:{}};
  const source = fs.readFileSync(file, 'utf8');
  const C = Function('require','__dirname','__filename','module','exports','fetch',
    source+'\nreturn Live2DCubismCore;')(require, path.dirname(file), file, mod, mod.exports, undefined);
  check(C?.Version?.csmGetVersion && C.Moc?.prototype?.hasMocConsistency, 'Core 缺少版本或一致性 API');
  for (let n=0; n<150; n++) {
    try {
      const version = C.Version.csmGetVersion();
      if (version) return {C, version:version.toString(16)};
    } catch { /* embedded Wasm may still be initializing */ }
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  throw Error('Core 初始化超时');
}

function plan(params, map) {
  const byId = new Map(params.map(p => [p.id,p]));
  function validate(values, label, reserved) {
    for (const [id,v] of Object.entries(object(values, label))) {
      const p = byId.get(id);
      check(p && !reserved.has(id) && Number.isFinite(v) && Math.fround(v)>=p.min && Math.fround(v)<=p.max,
        `${label}: 参数不存在、冲突或越界 ${id}=${v}`);
    }
  }
  const axes = {}, used = new Set();
  for (const [k,id] of Object.entries({...standard,...map.axes})) {
    if (id === null) { axes[k] = {id, status:'not_applicable'}; continue; }
    check(typeof id === 'string' && id && !used.has(id), `轴 ID 为空或重复: ${k}`);
    const p = byId.get(id);
    check(p || !Object.hasOwn(map.axes,k), `指定轴不存在: ${id}`);
    if (p) used.add(id);
    const values = p ? [...new Set([p.default,p.min,p.max])] : [];
    axes[k] = {id, values, status: !p ? 'missing' : ['fixed','one_sided','available'][values.length-1]};
  }
  validate(map.set, 'set', used);
  const heads = [{}];
  for (const k of ['x','y','z']) {
    const {id,values} = axes[k];
    if (values?.length) {
      const previous = heads.splice(0);
      for (const v of values) for (const h of previous) heads.push({...h,[id]:v});
    }
  }
  const bodies = [{name:'default',inputs:{}}];
  if (map.bodies === undefined) {
    for (const k of ['bodyX','bodyY','bodyZ']) {
      const {id,values} = axes[k];
      for (const v of values?.slice(1) ?? []) bodies.push({name:`${id}=${v}`, inputs:{[id]:v}});
    }
  } else if (map.bodies !== null) {
    const reserved = new Set([...Object.keys(heads[0]),...Object.keys(map.set)]);
    for (const [name,inputs] of Object.entries(object(map.bodies, 'bodies'))) {
      validate(inputs, name, reserved);
      check(name && name!=='default' && Object.entries(inputs).some(([k,v]) => Math.fround(v)!==byId.get(k).default),
        `身体对照须有名称且不同于默认姿态: ${name}`);
      bodies.push({name,inputs});
    }
  }
  return {axes, heads, bodies};
}

const round = n => Number(n.toPrecision(7));
function coverage(n, expected) { return !n ? 'not_tested' : n===expected ? 'measured' : 'partial'; }
// Same vertex IDs, no registration. Invisible endpoints never count as visible evidence.
function delta(a, b, ids, ppu, includeHidden=false) {
  let peak = -1, drawable, vertex, paired = 0, opacity = 0;
  for (let i=0; i<ids.length; i++) {
    opacity = Math.max(opacity, Math.abs(a.alpha[i]-b.alpha[i]));
    if (!includeHidden && !(a.visible[i] && b.visible[i])) continue;
    const u=a.xy[i], v=b.xy[i];
    if (u.length<6) continue;
    paired++;
    for (let j=0; j<u.length; j+=2) {
      const q=(v[j]-u[j])**2 + (v[j+1]-u[j+1])**2;
      if (q>peak) { peak=q; drawable=ids[i]; vertex=j/2; }
    }
  }
  return {paired, maxPx:paired ? round(Math.sqrt(peak)*ppu) : null,
    drawable, vertex, maxOpacityDelta:round(opacity)};
}

// Ear fit: rotation + translation only. Relative size uses RMS radius, not the screen AABB.
function geometry(a, b, indices, ppu, ear) {
  let ax=0, ay=0, bx=0, by=0, peak=-1, sum=0, vertex;
  const n=indices.length;
  for (const i of indices) {
    const j=2*i, x=a[j], y=a[j+1], u=b[j], v=b[j+1];
    ax+=x; ay+=y; bx+=u; by+=v;
    const q=(u-x)**2+(v-y)**2;
    sum+=q;
    if (q>peak) { peak=q; vertex=i; }
  }
  ax/=n; ay/=n; bx/=n; by/=n;
  const result = {maxPx:round(Math.sqrt(peak)*ppu), vertex, rmsPx:round(Math.sqrt(sum/n)*ppu),
    dxPx:round((bx-ax)*ppu), dyPx:round((by-ay)*ppu)};
  if (!ear) return result;
  let aa=0, bb=0, dot=0, cross=0;
  for (const i of indices) {
    const j=2*i, x=a[j]-ax, y=a[j+1]-ay, u=b[j]-bx, v=b[j+1]-by;
    aa+=x*x+y*y; bb+=u*u+v*v; dot+=x*u+y*v; cross+=x*v-y*u;
  }
  if (!aa) return {...result, radiusChangePct:null, rigidRmsPx:null};
  result.radiusChangePct=round(100*(Math.sqrt(bb/aa)-1));
  result.rigidRmsPx=round(Math.sqrt(Math.max(0,aa+bb-2*Math.hypot(dot,cross))/n)*ppu);
  return result;
}

function targets(config, d, rest, canvas) {
  const {PixelsPerUnit:ppu, CanvasOriginX:ox, CanvasOriginY:oy}=canvas;
  const report = {}, active = [];
  for (const name of groups) {
    const list=config[name];
    const group=report[name]={status:list===null?'not_applicable':'not_tested', items:[]};
    if (list==null) continue;
    check(Array.isArray(list), `groups.${name} 应为数组或 null`);
    for (const spec of list) {
      const {id,box}=typeof spec==='string' ? {id:spec} : object(spec,name,['id','box']);
      check(typeof id==='string' && id, `${name} 缺少 Drawable ID`);
      if (box!==undefined) check(Array.isArray(box) && box.length===4 && box.every(Number.isFinite) &&
        box[0]<box[2] && box[1]<box[3], `${id} 选框无效`);
      const i=d.ids.indexOf(id), item={id,box,status:'not_tested'};
      group.items.push(item);
      if (i<0) { item.reason='unknown_drawable'; continue; }
      const xy=rest.xy[i], indices=[];
      for (let j=0; j<xy.length; j+=2) {
        const x=ox+xy[j]*ppu, y=oy-xy[j+1]*ppu;
        if (!box || (x>=box[0] && y>=box[1] && x<=box[2] && y<=box[3])) indices.push(j/2);
      }
      item.vertices=indices.length;
      if (indices.length<3 || !d.indices[i].length) { item.reason='insufficient_mesh'; continue; }
      item.samples=[];
      active.push({i,item,indices,ear:name==='ears'});
    }
  }
  return {report,active};
}

function summarize(items, key, expected) {
  const rows=items.filter(r=>r[key]);
  const summary={status:coverage(rows.length,expected), compared:rows.length, expected,
    nonzero:rows.filter(r=>r[key].maxPx>0).length};
  for (const metric of ['maxPx','rmsPx','radiusChangePct','rigidRmsPx']) {
    for (const r of rows) {
      const v=r[key][metric];
      if (v!=null && (!summary[metric] || Math.abs(v)>Math.abs(summary[metric].value)))
        summary[metric]={value:v,frame:r.frame};
    }
  }
  return summary;
}

function probe(C, model, map) {
  const p=model.parameters, d=model.drawables, canvas=model.canvasinfo, ppu=canvas.PixelsPerUnit;
  check(Number.isFinite(ppu) && ppu>0 && [canvas.CanvasOriginX,canvas.CanvasOriginY].every(Number.isFinite), '画布参数异常');
  check(new Set(p.ids).size===p.count && new Set(d.ids).size===d.count && d.count>0, '参数或网格 ID 异常');
  const parameters=p.ids.map((id,i)=>{
    const min=p.minimumValues[i], max=p.maximumValues[i], def=p.defaultValues[i];
    check([min,max,def].every(Number.isFinite) && min<=def && def<=max, `参数范围异常: ${id}`);
    return {id,min,default:def,max};
  });
  const {axes,heads,bodies}=plan(parameters,map);
  const validMesh=d.ids.map((id,i)=>{
    const tri=d.indices[i];
    check(tri.length%3===0 && tri.every(v=>v>=0 && v<d.vertexCounts[i]), `三角索引异常: ${id}`);
    return tri.length>0 && d.vertexCounts[i]>=3;
  });
  check(validMesh.some(Boolean), '模型没有可测网格');
  function sample(inputs) {
    p.values.set(p.defaultValues);
    for (const [id,v] of Object.entries({...map.set,...inputs})) p.values[p.ids.indexOf(id)]=v;
    d.resetDynamicFlags();
    model.update();
    const alpha=d.opacities.slice(), visible=[], xy=[];
    for (let i=0; i<d.count; i++) {
      const pos=d.vertexPositions[i];
      check(pos.length===2*d.vertexCounts[i] && Number.isFinite(alpha[i]), `网格异常: ${d.ids[i]}`);
      for (let j=0; j<pos.length; j++) if (!Number.isFinite(pos[j])) throw Error(`顶点非有限: ${d.ids[i]}`);
      visible.push(validMesh[i] && alpha[i]>0.001 && C.Utils.hasIsVisibleBit(d.dynamicFlags[i]));
      xy.push(pos.slice()); // Core reuses live buffers on the next update
    }
    return {xy,alpha,visible};
  }
  const rest=sample({});
  const drawables=d.ids.map((id,i)=>({id,vertices:d.vertexCounts[i],alpha:rest.alpha[i],visible:rest.visible[i]}));
  const {report,active}=targets(map.groups,d,rest,canvas);
  for (const axis of parameters) {
    const {id,min,max}=axis;
    if (min===max) { axis.status='not_tested'; continue; }
    const low=sample({[id]:min}), high=sample({[id]:max});
    axis.status='measured';
    axis.endpoints=delta(low,high,d.ids,ppu,true);
  }
  const frames=[], center=[];
  for (const [bi,body] of bodies.entries()) {
    let neutral;
    for (const [hi,head] of heads.entries()) {
      const now=bi || hi ? sample({...body.inputs,...head}) : rest;
      if (!hi) neutral=now;
      if (!bi) center.push(now);
      const frame=frames.length;
      const compare=(ref,index)=>({ref:index,...delta(ref,now,d.ids,ppu)});
      frames.push({frame,body:body.name,head,
        fixedBody:hi ? compare(neutral,frame-hi) : null,
        varyBody:bi ? compare(center[hi],hi) : null});
      for (const {i,item,indices,ear} of active) {
        const measure=ref=>now.visible[i] && ref.visible[i] ? geometry(ref.xy[i],now.xy[i],indices,ppu,ear) : null;
        item.samples.push({frame,alpha:now.alpha[i],visible:now.visible[i],
          fixedBody:hi ? measure(neutral) : null, varyBody:bi ? measure(center[hi]) : null});
      }
    }
  }
  const base=frames.slice(0,heads.length);
  const atDefault=(f,k)=>f.head[axes[k].id]===heads[0][axes[k].id];
  const nine=base.filter(f=>atDefault(f,'z'));
  const roll=base.filter(f=>!atDefault(f,'z') && atDefault(f,'x') && atDefault(f,'y'));
  for (const {item} of active) {
    item.nine=summarize(nine.map(f=>item.samples[f.frame]),'fixedBody',8);
    item.roll=summarize(roll.map(f=>item.samples[f.frame]),'fixedBody',2);
    item.fixedBody=summarize(item.samples,'fixedBody',frames.length-bodies.length);
    item.varyBody=summarize(item.samples,'varyBody',frames.length-heads.length);
    const n=item.fixedBody.compared+item.varyBody.compared;
    item.status=coverage(n,item.fixedBody.expected+item.varyBody.expected);
    if (!n) item.reason=frames.length===1?'no_contrast':'no_visible_pair';
  }
  for (const g of Object.values(report)) if (g.items.length) {
    const statuses=g.items.map(t=>t.status);
    g.status=statuses.every(s=>s==='measured')?'measured':statuses.every(s=>s==='not_tested')?'not_tested':'partial';
  }
  function tested(list,expected,key) {
    return summarize(list.filter(f=>f[key]?.paired>0),key,expected);
  }
  const tests={nine:tested(nine,8,'fixedBody'),roll:tested(roll,2,'fixedBody'),
    fixedBody:tested(frames,frames.length-bodies.length,'fixedBody'),
    varyBody:tested(frames,frames.length-heads.length,'varyBody')};
  return {canvas,parts:model.parts.count,vertices:drawables.reduce((s,d)=>s+d.vertices,0),
    tests,axes,set:map.set,bodies,headsPerBody:heads.length,groups:report,parameters,drawables,frames};
}

async function main() {
  const args=process.argv.slice(2);
  if (args.length===1 && args[0]==='--help') return console.log(usage);
  const {out,core,mocFile,map}=options(args);
  const {C,version}=await load(core);
  const bytes=fs.readFileSync(mocFile);
  const sha256=createHash('sha256').update(bytes).digest('hex');
  const data=bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength);
  check(C.Moc.prototype.hasMocConsistency(data)===1, 'Core 一致性检查失败');
  const moc=C.Moc.fromArrayBuffer(data);
  check(moc,'Core 无法读取 moc3');
  let model, result;
  try {
    model=C.Model.fromMoc(moc);
    check(model,'Core 无法创建模型');
    result=probe(C,model,map);
  } finally {
    model?.release();
    moc._release();
  }
  const report={schema:1,coreVersionHex:version,mocSha256:sha256,consistency:true,
    counts:{parameters:result.parameters.length,drawables:result.drawables.length,frames:result.frames.length},...result};
  fs.writeFileSync(out,JSON.stringify(report,null,2)+'\n',{flag:'wx'});
  console.log(`Core ${version} | ${result.parameters.length} 参数 | ${result.drawables.length} 网格 | ${result.frames.length} 姿态`);
  console.log(`九向 ${result.tests.nine.status}，歪头 ${result.tests.roll.status}，变身体 ${result.tests.varyBody.status}。仅测几何，不作画质判断。`);
  console.log(groups.map(k=>`${k}: ${result.groups[k].status}`).join(' | '));
}
main().catch(err=>{console.error(`probe: ${err.message || err}`); process.exitCode=2;});
