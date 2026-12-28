#!/usr/bin/env python3
"""Read a local Cubism package and write a manual VTube Studio worksheet, not a profile."""
import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import sys


CHECKS = [
    '先禁用待机、表情和整模位移，正脸校准。逐个拖动实模滑杆，记录最小值 m、默认值 d、最大值 M 和安全端点。CDI 是显示清单；旧 OUT、动作关键帧及物理归一化范围都不是实模极限。',
    'IN 仅作起点：采集静止、舒适两端各三次，按稳定值留死区。OUT 先试半程，再向安全端点扩；双向从 d 向 m/M 分别试半程。中立偏移时先校准，再调端点。开启输入/输出限幅，先调行程再加平滑；滞后则减平滑。',
    '分别慢闭左眼、快眨右眼，再双眼闭合。各眼单独定闭合与自然睁眼阈值，关闭自动眨眼及双眼同步；错侧先核对镜像和左右输入。笑眼、视线不能代写开合。',
    '头用 FaceAngle，躯干用 FacePosition。先定肩转头，再保持正脸平移，最后身体左靠头向右、身体右靠头向左。应可反向且各自回中；某轴方向错只交换该轴 OUT，不给所有轴加负号。',
    '先测视线四向，再分侧抬眉、眨眼。物理输入只是读取，不占写权；耳根可用独立眉驱动，耳尖/眼球回弹若是物理输出便只归物理。无相应节点不凭空补联动。',
    '先静音试 MouthOpen，再按设备能力单选组合输入或音量驱动，不能同时写同一张嘴参数。依次试 A/O/E/I/U 和静音回零；Ü 仅作已制作的动作、表情或人工口型，不假设第六个麦克风通道。',
    '最后逐组恢复物理、待机、表情和单次动作。待机不得持续抢面捕；临时接管要试淡入、松开/结束回正、失追和重校准。清表情不能代替停止动作。热键用本地非全局键，实测系统和直播软件占用。',
]
VOWELS = {'Voice' + c for c in 'AOEIU'}
BLINK = {'ParamEyeLOpen': 'EyeOpenLeft', 'ParamEyeROpen': 'EyeOpenRight'}
MOUTH = {'MouthOpen', 'VoiceVolume', 'VoiceVolumePlusMouthOpen'}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def text(value):
    require(isinstance(value, str) and value.strip() and value.isprintable(), '无效名称或参数 ID')
    return value


def rows(items):
    require(isinstance(items, list) and all(isinstance(x, dict) for x in items), '需要 JSON 对象数组')
    return items


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def load(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'JSON 字段重复')
        return obj
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique)
        require(isinstance(doc, dict), 'JSON 顶层应为对象')
        return doc
    except ValueError as exc:
        raise ValueError(f'{path.name}：{exc}') from exc


def local(root, name):
    # Reject drive-relative names, UNC, alternate streams and traversal before filesystem access.
    name = text(name).replace('\\', '/')
    require(not PureWindowsPath(name).anchor and ':' not in name and '..' not in name.split('/'),
            '拒绝绝对路径或越界资源引用')
    path = root
    for part in Path(name).parts:
        require(not PureWindowsPath(part).is_reserved(), '拒绝设备路径')
        path /= part
        require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)(),
                '模型引用不能是链接或联接点')
    require(path.resolve().is_relative_to(root), '拒绝模型目录外的链接')
    return path


def read_package(root, issue):
    files = [f.name for f in root.iterdir()]
    models = [f for f in files if f.lower().endswith('.model3.json')]
    require(len(models) == 1, 'MODEL_DIR 顶层必须恰有一个 *.model3.json')
    model = models[0]
    doc = load(local(root, model))
    refs = doc['FileReferences']
    require(isinstance(refs, dict), '缺少有效 FileReferences')
    inventory = {'model': model}

    def resource(name):
        if not name or not local(root, name).is_file():
            issue('阻断', 'missing_file', name or '未声明', '缺件，先核对文件和相对路径。')
            return False
        return True

    textures = refs.get('Textures', [])
    require(isinstance(textures, list), 'Textures 必须是数组')
    inventory.update(moc=refs.get('Moc'), textures=textures)
    resource(refs.get('Moc'))
    if not textures:
        issue('阻断', 'textures', model, '没有纹理引用。')
    for name in textures:
        resource(name)

    def optional(field, ext):
        name = refs.get(field) if field else None
        if name:
            require(text(name).lower().endswith(ext), f'{field} 扩展名不正确')
        else:
            names = [n for n in files if n.lower().endswith(ext)]
            same = model[:-len('.model3.json')] + ext
            name = next((n for n in names if n.casefold() == same.casefold()), None)
            if not name and len(names) == 1 and not field:
                name = names[0]
            if not name and names:
                issue('复核', 'ambiguous', ext, '未找到唯一匹配文件，未猜测使用哪份。')
            if name and field:
                issue('复核', 'unlinked', name, '未被 model3 引用，仅作旁证，需核对所属模型。')
        inventory[field or 'profile'] = name
        return load(local(root, name)) if name and resource(name) else None

    cdi = optional('DisplayInfo', '.cdi3.json')
    physics = optional('Physics', '.physics3.json')
    if physics is None:
        issue('复核', 'no_physics', model, '无可分析的物理文件，不能据此证明输出无其他驱动。')
    profile = optional(None, '.vtube.json')
    if profile is not None:
        profile_refs = profile.get('FileReferences', {})
        linked = profile_refs.get('Model')
        if linked and linked.replace('\\', '/').removeprefix('./').casefold() != model.casefold():
            issue('阻断', 'wrong_profile', inventory['profile'], '配置指向其他模型，未沿用其内容。')
            profile = None
        elif not linked:
            issue('复核', 'profile_link', inventory['profile'], '未标明模型，需核对来源。')
        if profile is not None and profile_refs.get('Icon'):
            inventory['icon'] = profile_refs['Icon']
            resource(inventory['icon'])
    inventory['profile_used'] = profile is not None
    groups = {}
    for g in rows(doc.get('Groups', [])):
        if g.get('Target') == 'Parameter':
            require(isinstance(g['Ids'], list), '无效的参数组')
            groups.setdefault(text(g['Name']), []).extend(text(i) for i in g['Ids'])
    ids = [text(p['Id']) for p in rows(cdi['Parameters'])] if cdi is not None else []
    require(len(set(ids)) == len(ids), 'CDI 参数 ID 重复')
    if not ids:
        issue('复核', 'no_cdi', model, '无可用 CDI，仅列出组和资源线索；先用实模确认参数，不生成直接绑定。')
    graph = []
    for group in rows(physics['PhysicsSettings'] if physics is not None else []):
        def ends(key, subkey):
            nodes = [r[subkey] for r in rows(group[key])]
            return [text(n['Id']) for n in nodes if n.get('Target', 'Parameter') == 'Parameter']
        graph.append(dict(group=text(group['Id']), reads=sorted(set(ends('Input', 'Source'))),
                          writes=ends('Output', 'Destination')))

    assets = []
    def add(entry, group=None):
        name = text(entry['File']).replace('\\', '/')
        motion = group is not None
        suffix = '.motion3.json' if motion else '.exp3.json'
        require(name.lower().endswith(suffix), '动作或表情文件扩展名不匹配')
        if not resource(name):
            return
        data = load(local(root, name))
        if motion:
            curves = rows(data['Curves'])
            params = {text(c['Id']) for c in curves if c.get('Target') == 'Parameter'}
            for curve in curves:
                if curve.get('Target') == 'Model' and curve.get('Id') in ('EyeBlink', 'LipSync'):
                    params.update(groups.get(curve['Id'], []))
        else:
            params = {text(p['Id']) for p in rows(data['Parameters'])}
        loop = motion and data.get('Meta', {}).get('Loop') is True
        assets.append(dict(file=name, kind='motion' if motion else 'expression', group=group,
                           loop=loop, writes=sorted(params)))

    for entry in rows(refs.get('Expressions', [])):
        add(entry)
    for group, entries in refs.get('Motions', {}).items():
        for entry in rows(entries):
            add(entry, text(group))
    return inventory, ids, groups, graph, assets, profile or {}


def recipes(ids):
    # Input seeds only. Output positions are deliberately not absolute model units.
    rules = {}
    def put(target, source, lo, hi, smooth, travel):
        if target in ids:
            rules[target] = (source, [lo, hi], smooth, travel)
    for side, eye in [('L', 'Left'), ('R', 'Right')]:
        put(f'ParamEye{side}Open', 'EyeOpen'+eye, .06, .82, 12, '闭合→自然睁开')
        put(f'ParamEye{side}Smile', 'MouthSmile', .35, .9, 15, '中立→轻笑')
        put(f'ParamBrow{side}Y', 'Brow'+eye+'Y', .1, .9, 15, '低眉→高眉')
        put(f'ParamBrow{side}Form', 'Brow'+eye+'Y', .1, .9, 20, '小幅试弧度')
        put(f'ParamEarLift{side}', 'Brow'+eye+'Y', .15, .85, 25, '同侧耳根小幅抬起')
        for axis in 'XY':
            put(f'ParamEyeBall{side}{axis}', f'Eye{eye}{axis}', -.6, .6, 12, '中心两侧；实测镜像')
    for axis in 'XY':
        # A common gaze output gets ONE source, even when both eyes are tracked.
        opposite = 'Left' if 'ParamEyeBallR'+axis in ids and 'ParamEyeBallL'+axis not in ids else 'Right'
        put('ParamEyeBall'+axis, 'Eye'+opposite+axis, -.6, .6, 12, '单源；确认共用/分眼及镜像')
    for axis, extent, pos in [('X', 20, 'X'), ('Y', 16, 'Z'), ('Z', 23, 'X')]:
        put('ParamAngle'+axis, 'FaceAngle'+axis, -extent, extent, 22, '中立向两侧试转')
        put('ParamBodyAngle'+axis, 'FacePosition'+pos, -5, 5, 32, '小幅重心；与头独立')
    put('ParamMouthOpenY', 'MouthOpen', .05, .8, 5, '闭口→舒适张口')
    put('ParamMouthForm', 'MouthSmile', .02, .8, 10, '放松→微笑')
    put('ParamMouthX', 'MouthX', -.55, .55, 12, '嘴角左右；需设备支持')
    for source in sorted(VOWELS):
        put('Param'+source, source, 0, 1, 4, '静音→对应口型；需声音追踪')
    put('ParamVoiceLevel', 'VoiceVolume', .03, .6, 6, '静音→说话；需声音追踪')
    return rules


def input_limits(source):
    if re.fullmatch('FaceAngle[XYZ]', source):
        return -30, 30
    if re.fullmatch('FacePosition[XYZ]', source):
        return -10, 10
    if re.fullmatch('Eye(Left|Right)[XY]|MouthX', source):
        return -1, 1
    if source in VOWELS | MOUTH | set(BLINK.values()) | {'BrowLeftY','BrowRightY','MouthSmile'}:
        return 0, 1
    return None


def mapping_plan(ids, graph, config, issue):
    rules = recipes(ids)
    old = defaultdict(list)
    for row in rows(config.get('ParameterSettings', [])):
        target = text(row['OutputLive2D'])
        old[target].append(row)
        if target not in ids:
            issue('阻断' if ids else '复核', 'unknown_output', target, '配置输出不在 CDI 清单中。')
    if config.get('ModelPositionMovement', {}).get('Use'):
        issue('复核', 'translation', 'FacePosition', '先关闭整模位移，避免与躯干重心叠加。')
    if graph and config.get('PhysicsSettings', {}).get('Use') is False:
        issue('复核', 'physics_off', 'physics', '配置中物理关闭，联动不会按图生效。')
    physics = Counter(p for g in graph for p in g['writes'])
    for p, count in physics.items():
        if count > 1:
            issue('阻断', 'physics_duplicate', p, '多个物理输出写入同一参数。')
        if p in old or p in rules:
            issue('阻断' if p in old else '复核', 'physics_owner', p, '物理已写入，不再建议面捕直绑。')
    out = []
    for p in sorted(set(ids) | set(old)):
        entries = old.get(p, [])
        if len(entries) > 1:
            issue('阻断', 'duplicate_output', p, '多条映射写同一输出，先合并或择一。')
        if p in physics or p not in ids:
            continue
        rule = rules.get(p)
        if re.search(r'Voice(?:V|Ü|Yu|Umlaut)$', p, re.I):
            if entries:
                issue('阻断', 'manual_vowel', p, '额外口型留给动作/手动，不作为原生第六元音。')
            continue
        if rule:
            source, in_range, smooth, travel = rule
        else:
            source, in_range, smooth, travel = None, None, None, '自定义输出；单轴拖动确认含义'
        observed = None
        origin = '建议起点'
        if len(entries) == 1:
            r = entries[0]
            src = text(r['Input'])
            limits = input_limits(src)
            if src.startswith('Voice') and limits is None:
                issue('阻断', 'voice_source', p, '非本工具支持的声音输入，不沿用。')
            elif limits is None:
                issue('复核', 'custom_input', p, '未知或自定义输入，需确认设备及插件支持。')
            elif src.startswith('FaceAngle') and p.startswith(('ParamShoulder', 'ParamBody')):
                issue('复核', 'body_angle_input', p, '头部角度驱动了躯干；改用独立重心输入再试反向。')
            elif rule and src != source and not (p == 'ParamMouthOpenY' and src in MOUTH):
                issue('复核', 'source_mismatch', p, f'原输入 {src}，排查左右、头身耦合或误绑；建议 {source}。')
            else:
                lo, hi, a, b, s = [r.get(k) for k in ('InputRangeLower','InputRangeUpper',
                                                     'OutputRangeLower','OutputRangeUpper','Smoothing')]
                if (all(number(v) for v in (lo, hi, a, b, s)) and limits[0] <= lo < hi <= limits[1]
                        and a != b and 0 <= s <= 100):
                    source, in_range, smooth, observed, origin = src, [lo, hi], s, [a, b], '既有记录'
                    if src.startswith('Face') and not (lo < 0 < hi and a < 0 < b):
                        issue('复核', 'axis_sign', p, '检查双向行程和正负方向，不自动翻转。')
                else:
                    issue('复核', 'range', p, '原区间或平滑值无效/不全，未沿用。')
            if r.get('UseBlinking') or r.get('UseBreathing'):
                issue('复核', 'auto_driver', p, '自动眨眼/呼吸与连续输入应择一。')
            if not (r.get('ClampInput') and r.get('ClampOutput')):
                issue('复核', 'clamp', p, '检查双端限幅。')
        if source:
            if source.startswith('FacePosition') and not rule:
                travel = '身体重心；保持头部正向平移复核'
            if source.startswith('FaceAngle') and not rule:
                travel = '角度跟随；确认不串入躯干'
            out.append(dict(target=p, source=source, input_start=in_range, smoothing_start=smooth,
                            origin=origin, previous_output=observed, travel=travel,
                            model_min=None, model_default=None, model_max=None, safe_output=None))
    if len(ids & BLINK.keys()) == 1:
        issue('复核', 'one_eye', 'EyeBlink', '仅识别到一侧开合，不复制到另一侧。')
    return out, set(physics), set(old)

ACTIONS = {'ToggleExpression': '切换表情', 'ChangeIdleAnimation': '切换待机',
           'TriggerAnimation': '播放动作', 'RemoveAllExpressions': '清除表情', 'CalibrateCam': '正脸校准'}


def hotkey_plan(config, assets, issue):
    by_name = defaultdict(list)
    for asset in assets:
        by_name[Path(asset['file']).name.casefold()].append(asset)
        asset['persistent'] = asset['loop'] or (asset['group'] or '').casefold() == 'idle'
    for name, matches in by_name.items():
        if len(matches) > 1:
            issue('阻断', 'ambiguous_asset', name, '资源同名，不能仅凭文件名分配键位。')

    def match(raw, kind, who):
        path = raw.replace('\\', '/').removeprefix('./').casefold()
        candidates = by_name.get(path.split('/')[-1], [])
        if len(candidates) == 1:
            asset = candidates[0]
            if asset['kind'] == kind and ('/' not in path or path == asset['file'].casefold()):
                return asset
        issue('阻断', 'hotkey_resource', who, '找不到唯一、同类型的已声明资源，不能照搬。')
        return None

    for field in ('IdleAnimation', 'IdleAnimationWhenTrackingLost'):
        raw = config.get('FileReferences', {}).get(field)
        if raw and (asset := match(raw, 'motion', field)):
            asset['persistent'] = True
            asset.setdefault('defaults', []).append(field)

    keys, buttons, seen_ids, covered = set(), set(), set(), set()
    plan = []
    settings = config.get('HotkeySettings', {})
    for i, h in enumerate(rows(config.get('Hotkeys', [])), 1):
        who = f'热键 #{i}'
        t = h.get('Triggers', {})
        combo = [text(t[k]).upper() for k in ('Trigger1', 'Trigger2', 'Trigger3') if t.get(k)]
        canonical = tuple(sorted(combo))
        button = t.get('ScreenButton', -1)
        active = h.get('IsActive', True)
        if combo:
            if canonical in keys or len(set(combo)) != len(combo):
                issue('阻断', 'key_duplicate', who, '键或组合键重复，包括顺序不同的组合。')
            keys.add(canonical)
        if button != -1:
            if type(button) is not int or not 1 <= button <= 8 or button in buttons:
                issue('阻断', 'button', who, '屏幕按钮越界或重复，先重新分配。')
            else:
                buttons.add(button)
        if not combo and button == -1:
            issue('复核', 'no_trigger', who, '未见键盘或屏幕触发，核对其他触发方式。')
        if h.get('IsGlobal') or not active:
            issue('复核', 'key_state', who, '当前为全局或未启用，建议核对本地触发范围。')
        if h.get('HotkeyID'):
            if h['HotkeyID'] in seen_ids:
                issue('阻断', 'key_id', who, '既有热键标识重复，在应用内重建。')
            seen_ids.add(h['HotkeyID'])
        action = h.get('Action')
        target = None
        if action in ('ToggleExpression', 'ChangeIdleAnimation', 'TriggerAnimation'):
            kind = 'expression' if action == 'ToggleExpression' else 'motion'
            asset = match(h.get('File', ''), kind, who)
            if asset:
                target = asset['file']
                if action == 'ChangeIdleAnimation':
                    asset['persistent'] = True
                covered.add(target)
        elif action in ACTIONS:
            covered.add(action)
        else:
            issue('复核', 'other_action', who, '其他动作只保留占键信息，未读取其设置。')
        plan.append(dict(origin='既有', key='+'.join(combo), button=None if button == -1 else button,
                         action=ACTIONS.get(action, '其他'), file=target, active=active))
    if buttons and settings.get('UseOnScreenHotkeys') is False:
        issue('复核', 'buttons_off', '屏幕按钮', '已有屏幕按钮，但总开关关闭。')
    if keys and settings.get('UseKeyboardHotkeys') is False:
        issue('复核', 'keys_off', '键盘', '已有键位，但键盘热键总开关关闭。')

    pool = [f'N{i}' for i in range(1, 10)] + list('QWERTYUIOPASDFGHJKLZXVBNM') + [f'F{i}' for i in range(2, 12)]
    def suggest(action, target=None, preferred=None, hold=False):
        if (target or action) in covered:
            return
        choices = ([preferred] if preferred else []) + pool
        key = '' if hold else next((k for k in choices if (k,) not in keys), '')
        if key:
            keys.add((key,))
        plan.append(dict(origin='建议' if key else '暂缓', key=key, button=None, action=ACTIONS[action],
                         file=target, active=None))
    suggest('CalibrateCam', preferred='C')
    if any(a['kind'] == 'expression' for a in assets):
        suggest('RemoveAllExpressions', preferred='N0')
    for a in assets:
        action = ('ToggleExpression' if a['kind'] == 'expression' else
                  'ChangeIdleAnimation' if a['persistent'] else 'TriggerAnimation')
        ambiguous = len(by_name[Path(a['file']).name.casefold()]) > 1
        hold = ambiguous or a['unsafe'] or (a['persistent'] and a['overlap'])
        suggest(action, a['file'], hold=hold)
    return plan


def build(root):
    findings = []
    def issue(level, code, item, note):
        findings.append(dict(level=level, code=code, item=item, note=note))

    inventory, ids, groups, graph, assets, config = read_package(root, issue)
    declared = set(ids)
    maps, physical, current = mapping_plan(declared, graph, config, issue)
    for name, values in groups.items():
        if name == 'EyeBlink' and (len(set(values)) != len(values) or not set(values) <= BLINK.keys()):
            issue('复核', 'blink_group', name, '存在重复或自定义眼睑 ID，先分侧拖动，不按数组顺序猜左右。')
    if any(r['source'].startswith('Voice') for r in maps):
        issue('试播', 'audio_check', '声音追踪', '逐项验证输入可用性。无麦克风时，张口改用单一 MouthOpen，停用声音专属行。')
    live = {row['target'] for row in maps} | current
    owners = defaultdict(list)
    for asset in assets:
        writes = set(asset['writes'])
        for p in writes:
            owners[p].append(asset['file'])
        asset['overlap'] = sorted(writes & live)
        asset['unsafe'] = bool(writes & physical or (declared and writes - declared) or not declared)
        if writes & physical:
            issue('阻断', 'asset_physics', asset['file'], '与物理争写：' + ', '.join(sorted(writes & physical)))
    keys = hotkey_plan(config, assets, issue)
    for a in assets:
        if not a['overlap']:
            continue
        if a['persistent']:
            issue('阻断', 'idle_live', a['file'], '循环/待机会持续抢面捕，先移除重叠曲线或换用独立待机。')
        elif a['kind'] == 'expression':
            issue('复核', 'expression_live', a['file'], '表情可能持续叠加，设置互斥/清除并测试恢复。')
        else:
            issue('试播', 'temporary_live', a['file'], '临时接管；实测淡出后面捕接回。')
    expr = {a['file'] for a in assets if a['kind'] == 'expression'}
    for p, files in sorted(owners.items()):
        shared = sorted(set(files) & expr)
        if len(shared) > 1:
            issue('复核', 'expression_pair', p, '检查混合方式，必要时互斥：' + ', '.join(shared))

    readers, writers = defaultdict(list), defaultdict(list)
    edges = defaultdict(set)
    for g in graph:
        for p in g['reads']:
            readers[p].append(g['group'])
            edges[p].update(g['writes'])
        for p in g['writes']:
            writers[p].append(g['group'])

    def downstream(start):
        seen, pending = set(), [start]
        while pending:
            for target in edges.get(pending.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    pending.append(target)
        return seen

    for p in sorted(physical):
        if p in downstream(p):
            issue('复核', 'physics_cycle', p, '物理回路或自引用，核对求值顺序。')
    for r in maps:
        p = r['target']
        r['physics_followers'] = sorted(downstream(p))
        if r['source'].startswith('FaceAngle'):
            for dest in r['physics_followers']:
                if dest.startswith(('ParamBody', 'ParamShoulder')):
                    issue('复核', 'head_to_body', dest, f'头部通过物理链从 {p} 传入躯干，检查反向动作。')
    referenced = set(owners) | physical | set(readers) | {p for group in groups.values() for p in group}
    if declared:
        for p in sorted(referenced - declared):
            issue('阻断', 'unknown_reference', p, '组、物理或动作/表情引用了 CDI 外的 ID；用实模核验。')
    suggested = {row['target']: row['source'] for row in maps}
    parameters = []
    for p in sorted(declared | referenced | current):
        owner = ('物理' if p in physical else '面捕候选' if p in suggested else
                 '动作/表情' if p in owners else '待确认')
        parameters.append(dict(id=p, in_cdi=p in declared, owner=owner, input=suggested.get(p),
                               physics_reads=readers[p], physics_writes=writers[p], assets=sorted(owners[p])))
    summary = dict(parameters=len(ids), mappings=len(maps), existing_mappings=len(config.get('ParameterSettings', [])),
                   physics_groups=len(graph), physics_outputs=len(physical), expressions=len(expr),
                   motions=sum(a['kind'] == 'motion' for a in assets), hotkeys=len(keys),
                   existing_hotkeys=len(config.get('Hotkeys', [])), findings=dict(Counter(i['level'] for i in findings)))
    return dict(purpose='只读制作建议，不能导入 VTS；所有 OUT 需实模复核', summary=summary, inventory=inventory,
                groups=groups, mappings=maps, parameters=parameters, physics=graph, assets=assets,
                hotkeys=keys, audit=findings, calibration=CHECKS)


def markdown(plan):
    s = plan['summary']
    lines = ['# VTube Studio 手工配置单', '', plan['purpose'], '',
             f"CDI {s['parameters']} 项 · 绑定候选 {s['mappings']} 条 · 物理 {s['physics_groups']} 组 / {s['physics_outputs']} 个输出 · 表情 {s['expressions']} · 动作 {s['motions']} · 键位记录 {s['hotkeys']}。",
             '', '来源：' + ('已参考现有配置，仅摘录制作字段。' if plan['inventory']['profile_used'] else '未沿用现有配置。'),
             '', '## 上机顺序', '']
    lines.extend(f'{i}. {step}' for i, step in enumerate(CHECKS, 1))

    def cell(x):
        if isinstance(x, list):
            x = ', '.join(map(str, x))
        if x in (None, ''):
            return '—'
        return re.sub(r'([\\|`*\[\]<>_])', r'\\\1', str(x))

    def table(title, headers, data):
        lines.extend(['', '## ' + title, '', '| ' + ' | '.join(headers) + ' |', '|' + '---|' * len(headers)])
        for row in data:
            lines.append('| ' + ' | '.join(cell(x) for x in row) + ' |')

    table('冲突审计（先处理阻断，试播不等于错误）', ['等级', '对象', '处理'],
          ((x['level'], x['item'], x['note']) for x in sorted(plan['audit'], key=lambda x: ['阻断','复核','试播'].index(x['level']))))
    table('面捕映射（旧 OUT 只是历史端点，非极限）', ['输出 ID','输入','IN 起点','平滑','旧 OUT','来源','实模检查'],
          ((r['target'],r['source'],r['input_start'],r['smoothing_start'],r['previous_output'],r['origin'],r['travel']) for r in plan['mappings']))
    table('面捕联动（下游不是额外映射）', ['面捕写入', '可能受影响的物理输出'],
          ((r['target'], r['physics_followers']) for r in plan['mappings'] if r['physics_followers']))
    table('物理所有权', ['组','只读来源','独占写入'], ((g['group'],g['reads'],g['writes']) for g in plan['physics']))
    overlap = {a['file']: a['overlap'] for a in plan['assets']}
    table('快捷键安排（暂缓项先排冲突或手选空键）', ['来源','键位','屏幕','用途','资源','争用面捕参数'],
          ((r['origin'] + ('·停用' if r['active'] is False else ''), r['key'], r['button'], r['action'], r['file'],
            overlap.get(r['file'])) for r in plan['hotkeys']))
    table('待确认参数（不自动分配）', ['ID', '物理读取组'],
          ((p['id'], p['physics_reads']) for p in plan['parameters'] if p['owner'] == '待确认'))
    lines.extend(['', '完整参数、读写关系、资源明细及空白实测栏见 vts_plan.json。'])
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description='只读分析模型，生成中文手工配置单；不安装、不连接设备。', allow_abbrev=False)
    parser.add_argument('model_dir', metavar='MODEL_DIR', type=Path)
    parser.add_argument('--out', required=True, type=Path, metavar='NEW_DIR', help='模型目录外、尚不存在的新目录')
    args = parser.parse_args(argv)
    try:
        root = args.model_dir.resolve(strict=True)
        require(root.is_dir(), 'MODEL_DIR 必须为目录')
        require(not os.path.lexists(args.out), '--out 已存在，拒绝覆盖')
        dest = args.out.resolve()
        require(not dest.is_relative_to(root), '禁止写入模型目录及其子目录')
        plan = build(root)
        outputs = {'vts_plan.json': json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                   'vts_plan.md': markdown(plan)}
        dest.mkdir(parents=True, exist_ok=False)
        for name, contents in outputs.items():
            with (dest / name).open('x', encoding='utf-8', newline='\n') as f:
                f.write(contents)
        s = plan['summary']
        print(f"配置单已生成：{s['parameters']} 参数，{s['mappings']} 条候选，{s['hotkeys']} 条按键记录；审计 {s['findings']}。未修改模型。")
        return 0
    except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RuntimeError) as exc:
        print(f'生成失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
