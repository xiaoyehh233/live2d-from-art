"""Optional PNG rig planner. Use make_pose AND attach_body; see references/stable.md.

No file I/O or exporter discovery. Import after the caller selects its trusted exporter.
All analytic poses use model coordinates (Y up); the bridge flips Y exactly once.
"""
from itertools import product
from math import cos, sin, radians, prod

import numpy as np
from autorig import autorig as rig


_HEAD = ('ParamAngleX', 'ParamAngleY', 'ParamAngleZ')
_BODY = ('ParamBodyAngleX', 'ParamBodyAngleZ', 'ParamBreath')
_KEYS = {pid: tuple(keys) for pid, _, _, _, keys in rig.STANDARD_PARAMS}
_EYE = {'eye_white', 'eyelid', 'eyelash', 'eyeball', 'eye_light', 'eye_shadow'}
_MOUTH = {'mouth', 'mouth_inner'}


def _is_head(layer):
    return layer.role in rig.HEAD_ROLES and layer.role not in {'neck', 'collar', 'shoulder'}


def _box(layer, canvas):
    w, h = canvas
    x0, y0, x1, y1 = layer.box
    return x0/w-.5, (h/2-y1)/w, x1/w-.5, (h/2-y0)/w


def _skull(layers, canvas, ctx):
    # The generic context can include a long neck. Prefer the actual face bounds.
    boxes = [_box(l, canvas) for l in layers if l.role == 'face']
    if not boxes:
        return np.asarray(ctx.head_pivot, dtype=float), max(ctx.head_radius, ctx.unit)
    x0, y0, x1, y1 = max(boxes, key=lambda b: (b[2]-b[0])*(b[3]-b[1]))
    pivot = np.array([(x0+x1)/2, y0 + .12*(y1-y0)])
    return pivot, .5*max(x1-x0, y1-y0)


def _rotate(v, center, degrees):
    if not degrees:
        return v
    t = radians(degrees)
    c, s = cos(t), sin(t)
    return (v-center) @ np.array([[c, s], [-s, c]]) + center


def _carry(v, ctx, radius, x, z, breath):
    # One affine shoulder frame for the upper torso and the entire head subtree.
    # In the model's Y-up space positive 2D rotation sends the crown left.
    # Bank toward screen-right for positive Z so the two torso axes agree.
    q = _rotate(v, ctx.body_pivot, -.36*z)
    return q + (radius*.085*x/10, radius*.022*breath)


def _look(v, role, pivot, radius, ax, ay, az):
    """Layered parallax, then a common roll. Never clamp individual ear vertices."""
    yaw, pitch = ax/30, ay/30
    if yaw or pitch:
        if role == 'face':
            # Shorter travel at the silhouette; keep the jaw near the neck.
            u = (v[:, 0]-pivot[0])/radius
            edge = np.minimum(u*u, 1.)
            rise = np.clip((v[:, 1]-pivot[1])/radius+.45, .3, 1.)
            v[:, 0] += radius*yaw*(.18-.105*edge)*rise
            v[:, 1] += radius*(pitch*(.115-.045*edge)*rise-.012*yaw*yaw)
        else:
            if role in _EYE or role in _MOUTH or role in {'blush', 'eyebrow', 'nose'}:
                depth = .275 if role == 'nose' else .225 if role in _MOUTH else .205
                # An affine socket frame keeps the iris, glint and lid together.
                v[:, 0] -= .055*yaw*yaw*(v[:, 0]-pivot[0])
                v[:, 1] += .016*yaw*pitch*(v[:, 0]-pivot[0])
            elif role in {'ear', 'horn'}:
                depth = .072
            elif role in {'hair_back', 'hair_side'}:
                depth = .055
            else:
                depth = .135
            v += (radius*depth*yaw, radius*(.65*depth*pitch-.012*yaw*yaw))
    return _rotate(v, pivot, .60*az)


def _features(role, right):
    side = 'R' if right else 'L'
    if role in _EYE:
        ids = [f'ParamEye{side}Open']
        if role in {'eyeball', 'eye_light'}:
            ids += ['ParamEyeBallX', 'ParamEyeBallY']
        elif role in {'eyelash', 'eyelid'}:
            ids.append('ParamEyeSmile')
        return ids
    if role in _MOUTH:
        return ['ParamMouthOpenY', 'ParamMouthForm', 'ParamMouthX']
    if role == 'eyebrow':
        return [f'ParamBrow{side}Y', f'ParamBrow{side}Form']
    return []


def _local(v, role, right, feature, values, bbox, socket):
    if role in _EYE:
        x0, y0, x1, y1 = socket
        w, h = x1-x0, y1-y0
        opened = values[feature[0]]
        if 'ParamEyeBallX' in values:
            v += (.13*w*values['ParamEyeBallX']*opened, .10*h*values['ParamEyeBallY']*opened)
        smile = values.get('ParamEyeSmile', 0.)
        if smile:
            t = np.clip((v[:, 0]-x0)/w, 0., 1.)
            v[:, 1] += .12*h*smile*4*t*(1-t)
        if opened < 1:
            # A shared seam, not a separate blink pivot per highlight. Preserve winding.
            seam = y0+.29*h
            floor = .085 if role in {'eyelid', 'eyelash'} else .012
            v[:, 1] = seam + (v[:, 1]-seam)*(floor+(1-floor)*opened)
    elif role in _MOUTH:
        if values['ParamMouthForm']:
            v = rig.mouth_form(v, values['ParamMouthForm'], bbox)
        v = rig.mouth_open(v, values['ParamMouthOpenY'], bbox)
        v = rig.mouth_x(v, values['ParamMouthX'], bbox)
    elif role == 'eyebrow':
        v = rig.brow_raise(v, values[feature[0]], bbox)
        v = rig.brow_form(v, values[feature[1]], bbox, right)
    return v


def make_pose(layer, mesh, ctx, params, sway_id, layers, canvas):
    """Return parameter indices and a callable taking a tuple of KEY INDICES."""
    base = mesh.verts.astype(np.float64, copy=True)
    role, right = layer.role, rig._is_right(layer.side)
    head = _is_head(layer)
    pivot, radius = _skull(layers, canvas, ctx)
    bbox = rig._bbox_model(base)
    socket = bbox
    if role in _EYE and role != 'eye_white' and layer.side:
        # Never borrow the other eye's anchor, or guess among multiple candidates.
        x, y, r, b = layer.box
        for candidate in ('eye_white', 'eyelid', 'eyelash', 'eyeball'):
            nearby = []
            for other in layers:
                if other.role != candidate or other.side != layer.side:
                    continue
                l, t, u, d = other.box
                if min(r, u) > max(x, l) and max(y, t)-min(b, d) < (d-t)/2:
                    nearby.append(other)
            if nearby:
                if len(nearby) == 1:
                    socket = _box(nearby[0], canvas)
                break
    feature = _features(role, right)
    ids = list(_HEAD if head else _BODY) + feature
    if sway_id:
        ids.append(sway_id)
    if len(set(ids)) != len(ids) or any(pid not in params for pid in ids):
        raise ValueError(f'{role}: 缺少参数或绑定重复：{ids}')
    keys = [_KEYS.get(pid, (-1., 0., 1.)) for pid in ids]
    if prod(map(len, keys)) > 486:
        raise ValueError(f'{role}: 关键形过多，请拆分局部控制或移除多余的摆动轴')
    bound = [params[pid] for pid in ids]

    def pose(cell):
        values = {pid: table[i] for pid, table, i in zip(ids, keys, cell, strict=True)}
        v = base.copy()
        if feature:
            v = _local(v, role, right, feature, values, bbox, socket)
        if sway_id and values[sway_id]:
            if role in {'ear', 'horn'}:
                anchor = np.array([(bbox[0]+bbox[2])/2, bbox[1]])
                v = _rotate(v, anchor, 5*values[sway_id])
            else:
                v = rig.sway(v, ctx, values[sway_id], bbox, role)
        if head:
            return _look(v, role, pivot, radius, *(values[k] for k in _HEAD))
        # No head parameter reaches the collar, neck, sleeves or body. Ease off at the hips.
        q = _carry(v, ctx, radius, *(values[k] for k in _BODY))
        if role in {'neck', 'collar', 'shoulder'}:
            return q
        span = max(pivot[1]-ctx.body_pivot[1], ctx.unit)
        t = np.clip((base[:, 1]-ctx.body_pivot[1])/(.68*span), 0., 1.)[:, None]
        return v + (q-v)*t*t*(3-2*t)

    return bound, pose


def attach_body(moc, layers, ctx, canvas):
    """Complete the in-memory flat RigBuilder result, after parameter pruning.

    Add one 2x2 affine warp above head meshes only. The body already uses the
    same transform in make_pose; including it again here would double the lean.
    """
    heads = [i for i, layer in enumerate(layers) if _is_head(layer)]
    if not heads or len(heads) == len(layers):
        return
    if (moc.get_count('deformers') or moc.get_count('art_meshes') != len(layers)
            or moc.canvas.canvas_flag != 0 or any(i != -1 for i in moc['art_mesh_src.parent_deformer_idx'])):
        raise ValueError('仅接受 build_base 新建的同序、无父变形、Y 向下网格')
    ids = moc['param_src.id']
    binding = [ids.index(pid) for pid in _BODY]
    for i, pid in zip(binding, _BODY):
        start, size = moc['key_table_src.keys_off'][i], moc['key_table_src.keys_len'][i]
        if tuple(moc['keys_src.key'][start:start+size]) != _KEYS[pid]:
            raise ValueError(f'{pid} 身体关键值与本地导出器不匹配')
    _, radius = _skull(layers, canvas, ctx)
    # Parent coordinates are normalized, unlike the Y-down absolute root coordinates.
    extent = 1. + canvas[1]/canvas[0]
    xy = moc['key_pos_src.xy']
    for i in heads:
        moc['art_mesh_src.parent_deformer_idx'][i] = 0
        first = moc['art_mesh_src.keyform_off'][i]
        n = 2*moc['art_mesh_src.vertex_count'][i]
        for k in range(first, first+moc['art_mesh_src.key_len'][i]):
            off = moc['art_mesh_key_src.key_pos_off'][k]
            xy[off:off+n] = (.5 + np.asarray(xy[off:off+n])/(2*extent)).tolist()

    b = moc.get_count('bindings')
    indices = moc['key_table_idx_src.idx']
    moc['binding_src.key_table_idx_off'].append(len(indices))
    moc['binding_src.key_table_idx_len'].append(len(binding))
    indices.extend(binding)
    axis = np.linspace(-extent, extent, 3)
    grid = np.stack(np.meshgrid(axis, -axis), axis=-1).reshape(-1, 2)
    offsets = []
    # The first table varies fastest in the exporter's keyform layout.
    for cell in product(*(_KEYS[k] for k in reversed(_BODY))):
        points = _carry(grid, ctx, radius, *reversed(cell)) * (1, -1)
        offsets.append(len(xy))
        xy.extend(points.ravel().tolist())
        xy.extend([0.] * (-len(xy) % 16))
    nkeys = len(offsets)
    moc['warp_key_src.key_pos_off'] = offsets
    moc['warp_key_src.opacity'] = [1.] * nkeys
    for prefix, row in (
        ('deformer_src', dict(id='WarpUpperCarry', binding_idx=b, visible=1, enable=1,
                              parent_part_idx=-1, parent_deformer_idx=-1, type=0, local_idx=0)),
        ('warp_src', dict(binding_idx=b, keyform_off=0, key_len=nkeys, vertex_count=9,
                          row=2, col=2, quad_transform=0)),
    ):
        for name, value in row.items():
            moc[f'{prefix}.{name}'] = [value]
    for name, count in dict(deformers=1, warps=1, bindings=b+1, key_table_idx=len(indices),
                            warp_keyforms=nkeys, keyform_pos=len(xy)).items():
        moc.set_count(name, count)
