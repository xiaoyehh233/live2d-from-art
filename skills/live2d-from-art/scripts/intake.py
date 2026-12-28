#!/usr/bin/env python3
"""Local, non-destructive art intake. No inferred masks or rig coordinates."""
import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from contextlib import contextmanager, suppress
from pathlib import Path
from statistics import median
from itertools import islice

try:
    import PIL
    from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
except ImportError:
    sys.exit("需要 Pillow：请先在当前 Python 环境安装 Pillow。")


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def parse_crop(text):
    try:
        x, y, r, b = map(int, text.split(','))
        if not (0 <= x < r and 0 <= y < b):
            raise ValueError
        return x, y, r, b
    except ValueError:
        raise argparse.ArgumentTypeError('裁框应为 x0,y0,x1,y1，非负整数，右下界不包含在内。') from None


def intersection(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    r, d = min(a[2], b[2]), min(a[3], b[3])
    return (x, y, r, d) if x < r and y < d else None


def select(size, crop):
    full = (0, 0, *size)
    if crop and intersection(full, crop) != crop:
        raise ValueError(f'裁框 {crop} 超出画布 {size}，不自动填边。')
    return crop or full


class Project:
    """Reserve a new directory; on failure remove only files we created."""
    def __init__(self, root):
        self.root = root
        self.created = []
        self.layers = []
        self.tiles = []
        self.skipped = []
        self.inputs = []
        self.warnings = []

    @contextmanager
    def create(self):
        if self.root.is_symlink() or self.root.exists():
            raise ValueError('--out 必须是不存在的新目录，已有项目不会被覆盖。')
        self.root.mkdir(parents=True, exist_ok=False)
        try:
            yield
        except BaseException:
            for p in reversed(self.created):
                with suppress(OSError):
                    p.unlink() if p.is_file() else p.rmdir()
            with suppress(OSError):
                self.root.rmdir()
            raise

    def write(self, name, obj):
        p = self.root / name
        with p.open('xb') as f:
            self.created.append(p)
            if isinstance(obj, Image.Image):
                obj.info.clear()  # never copy EXIF, GPS or free-form comments
                obj.save(f, format='PNG', compress_level=3)
            else:
                if not isinstance(obj, str):
                    obj = json.dumps(obj, ensure_ascii=False, indent=2) + '\n'
                f.write(obj.encode('utf-8'))
        return sha256(p)

    def record(self, path):
        self.inputs.append(dict(name=path.name, sha256=sha256(path)))
        return self.inputs[-1]

    def add_layer(self, name, im, origin):
        alpha = im.getchannel('A')
        box = alpha.getbbox()
        if not box or alpha.getextrema()[0] > 0:
            reason = '裁框内没有可见像素' if not box else '裁框内无完全透明像素'
            self.skipped.append(dict(origin=origin, reason=reason))
            return
        if not self.layers:
            folder = self.root / 'layers'
            folder.mkdir()
            self.created.append(folder)
        n = len(self.layers) + 1
        slug = re.sub(r'[^\w-]+', '_', unicodedata.normalize('NFKC', name)).strip('_-')[:56]
        slug = slug.removeprefix(f'{n:04d}_')
        filename = f'layers/{n:04d}_{slug or "part"}.png'
        checksum = self.write(filename, im)
        self.layers.append(dict(file=filename, origin=origin, sha256=checksum, alpha_bbox=box))
        tile = im.crop(box)
        tile.thumbnail((198, 164), Image.Resampling.LANCZOS)
        self.tiles.append(tile)


def raster(path, project, png_only=False):
    item = project.record(path)
    with Image.open(path, formats=['PNG'] if png_only else ['PNG', 'JPEG']) as im:
        if getattr(im, 'is_animated', False):
            raise ValueError('请先选定静止帧再导入。')
        item.update(format=im.format, raw_size=im.size, exif_orientation=im.getexif().get(274, 1))
        return ImageOps.exif_transpose(im).convert('RGBA')


def directory(path, crop, project):
    files = sorted((p for p in path.iterdir() if p.suffix.lower() == '.png' and p.is_file()),
                   key=lambda p: (p.name.casefold(), p.name))
    if not files:
        raise ValueError('目录顶层没有透明 PNG。')
    merged = None
    for p in files:
        if p.is_symlink():
            raise ValueError(f'请使用实际 PNG 文件，非符号链接：{p.name}')
        im = raster(p, project, png_only=True)
        if merged is None:
            rect = select(im.size, crop)
            merged = Image.new('RGBA', im.size)
        if im.size != merged.size:
            raise ValueError(f'{p.name} 画布 {im.size} 与 {merged.size} 不同；请按原偏移还原到同画布，不拉伸、不居中。')
        if im.getchannel('A').getextrema()[0] > 0:
            raise ValueError(f'{p.name} 不含完全透明像素；请先去底。')
        project.add_layer(p.stem, im.crop(rect), p.name)
        merged.alpha_composite(im)
    if not project.layers:
        raise ValueError('所选区域无可用图层。')
    project.warnings.append('按文件名忽略大小写、字典序从底到顶合成；核对层序与互斥表情。')
    return merged


def photoshop(path, crop, project):
    try:
        import psd_tools
        from psd_tools import PSDImage
        from psd_tools.constants import BlendMode
    except ImportError:
        raise ValueError('PSD 需要可选依赖 psd-tools；或另存为同画布透明 PNG 目录。') from None
    item = project.record(path)
    doc = PSDImage.open(path)
    rect = select(doc.size, crop)
    item.update(format='PSD', raw_size=doc.size, psd_tools=psd_tools.__version__)
    # Some saved previews have a baked-in matte even for transparent artwork.
    # Recompose only when every visible layer is an ordinary RGBA pixel layer.
    def plain(layer):
        return (layer.opacity == 255 and not layer.has_mask() and not layer.has_vector_mask()
                and not layer.has_effects() and not layer.has_clip_layers())

    visible = [layer for layer in doc if layer.is_visible()]
    simple = visible and all(layer.kind == 'pixel' and plain(layer) and not layer.clipping
                             and layer.blend_mode == BlendMode.NORMAL for layer in visible)
    item['composite'] = 'visible_pixel_layers' if simple else 'psd_composite'
    merged = Image.new('RGBA', doc.size) if simple else doc.composite().convert('RGBA')
    if merged.size != doc.size:
        raise ValueError('PSD 合成尺寸异常，请先导出同画布 PNG。')
    project.warnings.append('source 取 PSD 合成图；只交接能独立导出的可见分件。用原软件复核剪贴、蒙版、混合、隐藏差分和色彩。')

    def visit(group, prefix=''):
        for i, layer in enumerate(group, 1):
            origin = f'{prefix}{i}:{layer.name}'
            if not layer.is_visible():
                reason = '隐藏层或隐藏组'
            elif layer.clipping:
                reason = '剪贴层，不独立导出；复核基底合成'
            elif layer.blend_mode not in (BlendMode.NORMAL, BlendMode.PASS_THROUGH):
                reason = '依赖底图的混合模式'
            elif layer.is_group() and plain(layer):
                visit(layer, origin + '/')
                continue
            elif not layer.is_group() and layer.kind not in ('pixel', 'smartobject', 'type', 'shape'):
                reason = '非独立像素内容，请人工检查'
            else:
                bounds = intersection(layer.bbox, rect)
                patch = None
                left, top = layer.left, layer.top
                if plain(layer) and layer.kind == 'pixel' and (simple or bounds):
                    patch = layer.topil()
                    if simple and layer.width and layer.height:
                        if patch is None:
                            raise ValueError(f'PSD 无法读取像素：{origin}')
                        if intersection(layer.bbox, (0, 0, *doc.size)):
                            merged.alpha_composite(patch.convert('RGBA'), (left, top))
                elif bounds:
                    patch = layer.composite(viewport=bounds)
                    left, top = bounds[:2]
                if bounds and patch is not None:
                    out = Image.new('RGBA', (rect[2]-rect[0], rect[3]-rect[1]))
                    out.paste(patch.convert('RGBA'), (left-rect[0], top-rect[1]))
                    project.add_layer(layer.name, out, origin)
                    continue
                reason = '空层或在裁框外' if not bounds else '无可导出像素'
            project.skipped.append(dict(origin=origin, reason=reason))
    visit(doc)
    return merged


def envelope(im):
    """Evidence for planning only. Never edit or threshold source pixels."""
    a = im.getchannel('A')
    box = a.getbbox()
    if not box:
        raise ValueError('选区完全透明，请检查裁框和图层可见性。')
    if a.getextrema()[0] == 0:
        return box, 'alpha', '非零 Alpha 外接框（含特效、投影和游离像素）', a
    probe = im.convert('RGB')
    probe.thumbnail((900, 900))
    w, h = probe.size
    border = [probe.getpixel((x, y)) for x in range(w) for y in (0, h-1)]
    border += [probe.getpixel((x, y)) for y in range(h) for x in (0, w-1)]
    bg = tuple(int(median(c)) for c in zip(*border))
    distances = sorted(max(abs(c-b) for c, b in zip(px, bg)) for px in border)
    noise = distances[int(len(distances)*.90)]
    if noise <= 24:
        r, g, b = ImageChops.difference(probe, Image.new('RGB', probe.size, bg)).split()
        mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > max(18, noise+8) else 0)
        if guess := mask.getbbox():
            sx, sy = im.width/w, im.height/h
            return (math.floor(guess[0]*sx), math.floor(guess[1]*sy),
                    min(im.width, math.ceil(guess[2]*sx)), min(im.height, math.ceil(guess[3]*sy))), 'estimate', '边缘底色差估计，可能漏掉浅色、包含背景或文字；未抠图', mask
    return box, 'canvas', '无法可靠估计前景，仅用完整画布', None


NAVY, INK, TEAL = '#14283d', '#213c56', '#007368'


def label(draw, pos, text, size=15, color=INK, anchor='la'):
    draw.text(pos, text, font=ImageFont.load_default(size=size), fill=color, anchor=anchor)


def panel(page, im, rect, backdrop='grid', mark=None, axes=False):
    x, y, w, h = rect
    d = ImageDraw.Draw(page)
    if backdrop == 'grid':
        for row in range(0, h, 14):
            for col in range(0, w, 14):
                color = ('#f4f6f9', '#dce3ec')[(row//14 + col//14) % 2]
                d.rectangle((x+col, y+row, x+min(w, col+14)-1, y+min(h, row+14)-1), fill=color)
    else:
        d.rectangle((x, y, x+w-1, y+h-1), fill=backdrop)
    scale = min(w/im.width, h/im.height)
    size = max(1, round(im.width*scale)), max(1, round(im.height*scale))
    thumb = im.resize(size, Image.Resampling.LANCZOS)
    left, top = x+(w-size[0])//2, y+(h-size[1])//2
    page.paste(thumb, (left, top), thumb)
    if mark:
        x0, y0, x1, y1 = mark
        mapped = (left+int(x0*size[0]/im.width), top+int(y0*size[1]/im.height),
                  left+math.ceil(x1*size[0]/im.width)-1, top+math.ceil(y1*size[1]/im.height)-1)
        d.rectangle(mapped, outline='#dd5623' if axes else '#009d84', width=3)
    if axes:
        # These ticks refer to post-crop pixels, not the scaled contact sheet.
        for i in range(5):
            xx = left+round(i*(size[0]-1)/4)
            yy = top+round(i*(size[1]-1)/4)
            if i in (0, 4) or size[0] > 155:
                label(d, (xx, y+h+9), str(round(i*im.width/4)), 12, anchor='ma')
            if i in (0, 4) or size[1] > 100:
                label(d, (x-6, yy), str(round(i*im.height/4)), 12, anchor='rm')
            if 0 < i < 4:
                for pt in range(top, top+size[1], 8):
                    d.point((xx, pt), fill=TEAL)
                for pt in range(left, left+size[0], 8):
                    d.point((pt, yy), fill=TEAL)


def sheets(project, original, source, crop, box, method):
    pages = []
    total = len(project.layers)
    for start in range(0, max(1, total), 30):
        count = min(30, total-start)
        offset = 690 if not start else 112
        page = Image.new('RGB', (1440, offset+math.ceil(count/6)*235+22), '#eef2f6')
        d = ImageDraw.Draw(page)
        d.rectangle((0, 0, 1440, 81), fill=NAVY)
        label(d, (34, 22), 'ART INTAKE   /   CONTACT SHEET', 29, 'white')
        label(d, (1402, 30), f'{source.width} x {source.height} px    /    RGBA    /    {total} PARTS    /    {len(pages)+1:02d}', 18, '#85e6d1', 'ra')
        if not start:
            label(d, (32, 106), '01    INPUT  /  SELECTION', 18, TEAL)
            label(d, (496, 106), '02    SOURCE  /  ALPHA CHECK', 18, TEAL)
            label(d, (966, 106), '03    REVIEW  /  PIXEL RULER', 18, TEAL)
            panel(page, original, (32, 146, 444, 456), '#263548', crop)
            panel(page, source, (496, 146, 444, 456))
            panel(page, source, (1010, 146, 382, 456), '#28364b', box, axes=True)
            label(d, (32, 625), f'{original.width} x {original.height}   /   crop {crop}', 16)
            label(d, (496, 625), 'Original pixels in source.png   /   scaled preview here', 16)
            label(d, (966, 635), f'{method.upper()} BOUNDS    /    not a segmentation', 15)
            label(d, (32, 658), 'BOTTOM TO TOP    /    Individual parts fit to tile, not to scale' if total else 'NO PARTS EXPORTED    /    Prepare real layers before building.', 15, TEAL)
        for i in range(count):
            layer = project.layers[start+i]
            x, y = 32+(i % 6)*232, offset+(i//6)*235
            panel(page, project.tiles[start+i], (x, y, 214, 170))
            stem = Path(layer['file']).stem.encode('ascii', 'ignore').decode().strip('_-')
            label(d, (x, y+180), stem[:22], 15)
            label(d, (x, y+202), str(layer['alpha_bbox']), 13, TEAL)
        file = 'contact_sheet.png' if not start else f'contact_sheet_{len(pages)+1:02d}.png'
        project.write(file, page)
        pages.append(file)
    return pages


# Name matches only propose review tasks. They never drive cropping or assignment.
TASKS = [
    ('头脸 / 颈', r'face|head|chin|neck|skin|脸|顔|面部|下巴|颈|脖',
     '脸底、颈、左右耳根分开。移走刘海和五官，补额头、太阳穴与下颌后的颈线；斜转头检查下巴到衣领。'),
    ('眉眼', r'eye|brow|lash|iris|pupil|sclera|blink|lid|眼|瞳|睫|眉',
     '按画面左右分眉、眼白、虹膜、睫线、闭眼差分。眼白补至上下睑后，虹膜画全并裁入眼白；单眼闭合与斜视查漏色。'),
    ('口鼻', r'mouth|lip|tongue|teeth|nose|口腔|嘴|唇|舌|牙|鼻',
     '分闭口线、上下唇、口腔、牙舌；擦净脸底残线，补口角后肤色与张口内壁。对比闭嘴、最大开口、微笑。'),
    ('发束 / 耳', r'hair|bang|fringe|braid|curl|lock|ear|发|髪|辫|耳',
     '按遮挡分后发、侧发、前发及独立耳件。沿发流补根部与后脑；拨开侧发核对耳根、脸边、颈肩，急停查接缝。'),
    ('躯干 / 衣装', r'body|torso|cloth|coat|shirt|dress|skirt|collar|pants|shorts|躯|身|衣|领|裙|腰|裤',
     '按实际取景拆躯干、领口、衣摆。补袖下胸背、领后颈部和腰线；呼吸与左右倾身查断纹、双描边。'),
    ('四肢', r'arm|hand|leg|foot|sleeve|shoe|手|袖|臂|腿|足|脚|鞋',
     '只拆画内需要运动的关节。补肩袖、腕口、膝踝的转动扇区；抬手或屈腿查露底。'),
    ('角色特征 / 道具', r'tail|wing|horn|hat|bow|bell|acc|prop|ribbon|watch|instrument|尾|翼|角|帽|结|饰|铃|道具|乐器',
     '逐项标记不对称饰件、动物特征、手持物及固定端；移开后补其下材质，区分穿过身体前后的段，摆至两端复核。'),
]


def anchors(size, box, method, crop):
    names = ['head_pivot', 'chin', 'nose_tip', 'mouth_left', 'mouth_right', 'upper_lip',
             'lower_lip', 'neck_base', 'torso_pivot', 'waist']
    for side in ('left', 'right'):
        names.extend(side+'_'+part for part in ('brow', 'eye_inner', 'eye_outer', 'upper_lid',
                                              'lower_lid', 'iris_center', 'ear_root', 'shoulder'))
    return dict(status='needs_manual_calibration', image='source.png', size_px=size,
                coordinates='左上原点，向右 +x、向下 +y；左右按画面。点填 [x,y]，未量或不可见留 null。',
                original_offset_px=crop[:2], review_only=dict(method=method, envelope_xyxy=box),
                character_box_xyxy=None, face_box_xyxy=None, points_px=dict.fromkeys(names),
                custom_pivots_px={}, notes='请增删角色特有的发根、挂点、尾根等；不要从外接框推算五官。')


def outline_review(mask, size):
    if mask is None:
        return ['## 轮廓待量', '', '底色变化大。先人工描出外轮廓，标出与背景同色的衣物、半透明发梢、线稿孔洞。']
    rows = ['## 轮廓复核 · 由上到下', '', '按观察范围等高分带，记录非空横向跨度，供逐带对照原图。跨度包含内部空隙，不是切线或部位。', '',
            '| 裁后 y 范围 | 对照 x 范围 | 宽度 |', '|---|---|---:|']
    sx, sy = size[0]/mask.width, size[1]/mask.height
    _, top, _, bottom = mask.getbbox()
    count = min(bottom-top, 5)
    for i in range(count):
        y0 = top + (bottom-top)*i//count
        y1 = top + (bottom-top)*(i+1)//count
        span = mask.crop((0, y0, mask.width, y1)).getbbox()
        yrange = f'[{math.floor(y0*sy)}, {min(size[1], math.ceil(y1*sy))})'
        if span:
            lo, hi = math.floor(span[0]*sx), min(size[0], math.ceil(span[2]*sx))
            rows.append(f'| {yrange} | [{lo}, {hi}) | {hi-lo} px |')
        else:
            rows.append(f'| {yrange} | 未检出，人工确认断开件 | — |')
    rows.extend(['', '从最宽处检查外伸的发束、袖口或道具是否独立运动；窄处检查转动后会露出的连接面。左右轮廓不同的部分分别描，不镜像代替。'])
    return rows


def plan(project, size, rect, box, note, mask):
    x, y, r, b = box
    w, h = r-x, b-y
    margins = (x, y, size[0]-r, size[1]-b)
    dx, dy = math.ceil(w*.03), math.ceil(h*.02)
    rows = ['# 拆件与遮挡补绘工单 · 待人工校准', '', '![选区与拆件](contact_sheet.png)', '',
            f'- 原图选区 `{rect}` → `source.png`：{size[0]} × {size[1]} px，未缩放。坐标均为裁后像素，右下界不含。',
            f'- 观察范围 `{box}`，宽 {w}、高 {h}；{note}。这不是角色分割或五官定位。',
            f'- 左、上、右、下余量 `{margins}` px。先排查被截的发梢、饰物、指尖和脚部。',
            f'- 实际交接 {len(project.layers)} 层，跳过 {len(project.skipped)} 项（见 `manifest.json`）。',
            *['- **复核：** '+msg for msg in project.warnings], '', '## 操作顺序', '',
            '1. 对照原画确认单人、姿态和取景。多视图未选单幅时停止，用 `--crop` 在新目录重做。核对眼口中性态、左右不对称及前后关系。',
            '2. 在原尺寸 `source.png` 上量 `anchors.json`。先定角色框、脸框、颈根，再量双眼及嘴角；不适用项留空。',
            '3. '+('按下方编号逐层对齐、检查误分组与缺层，不要重复拆已有独立部件。' if project.layers else '没有可交接的独立分件；人工勾轮廓、去底、绘制真实透明层。禁止将整图复制、矩形裁切或按比例蒙版冒充拆件。'),
            '4. 逐层做“隐藏前件 → 看后件 → 补完整轮廓与颜色 → 恢复前件”检查。补绘量按最大相对位移加抗锯齿余量，不按固定像素扩边。',
            f'5. 初检示例（不是拟合结果）：按观察宽 3%、高 2%，前件水平 ±{dx}、垂直 ±{dy} px 试移，检查四角。实际行程以动作测试为准。',
            '', *outline_review(mask, size), '', '## 按角色取舍 · 无此部位则跳过', '', '编号只按名称检索，可能误匹配；空白不代表缺件。']
    if min(margins[0], margins[2]) < dx or min(margins[1], margins[3]) < dy:
        rows.insert(rows.index('## 操作顺序'), '**边界预警：** 至少一侧余量小于试移量。先复核选区，勿直接外推被截内容。\n')
    found = set()
    for title, pattern, todo in TASKS:
        ids = [i for i, layer in enumerate(project.layers, 1) if re.search(pattern, Path(layer['file']).stem, re.I)]
        found.update(ids)
        hint = ' · 候选层 '+', '.join(map(str, ids)) if ids else ''
        rows.append(f'\n- [ ] **{title}**{hint}：{todo}')
    if project.layers:
        rows += ['', '## 实层核对表（底 → 顶）', '', '前件候选仅按层序及非零 Alpha 外接框相交筛选，列最近三层；不能证明发生遮挡。逐项隐藏核验。', '',
                 '| # | 文件 | 实测 Alpha 框 | 上方相交候选 |', '|---:|---|---|---|']
        for i, layer in enumerate(project.layers, 1):
            candidates = (str(j+1) for j in range(i, len(project.layers))
                          if intersection(layer['alpha_bbox'], project.layers[j]['alpha_bbox']))
            hint = ' · 人工定角色' if i not in found else ''
            rows.append(f"| {i} | `{layer['file']}`{hint} | `{layer['alpha_bbox']}` | {', '.join(islice(candidates, 3)) or '—'} |")
    rows += ['', '## 交接前', '', '- [ ] 同画布 RGBA，按层序叠回，对照原画查偏移、白边、重复五官和遗漏饰件。',
             '- [ ] 黑、白、棋盘底各验一次，做转头、眨眼、张口、摆发后再回正；确认隐藏差分不会同时显示。',
             '- [ ] 只有复核过的真实透明分件交给 builder。保留本次原始输出，后续修改另存。', '']
    return '\n'.join(rows)


def run(path, out, crop):
    if not path.exists():
        raise ValueError('输入不存在。')
    if path.is_dir() and path.resolve() in out.resolve().parents:
        raise ValueError('请把新项目放在输入目录之外。')
    project = Project(out)
    with project.create():
        if path.is_dir():
            kind, original = 'png_directory', directory(path, crop, project)
        elif path.suffix.lower() == '.psd':
            kind, original = 'psd', photoshop(path, crop, project)
        else:
            kind, original = 'raster', raster(path, project)
        rect = select(original.size, crop)
        source = original.crop(rect) if crop else original
        box, method, note, mask = envelope(source)
        if method != 'alpha':
            project.warnings.append('选图未见完全透明背景。保留原底色，须人工确认去底与白色服饰边界。')
        if not crop:
            project.warnings.append('未指定裁框，按整幅导入；若为多视图，须先人工选定单幅再继续。')
        source_hash = project.write('source.png', source)
        pages = sheets(project, original, source, rect, box, method)
        project.write('anchors.json', anchors(source.size, box, method, rect))
        project.write('plan.md', plan(project, source.size, rect, box, note, mask))
        project.write('manifest.json', dict(schema_version=1, kind=kind, pillow=PIL.__version__,
                      script_sha256=sha256(Path(__file__)), inputs=project.inputs,
                      oriented_size=original.size, crop_xyxy=rect, explicit_crop=bool(crop),
                      source=dict(file='source.png', size=source.size, mode='RGBA', sha256=source_hash),
                      review_only=dict(method=method, envelope_xyxy=box, note=note),
                      contact_sheets=pages, order='bottom_to_top', layers=project.layers,
                      skipped=project.skipped, warnings=project.warnings, status='needs_manual_review'))
    print(f'{out} | {source.width} x {source.height} RGBA | {len(project.layers)} layers | {len(project.skipped)} skipped')
    for warning in project.warnings:
        print('注意：', warning)


def main():
    parser = argparse.ArgumentParser(description='立绘入场：建新项目、查看原像素与真实分件，不自动分割。')
    parser.add_argument('input', type=Path, metavar='INPUT', help='PNG/JPG、PSD 或同画布透明 PNG 目录')
    parser.add_argument('--out', required=True, type=Path, metavar='NEW_PROJECT')
    parser.add_argument('--crop', type=parse_crop, metavar='x0,y0,x1,y1', help='按显示方向取单幅，右下界不含')
    args = parser.parse_args()
    try:
        run(args.input, args.out, args.crop)
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
