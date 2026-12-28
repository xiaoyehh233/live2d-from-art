"""同画布透明 PNG → 基础 Live2D 运行包，默认使用随包的 MIT 导出模块，可指定兼容本地导出器。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True  # 外部仓库只读，包括 __pycache__
try:
    import numpy as np
    from PIL import Image
except ImportError as exc:
    sys.exit(f'请在当前 Python 环境安装 numpy 和 Pillow：{exc}')

PAD = 4
SIZES = (512, 1024, 2048, 4096)


@dataclass
class Layer:
    path: Path
    box: tuple[int, int, int, int]
    role: str
    side: str | None
    size: tuple[int, int]
    page: int = 0
    xy: tuple[int, int] = (0, 0)


def load_exporter(repo):
    src = repo / 'src'
    for mod in ('autorig/__init__', 'autorig/autorig', 'autorig/build', 'autorig/mesh',
                'autorig/classify', 'autorig/rig', 'autorig/emit', 'autorig/physics',
                'moc3/__init__', 'moc3/io', 'moc3/_layout'):
        if not (src / f'{mod}.py').is_file():
            raise ValueError(f'--exporter 应指向完整的 live2d-autorig-claude 仓库根目录，缺 src/{mod}.py')
    sys.path.insert(0, str(src))
    from autorig.autorig import _make_context, _plan_deformation  # 检查私有接口兼容性


# 先将常见中文和简写转为外部分类器的词汇；显式 L/R 优先于几何推测。
WORDS = {
    '左': 'left', '右': 'right', '眼白': 'eye white', '眼球': 'eye iris', '瞳孔': 'eye pupil',
    '虹膜': 'eye iris', '眼皮': 'eyelid', '眼睛': 'eye', '眼': 'eye', '睫毛': 'eyelash',
    '眉毛': 'brow', '眉': 'brow', '嘴巴': 'mouth', '嘴': 'mouth', '口腔': 'mouth inner',
    '嘴唇': 'lip', '鼻': 'nose', '腮红': 'blush', '脸': 'face', '面部': 'face', '耳': 'ear',
    '刘海': 'front hair', '前发': 'front hair', '后发': 'back hair', '侧发': 'side hair',
    '呆毛': 'ahoge', '头发': 'hair', '头': 'head', '脖子': 'neck', '颈': 'neck',
    '身体': 'body', '躯干': 'torso', '手臂': 'arm', '手': 'hand', '裙': 'skirt', '腿': 'leg',
}
WORD_RE = re.compile('|'.join(sorted(WORDS, key=len, reverse=True)))


def classify(path, index, box, canvas):
    from autorig.classify import classify_one

    s = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', path.stem)
    s = WORD_RE.sub(lambda m: f' {WORDS[m[0]]} ', s)
    s = re.sub(r'[\W_]+', ' ', s).strip().lower()
    s = re.sub(r'\beye ball\b', 'eyeball', s)
    s = re.sub(r'\beye lid\b', 'eyelid', s)
    s = re.sub(r'\b(iris|pupil|eyeball)\b', r'eye \1', s)
    s = re.sub(r'\bhair (front|side)\b', r'\1 hair', s)
    if re.search(r'\beye\b', s) and not re.search(r'white|iris|pupil|eyeball|lash|lid|light|shadow|brow', s):
        s += ' eyelid'
    x0, y0, x1, y1 = box
    rec = dict(name=s, file=path.name, index=index, center=((x0+x1)/2, (y0+y1)/2))
    part = classify_one(rec, canvas)
    role, side = part['role'], part['side']
    note = '（推测，请复核）' if part['confidence'] < 0.6 else ''
    print(f"{index:03} {path.name} → {role} {side or ''}{note}")
    return role, side


def read_layers(folder, limit):
    files = sorted((p for p in folder.iterdir() if p.suffix.lower() == '.png'),
                   key=lambda p: (p.name.casefold(), p.name))
    if len(files) < 2:
        raise ValueError('至少需要两张同画布的独立透明 PNG；单图请先拆层并补全遮挡。')
    layers, canvas = [], None
    for i, path in enumerate(files, 1):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'需要普通 PNG 文件：{path.name}')
        with Image.open(path, formats=['PNG']) as im:
            canvas = canvas or im.size
            if im.size != canvas or im.is_animated:
                raise ValueError(f'{path.name}：必须为同画布 {canvas} 的静态 PNG，实际 {im.size}')
            alpha = im.convert('RGBA').getchannel('A')
            box = alpha.getbbox()
            if not box or alpha.getextrema()[0] != 0:
                raise ValueError(f'{path.name}：空层或无完全透明像素，请检查独立分层和背景')
        role, side = classify(path, i, box, canvas)
        w, h = box[2]-box[0], box[3]-box[1]
        scale = min(1, (limit - 2*PAD) / max(w, h))
        size = tuple(max(1, round(d * scale)) for d in (w, h))
        if scale < 1:
            print(f'提示：{path.name} 纹理缩至 {size}，画布位置与比例不变。')
        layers.append(Layer(path, box, role, side, size))
    return layers, canvas


def pack(layers, requested):
    # 按高度排图集，不改变绘制顺序。每个矩形四周保留透明隔离带。
    area = sum((w+2*PAD)*(h+2*PAD) for w, h in (l.size for l in layers))
    need = max(math.sqrt(area), max(max(l.size) for l in layers) + 2*PAD)
    edge = requested or next((n for n in SIZES if n >= need), SIZES[-1])
    x = y = row = page = 0
    for layer in sorted(layers, key=lambda l: l.size[1], reverse=True):
        w, h = (d + 2*PAD for d in layer.size)
        if x + w > edge:
            x, y, row = 0, y + row, 0
        if y + h > edge:
            x = y = row = 0
            page += 1
        layer.page, layer.xy = page, (x+PAD, y+PAD)
        x += w
        row = max(row, h)
    return edge, page + 1


def grid(layer, canvas, edge):
    from autorig.mesh import Mesh

    # 包住整个 alpha 外接框，保留同一层的多个孤岛；形变只用原画布坐标。
    w, h = canvas
    x0, y0, x1, y1 = layer.box
    nx, ny = (max(2, math.ceil(16*d / max(canvas))) for d in (x1-x0, y1-y0))
    u, v = np.meshgrid(np.linspace(0, 1, nx+1), np.linspace(0, 1, ny+1))
    local = np.column_stack((u.ravel(), v.ravel()))
    px = local * (x1-x0, y1-y0) + (x0, y0)
    verts = (px - (w/2, h/2)) / (w, -w)  # 解析形变以 Y 向上为正
    uv = (local * layer.size + layer.xy) / edge
    cells = np.arange((nx+1)*(ny+1)).reshape(ny+1, nx+1)[:-1, :-1]
    triangles = cells[..., None] + [0, nx+1, 1, 1, nx+1, nx+2]
    return Mesh(verts.astype('float32'), uv.astype('float32'), triangles.ravel().astype('uint16'))


def paired_whites(layers):
    """Only pair an eye component with a unique, nearby sclera on the same side."""
    pairs = {}
    for i, layer in enumerate(layers):
        if layer.role not in ('eyeball', 'eye_light', 'eyelash', 'eyelid', 'eye_shadow'):
            continue
        if layer.side not in ('left', 'right'):
            continue
        x, y, r, b = layer.box
        candidates = []
        for j, white in enumerate(layers):
            if white.role != 'eye_white' or white.side != layer.side:
                continue
            x0, y0, x1, y1 = white.box
            if min(r, x1) > max(x, x0) and max(y, y0) - min(b, y1) < (y1-y0)/2:
                candidates.append(j)
        if len(candidates) == 1:
            pairs[i] = candidates[0]
    return pairs


def local_feature(pose, controls, role, ctx, mesh, white):
    # 特征按静止局部框先变形，再转头。否则闭眼、张口会拉回未转头的世界坐标。
    from autorig.rig import head_transform, ROLE_FOLLOW

    slots = {p.pid: i for i, p in enumerate(controls)}
    axes = [slots['ParamAngle'+k] for k in 'XYZ']
    rest = [controls[i].keys.index(controls[i].default) for i in axes]
    blink = next((slots[k] for k in ('ParamEyeLOpen', 'ParamEyeROpen') if k in slots), None)
    if white is not None:
        ys = white.verts[:, 1].astype(float)
        span = float(np.ptp(ys))
        seam = ys.min() + span * 0.36

    def evaluate(cell):
        local = list(cell)
        angles = [controls[i].keys[cell[i]] for i in axes]
        for i, neutral in zip(axes, rest):
            local[i] = neutral
        v = pose(local)
        if white is not None and blink is not None and controls[blink].keys[cell[blink]] == 0:
            # 同侧拆分的眼睑、瞳孔和眼白在同一闭合线相遇，不各自缩到原框中。
            if role == 'eyelash':
                y = mesh.verts[:, 1].astype(float)
                keep = min(0.5, span * 0.10 / max(float(np.ptp(y)), 1e-8))
                v[:, 1] = (y - (y.max()+y.min())/2) * keep
            else:
                v[:, 1] -= (v[:, 1].max()+v[:, 1].min())/2
            v[:, 1] += seam
        return head_transform(v, ctx, ROLE_FOLLOW.get(role, 1.0), *angles)
    return evaluate


def rig(layers, canvas, edge, physics, stable=False):
    if stable:
        import stable_rig
    from autorig import autorig, emit
    from autorig.build import RigBuilder, ArtMeshSpec
    from autorig.physics import build_physics, physics_chains, HEAD_DRIVEN
    from autorig.rig import HEAD_ROLES, STANDARD_PARAMS

    w, h = canvas
    rb = RigBuilder(w, h)
    # 元数据保留像素尺寸，模型宽 1 单位。flag=0 的源关键形和 UV 均为 Y 向下。
    rb.canvas.pixels_per_unit = w
    rb.canvas.canvas_flag = 0
    meshes = [grid(l, canvas, edge) for l in layers]
    ctx = autorig._make_context([({'role': l.role}, m) for l, m in zip(layers, meshes)], w, h, w)
    params = {p[0]: rb.add_param(*p) for p in STANDARD_PARAMS}
    pairs = paired_whites(layers)
    chains = []
    has_body = any(l.role not in HEAD_ROLES for l in layers)
    for i, (l, mesh) in enumerate(zip(layers, meshes), 1):
        pid = None
        if physics and l.role in autorig.PHYSICS_ROLES and (l.role in HEAD_DRIVEN or has_body):
            pid = f'ParamSway{i:03}'
            params[pid] = rb.add_param(pid, -1, 1, 0, [-1., 0., 1.])
            chains.append((f'{l.role} {i}', pid, l.role, l.side))
        if stable:
            bound, pose = stable_rig.make_pose(l, mesh, ctx, params, pid, layers, canvas)
        else:
            bound, pose = autorig._plan_deformation(l.role, l.side, mesh, ctx, params, pid)
            if l.role in autorig.ROLE_PARAM:
                white = meshes[pairs[i-1]] if i-1 in pairs else (mesh if l.role == 'eye_white' else None)
                pose = local_feature(pose, [rb.params[j] for j in bound], l.role, ctx, mesh, white)
        part = rb.add_part(f'Part{i:03}_{l.role}')
        rb.add_mesh(ArtMeshSpec(name=f'Art{i:03}_{l.role}', mesh=mesh, part_index=part,
                                draw_order=i, texture_no=l.page, bound_params=bound,
                                deform=lambda cell, fn=pose: fn(cell) * (1, -1)))

    # 少层试样不声明不存在的眼、口等控制项，清单分组也只引用真实绑定。
    used = sorted({idx for m in rb.meshes for idx in m.bound_params})
    remap = {old: new for new, old in enumerate(used)}
    rb.params = [rb.params[i] for i in used]
    for m in rb.meshes:
        m.bound_params = [remap[i] for i in m.bound_params]
    moc = rb.build()
    if stable:
        stable_rig.attach_body(moc, layers, ctx, canvas)
    moc['art_mesh_src.drawable_flag'] = [4] * len(layers)  # 双面
    # 让 Core 原生裁剪独立虹膜和眼内高光，避免视线移出眼白；其余部件不猜蒙版。
    sources = []
    for index, white in pairs.items():
        if layers[index].role in ('eyeball', 'eye_light'):
            moc['art_mesh_src.mask_off'][index] = len(sources)
            moc['art_mesh_src.mask_len'][index] = 1
            sources.append(white)
    if sources:
        moc['mask_src.art_mesh_idx'] = sources
        moc.set_count('masks', len(sources))
    ids = [p.pid for p in rb.params]
    groups = [g for g in (emit.eye_blink_group(ids), emit.lipsync_group(ids)) if g['Ids']]
    ph = build_physics(physics_chains(chains)) if chains else None
    display = emit.cdi3(rb.params, rb.parts)
    # 外部 cdi3 默认把摆动归到 Body；纯头像没有这个分组。
    group_ids = {g['Id'] for g in display['ParameterGroups']}
    for param in display['Parameters']:
        if param['GroupId'] not in group_ids:
            param['GroupId'] = ''
    return moc.to_bytes(), display, groups, ph


def export(args):
    folder, repo = args.layers.resolve(), args.exporter.resolve()
    if not folder.is_dir():
        raise ValueError('LAYERS_DIR 必须是同画布透明 PNG 目录')
    if os.path.lexists(args.out):
        raise ValueError('--out 已存在，拒绝覆盖；请另选新目录')
    out = args.out.resolve()
    if out.is_relative_to(repo) or out.is_relative_to(folder):
        raise ValueError('--out 必须位于输入目录和外部仓库之外')
    name = args.name if args.name is not None else out.name
    if not re.fullmatch(r'[\w-][\w .-]*', name) or name.endswith((' ', '.')) or Path(name).is_reserved():
        raise ValueError('请用 --name 指定安全文件名，如 Base，不要包含路径')
    load_exporter(repo)
    from autorig.emit import model3

    layers, canvas = read_layers(folder, args.atlas_size or SIZES[-1])
    texture_boxes = {l.path:l.box for l in layers}
    if args.padding:
        pad=args.padding
        if not 0<=pad<=max(canvas):raise ValueError('画布留边取 0 到画布长边的整数')
        canvas=tuple(d+2*pad for d in canvas)
        for layer in layers:layer.box=tuple(v+pad for v in layer.box)
    edge, count = pack(layers, args.atlas_size)
    data, display, groups, ph = rig(layers, canvas, edge, not args.no_physics, stable=args.stable_rig)
    textures = [f'{name}.{edge}/texture_{n:02}.png' for n in range(count)]
    manifest = model3(name, textures, ph is not None, True, groups)

    # 排他创建；最后才写入口，未完成的目录不会被识别成模型。
    out.mkdir(parents=True, exist_ok=False)
    (out / f'{name}.{edge}').mkdir()
    for n, rel in enumerate(textures):
        atlas = Image.new('RGBA', (edge, edge))
        for layer in layers:
            if layer.page != n:
                continue
            with Image.open(layer.path, formats=['PNG']) as im:
                tile = im.crop(texture_boxes[layer.path]).convert('RGBA')
                if tile.size != layer.size:
                    tile = tile.resize(layer.size, Image.Resampling.LANCZOS)
                atlas.paste(tile, layer.xy)  # 不再次乘 alpha
        with (out / rel).open('xb') as fh:
            atlas.save(fh, 'PNG')
    with (out / f'{name}.moc3').open('xb') as fh:
        fh.write(data)
    for kind, obj in [('cdi3', display), ('physics3', ph), ('model3', manifest)]:
        if obj is not None:
            with (out / f'{name}.{kind}.json').open('x', encoding='utf-8') as fh:
                json.dump(obj, fh, ensure_ascii=False, indent=2, allow_nan=False)
    print(f"基础试绑，非成品：{len(layers)} 个网格，{len(display['Parameters'])} 个参数，{count} 张图集。")
    print(out / f'{name}.model3.json')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('layers', type=Path, metavar='LAYERS_DIR', help='文件名忽略大小写，字典序从底到顶')
    ap.add_argument('--exporter', default=Path(__file__).resolve().parent/'vendor/autorig', type=Path, metavar='EXTERNAL_REPO', help='默认用随包 MIT 导出模块；另指定时必须是可信的兼容仓库根目录')
    ap.add_argument('--out', required=True, type=Path, metavar='NEW_MODEL_DIR', help='不存在的模型目录')
    ap.add_argument('--name', help='运行文件名前缀，默认使用输出目录名')
    ap.add_argument('--atlas-size', type=int, choices=SIZES, help='指定图集边长；默认自动选择，可多页')
    ap.add_argument('--no-physics', action='store_true', help='不生成摆动参数和物理文件')
    ap.add_argument('--stable-rig', action='store_true', help='启用分层视差、颈领分离、身体携头的稳定试绑')
    ap.add_argument('--padding',type=int,default=0,help='每侧添加的透明边距，单位为原图像素；不缩放原图')
    args = ap.parse_args()
    try:
        export(args)
    except (OSError, ValueError, ImportError, Image.DecompressionBombError) as exc:
        ap.error(str(exc))


if __name__ == '__main__':
    main()
