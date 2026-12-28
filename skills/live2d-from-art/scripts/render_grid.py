"""用本地 Cubism Core 和 OpenGL 生成固定机位的静态九向对照 PNG。"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
try:
    import moderngl as gl
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
except ImportError as exc:
    sys.exit(f'请安装 Pillow、numpy、moderngl：{exc}')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def local(path):
    text = str(path).replace('\\', '/')
    check(not text.startswith('//') and '://' not in text, '请使用本地路径，不接受 URL 或 UNC')
    return Path(path).resolve(strict=True)


def asset(root, ref, suffix):
    check(isinstance(ref, str) and ref.lower().endswith(suffix), f'需要模型内的 {suffix} 文件')
    ref = ref.replace('\\', '/')
    check(not PureWindowsPath(ref).anchor and ':' not in ref and '..' not in ref.split('/'),
          '模型资源只能使用目录内的相对路径')
    path = root
    for part in Path(ref).parts:
        path /= part
        check(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(),
              '资源路径不能经过符号链接或目录联接')
    resolved = local(path)
    check(resolved.is_relative_to(root) and resolved.is_file(), '资源越过模型目录或不是普通文件')
    return resolved


def inputs(args):
    root = local(args.model)
    check(root.is_dir(), 'MODEL_DIR 应为模型目录')
    check(args.out.suffix.lower() == '.png' and ':' not in args.out.name and not os.path.lexists(args.out),
          '--out 须为尚不存在的 PNG')
    out = local(args.out.parent) / args.out.name
    check(not out.is_relative_to(root), '输出须位于模型目录外')
    core = local(args.core)
    check(core.is_file() and core.suffix.lower() in ('.js', '.cjs') and not core.is_relative_to(root)
          and not args.core.absolute().is_relative_to(root), '--core 须为模型包外自备的可信 .js 或 .cjs')
    entries = [p for p in root.iterdir() if p.name.lower().endswith('.model3.json')]
    check(len(entries) == 1, '模型目录顶层应有且仅有一个 .model3.json')
    entry = asset(root, entries[0].name, '.model3.json')
    check(entry.stat().st_size <= 8*1024**2, '模型清单大于 8 MiB')
    doc = json.loads(entry.read_text(encoding='utf-8-sig'))
    check(isinstance(doc, dict) and doc.get('Version') == 3, '仅支持 Version 3 模型清单')
    refs = doc.get('FileReferences')
    check(isinstance(refs, dict), '缺少 FileReferences')
    moc = asset(root, refs.get('Moc'), '.moc3')
    check(moc.stat().st_size <= 256*1024**2, 'moc3 文件大于 256 MiB')
    textures = refs.get('Textures')
    check(isinstance(textures, list) and 1 <= len(textures) <= 64, '需要 1～64 张 PNG 图集')
    paths = [asset(root, ref, '.png') for ref in textures]
    node = shutil.which('node')
    check(node and not local(node).is_relative_to(root), '请将可信的 Node.js 18+ 放入 PATH（不能来自模型包）')
    return out, core, moc, paths, local(node)


def sample(args, node, core, moc, pages):
    fixed = {}
    for item in args.set:
        key, sep, value = item.partition('=')
        check(key and sep and key not in fixed, '--set 必须是非重复的 参数ID=数值')
        fixed[key] = float(value)
        check(math.isfinite(fixed[key]), '--set 必须给出有限数值')
    config = dict(core=str(core), moc=str(moc), numTextures=pages, x=args.x_id, y=args.y_id,
                  amount=args.amount, fixed=fixed)
    worker = Path(__file__).resolve().with_name('grid_core.cjs')
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('NODE_')}
    result = subprocess.run([str(node), str(worker)], cwd=worker.parent, env=env, timeout=90,
                            input=json.dumps(config).encode(), capture_output=True, check=False)
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip()[-600:]
        raise ValueError(f'Core 采样失败：{detail or result.returncode}')
    data = memoryview(result.stdout)
    length = int.from_bytes(data[:4], 'little')
    check(0 < length < len(data)-4, 'Core 输出异常，请使用兼容的内嵌 Wasm 版本')
    meta = json.loads(bytes(data[4:4+length]))
    pos = 4 + length

    def take(size):
        nonlocal pos
        chunk = data[pos:pos+size]
        pos += size
        return chunk

    # One static UV/index buffer, then per-pose vertices and opacity/multiply/screen values.
    n, items = meta['vertices'], meta['items']
    meta['uv'] = take(8*n)
    meta['triangles'] = take(4*meta['indices'])
    for pose in meta['frames']:
        pose['xy'] = take(8*n)
        pose['colors'] = np.frombuffer(take(28*len(items)), dtype='<f4').reshape(-1, 7)
    check(pos == len(data) and len(meta['frames']) == 9, 'Core 采样数据不完整')
    return meta


VERTEX = '''#version 330
in vec2 xy;
in vec2 uv;
uniform vec4 camera;
out vec2 tc;
void main() {
    gl_Position = vec4((xy-camera.xy)*camera.zw, 0.0, 1.0);
    tc = vec2(uv.x, 1.0-uv.y);
}
'''

FRAGMENT = '''#version 330
in vec2 tc;
uniform sampler2D page, coverage;
uniform int mode;
uniform float opacity;
uniform vec3 mult, screen;
out vec4 color;
void main() {
    vec4 ink = texture(page, tc);
    if (mode < 0) { color = vec4(ink.a); return; }
    float gain = opacity;
    if (mode != 0) {
        float a = texelFetch(coverage, ivec2(gl_FragCoord.xy), 0).r;
        gain *= (mode == 1) ? a : 1.0-a;
    }
    ink.rgb = mix(ink.rgb * mult, vec3(ink.a), screen);
    color = ink * gain;
}
'''

BLENDS = [
    (gl.ONE, gl.ONE_MINUS_SRC_ALPHA),
    (gl.ONE, gl.ONE, gl.ZERO, gl.ONE),
    (gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA, gl.ZERO, gl.ONE),
]


def upload(ctx, paths):
    pages = []
    pixels = 0
    limit = min(ctx.info['GL_MAX_TEXTURE_SIZE'], 8192)
    for path in paths:
        with Image.open(path, formats=['PNG']) as im:
            pixels += im.width*im.height
            check(not im.is_animated and max(im.size) <= limit and pixels <= 128*1024**2,
                  f'仅支持静态 PNG，单边 ≤ {limit}，总像素 ≤ 128 Mi')
            # Premultiply before bilinear filtering so transparent RGB cannot bleed into edges.
            rgba = im.convert('RGBA').convert('RGBa')
            tex = ctx.texture(im.size, 4, rgba.tobytes())
            tex.repeat_x = tex.repeat_y = False
            tex.build_mipmaps()
            pages.append(tex)
    return pages


class Renderer:
    def __init__(self, ctx, data, paths, box, size, background):
        self.ctx = ctx
        ctx.enable(gl.BLEND)
        ctx.front_face = 'ccw'
        ctx.cull_face = 'back'
        self.items = data['items']
        self.pages = upload(ctx, paths)
        self.size = size
        self.background = background
        self.fbo = ctx.framebuffer([ctx.texture(size, 4)])
        self.coverage = ctx.texture(size, 1)
        self.mask_fbo = ctx.framebuffer([self.coverage])
        self.shader = shader = ctx.program(vertex_shader=VERTEX, fragment_shader=FRAGMENT)
        shader['page'] = 0
        shader['coverage'] = 1
        _, _, ox, oy, ppu = data['canvas']
        left, top, right, bottom = box
        shader['camera'] = (((left+right)/2-ox)/ppu, (oy-(top+bottom)/2)/ppu,
                            2*ppu/(right-left), 2*ppu/(bottom-top))
        self.xy = ctx.buffer(reserve=len(data['uv']), dynamic=True)
        self.vao = ctx.vertex_array(shader, [(self.xy, '2f', 'xy'), (ctx.buffer(data['uv']), '2f', 'uv')],
                                    ctx.buffer(data['triangles']), index_element_size=4)

    def draw(self, index, mode, colors):
        item = self.items[index]
        if not item['length']:
            return
        flags = item['flags']
        if flags & 4:
            self.ctx.disable(gl.CULL_FACE)
        else:
            self.ctx.enable(gl.CULL_FACE)
        self.ctx.blend_func = BLENDS[0 if mode < 0 else flags & 3]
        self.pages[item['tex']].use(0)
        self.shader['mode'] = mode
        if mode >= 0:
            c = colors[index].tolist()
            self.shader['opacity'] = c[0]
            self.shader['mult'] = tuple(c[1:4])
            self.shader['screen'] = tuple(c[4:7])
        self.vao.render(gl.TRIANGLES, vertices=item['length'], first=item['offset'])

    def frame(self, pose):
        self.xy.write(pose['xy'])
        self.fbo.use()
        self.fbo.clear(*self.background, 1.0)
        self.coverage.use(1)
        cached = None
        for i in pose['sorted']:
            if pose['colors'][i, 0] <= 0:
                continue
            item = self.items[i]
            masks = item['masks']
            if masks and cached != masks:
                # The mask pass uses source texture alpha, not visible-pass opacity. Union multiple
                # sources via src-over; do not sample the render target while writing to it.
                self.pages[0].use(1)
                self.mask_fbo.use()
                self.mask_fbo.clear()
                for source in masks:
                    self.draw(source, -1, pose['colors'])
                self.fbo.use()
                self.coverage.use(1)
                cached = masks
            mode = (2 if item['flags'] & 8 else 1) if masks else 0
            self.draw(i, mode, pose['colors'])
        raw = self.fbo.read(components=3, alignment=1)
        check(self.ctx.error == 'GL_NO_ERROR', 'OpenGL 绘制失败，请检查驱动、显存或缩小 --size')
        return Image.frombytes('RGB', self.size, raw, 'raw', 'RGB', 0, -1)


def compose(args, data, paths):
    cw, ch = data['canvas'][:2]
    box = args.crop or (0, 0, cw, ch)
    w, h = box[2]-box[0], box[3]-box[1]
    check(w > 0 and h > 0 and all(abs(v) <= 10**7 for v in box),
          '--crop 应为左,上,右,下（右下界不含，坐标绝对值不超过一千万）')
    scale = args.size / max(w, h)
    tile = round(w*scale), round(h*scale)
    check(min(tile) >= 64, '短边不足 64 像素，请调整 --crop 或 --size')
    size = tuple(d*args.ssaa for d in tile)
    bg = tuple(v/255 for v in bytes.fromhex(args.bg.lstrip('#')))
    gap = 0 if args.plain else max(6, round(min(tile)*0.022))
    pt = min(26, max(11, round(min(tile)*0.036)))
    caption = 0 if args.plain else 2*pt
    dx, dy = tile[0]+gap, tile[1]+gap+caption
    sheet = Image.new('RGB', (dx*3+gap, dy*3+gap), 'white')
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=pt) if caption else None
    try:
        ctx = gl.create_standalone_context(require=330)
    except Exception as exc:
        raise ValueError(f'需要支持 OpenGL 3.3 的本机驱动与独立上下文：{exc}') from exc
    try:
        renderer = Renderer(ctx, data, paths, box, size, bg)
        for i, pose in enumerate(data['frames']):
            x, y = gap + (i%3)*dx, gap + (i//3)*dy
            view = renderer.frame(pose)
            if size != tile:
                view = view.resize(tile, Image.Resampling.LANCZOS)
            sheet.paste(view, (x, y))
            if caption:
                label = f"X {pose['yaw']:+.4g}     Y {pose['pitch']:+.4g}"
                width = draw.textlength(label, font=font)
                fitted = font if width <= tile[0] else ImageFont.load_default(size=max(1, int(pt*tile[0]/width)))
                draw.text((x+tile[0]/2, y+tile[1]+caption/2), label, font=fitted, anchor='mm', fill='#374557')
    finally:
        ctx.release()
    return sheet


def crop_box(s):
    if not re.fullmatch(r'-?\d+(,-?\d+){3}', s):
        raise argparse.ArgumentTypeError('示例：--crop 0,0,600,600（画布像素）')
    return tuple(map(int, s.split(',')))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('model', type=Path, metavar='MODEL_DIR')
    ap.add_argument('--core', type=Path, required=True, metavar='TRUSTED_CORE_JS', help='仅限自备、可信的包外 Core JS，会执行')
    ap.add_argument('--out', type=Path, required=True, metavar='NEW_IMAGE.png')
    ap.add_argument('--crop', type=crop_box, metavar='L,T,R,B', help='固定取景框，左上原点，默认整画布')
    ap.add_argument('--size', type=int, default=640, help='单格长边，默认 640 px')
    ap.add_argument('--ssaa', type=int, choices=(1, 2, 3), default=2, help='超采样倍率，默认 2')
    ap.add_argument('--bg', default='EDF1F5', help='六位 RGB 背景色')
    ap.add_argument('--plain', action='store_true', help='无标签和边距，直接拼接')
    ap.add_argument('--amount', type=float, default=1.0, help='从默认值向两端采样的比例，0 < 值 ≤ 1')
    ap.add_argument('--x-id', default='ParamAngleX')
    ap.add_argument('--y-id', default='ParamAngleY')
    ap.add_argument('--set', action='append', default=[], metavar='ID=VALUE', help='固定非头部 XY 参数，可重复')
    args = ap.parse_args()
    try:
        check(128 <= args.size <= 2048 and args.size*args.ssaa <= 4096, '单格长边需为 128～2048，乘超采样后 ≤ 4096')
        check(0 < args.amount <= 1, '--amount 需大于 0 且不超过 1')
        check(re.fullmatch(r'#?[0-9a-fA-F]{6}', args.bg), '--bg 需要六位 RGB 十六进制色值')
        out, core, moc, paths, node = inputs(args)
        data = sample(args, node, core, moc, len(paths))
        sheet = compose(args, data, paths)
        png = io.BytesIO()
        sheet.save(png, 'PNG')
        with out.open('xb') as dest:
            dest.write(png.getbuffer())
        clipped = sum(bool(item['masks']) for item in data['items'])
        w, h = data['canvas'][:2]
        print(f"Core 0x{data['version']} | 画布 {w}×{h} | {len(paths)} 纹理 | {len(data['items'])} 网格（{clipped} 个带蒙版）")
        print(f'固定机位九向，静态无物理 | {sheet.width}×{sheet.height} | {out}')
    except (OSError, ValueError, gl.Error, subprocess.TimeoutExpired, Image.DecompressionBombError) as exc:
        ap.error(str(exc))


if __name__ == '__main__':
    main()
