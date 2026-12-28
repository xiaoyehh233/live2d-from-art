#!/usr/bin/env python3
"""Offline, fail-closed VTS mapping worksheet. Never serialize a VTS profile."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

sys.dont_write_bytecode = True
import check_package as package
import vts_plan as planner


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def read_json(path):
    data = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=package.unique_pairs)
    require(isinstance(data, dict), '输入 JSON 必须为对象。')
    package.check_private(data, 'JSON')
    return data


def local(raw, *, directory=False, output=False):
    # Validate before resolving: a resolved symlink would hide the link itself.
    s = raw.replace('\\', '/')
    require(s.strip() and not s.startswith('//') and ':' not in re.sub('^[a-zA-Z]:/', '', s),
            '只接受本地路径，不支持网络、设备或数据流路径。')
    path = Path(os.path.abspath(raw))
    require(path.anchor and not path.anchor.replace('\\', '/').startswith('//'), '不支持网络路径。')
    for part in path.parts[1:]:
        require(not package.DEVICE.match(part) and not part.endswith((' ', '.')), '不安全的路径组件。')
    if output:
        require(not os.path.lexists(path), '--out 已存在，拒绝合并或覆盖。')
        require(not any(p.casefold() in {'live2dmodels', 'vtube studio_data', 'streamingassets'}
                        for p in path.parts), '不能输出到软件安装或模型库目录。')
    check = path.parent if output else path
    for component in (*reversed(check.parents), check):
        require(not package.linked(component), '拒绝链接或重解析点。')
    if output or directory:
        require(check.is_dir(), '模型目录或输出父目录不存在。')
    else:
        info = check.stat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and check.suffix == '.json',
                '输入必须为独立、可读的 JSON 文件。')
    return path.resolve(strict=not output)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def bundle(root, template):
    names = [p.name for p in root.iterdir()]
    models = [n for n in names if n.lower().endswith('.model3.json')]
    profiles = [root / n for n in names if n.lower().endswith('.vtube.json')]
    require(len(models) == 1 and models[0].endswith('.model3.json'), '目录顶层必须恰有一份 model3。')
    require(not profiles or profiles == [template], '发现其他配置，拒绝读取。请使用无私有配置的模型工作副本。')
    model = models[0]
    stem = model[:-len('.model3.json')]
    require(re.fullmatch(r'[\w-][\w .-]*', stem) and template.name == stem + '.vtube.json',
            '模板必须与模型入口严格同名。')
    check = package.Check(root, None)
    check.model(model)  # Validate manifest references only. Never call the VTS packager.
    require(not check.warnings, '模型结构有警告或引用冲突，先用 check_package.py 检查。')
    refs = check.files[package.key(model)][2]['FileReferences']
    require(check.params and refs.get('DisplayInfo', '').endswith('.cdi3.json'), '必须明确引用非空的 CDI。')
    require(check.used <= check.params, '模型引用了 CDI 外的参数。')
    if 'Physics' in refs:
        require(refs['Physics'].endswith('.physics3.json'), '物理引用类型错误。')
    else:
        require(not any(n.lower().endswith('.physics3.json') for n in names), '存在未链接的物理文件。')
    return model, check


# Only documentary evidence of a blank template is accepted. No arbitrary strings,
# plugin objects, key bindings, calibration blobs or top-level extensions pass through.
SETTINGS = {'ModelPositionMovement', 'SavedModelPosition', 'PhysicsSettings',
            'PhysicsCustomizationSettings', 'HotkeySettings'}


def numeric_tree(value):
    if isinstance(value, dict):
        return all(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', k) and not package.SECRET.search(k.lower())
                   and numeric_tree(v) for k, v in value.items())
    return type(value) is bool or finite(value) or value == []


def validate_template(path, model, check):
    data = read_json(path)
    fields = {'Name', 'ModelID', 'ModelFolder', 'FileReferences', 'Hotkeys', 'ParameterSettings',
              'SavedActiveExpressions', 'Version'} | SETTINGS
    require(data.keys() <= fields, '模板存在未支持的扩展或私有字段。')
    require(data.get('Name') == model[:-len('.model3.json')], '模板显示名与模型基名不一致。')
    uid = data.get('ModelID')
    require(isinstance(uid, str) and re.fullmatch('[a-fA-F0-9]{32}', uid) and int(uid, 16),
            '缺少可识别的原生模型标识；不会生成或复用标识。')
    require(data.get('ModelFolder', '') in ('', '<VTS_MODEL_BASE_PATH_PLACEHOLDER>'), '模板含目录设置。')
    require(data.get('Hotkeys') == [] and data.get('ParameterSettings') == [] and
            data.get('SavedActiveExpressions', []) == [], '只支持热键、映射和活动表情均为空的模板。')
    require('Version' not in data or finite(data['Version']), '无法识别模板版本。')
    for k in SETTINGS & data.keys():
        require(isinstance(data[k], dict) and numeric_tree(data[k]), '模板设置含文本、标识或扩展内容。')
    require(data.get('ModelPositionMovement', {}).get('Use', False) is False, '须先关闭整模位移。')
    if check.driven:
        require(data.get('PhysicsSettings', {}).get('Use', True) is True, '模板关闭了模型物理。')
    refs = data.get('FileReferences')
    require(isinstance(refs, dict) and refs.keys() <= {'Model', 'Icon', 'IdleAnimation', 'IdleAnimationWhenTrackingLost'}
            and refs.get('Model') == model, '模板必须直接指向同名 model3，不能包含其他引用。')
    require(all(refs.get(k, '') == '' for k in ('IdleAnimation', 'IdleAnimationWhenTrackingLost')),
            '不接受预设待机或失追动作。')
    if refs.get('Icon', '') != '':
        require(refs['Icon'] in ('icon.png', 'icon.jpg', 'icon.jpeg'), '只支持同目录标准图标。')
        package.Check(path.parent, None).asset(refs['Icon'], 'icon', 'Icon')


def compare_copy(source, template):
    # A same-named file alone does not prove an external template belongs to this rig.
    if source.root == template.parent:
        return
    _, other = bundle(template.parent, template)
    require(source.files.keys() == other.files.keys(), '模板旁的模型资源清单不一致。')
    for name, _, _ in source.files.values():
        require(digest(source.locate(name, '模型')) == digest(other.locate(name, '模板副本')),
                '模板旁的模型内容不一致，不能只凭同名匹配。')


def probe_ranges(report, check):
    require(type(report.get('schema')) is int and report['schema'] == 1 and report.get('consistency') is True
            and re.fullmatch('[0-9a-f]+', report.get('coreVersionHex', ''))
            and int(report['coreVersionHex'], 16) > 0, '需要可信 probe.cjs 的完整 schema 1 一致性报告。')
    moc = next(name for name, role, _ in check.files.values() if role == 'moc')
    require(report.get('mocSha256') == digest(check.locate(moc, 'MOC')), '探针与当前 MOC3 的 SHA-256 不符。')
    for key in ('parameters', 'drawables', 'frames'):
        total = report['counts'][key]
        items = report[key]
        require(type(total) is int and total > 0 and isinstance(items, list) and len(items) == total
                and all(isinstance(i, dict) for i in items), '探针清单缺失或计数不符。')
    meshes = report['drawables']
    require(all(isinstance(m.get('id'), str) and m['id'] and type(m.get('vertices')) is int
                and m['vertices'] >= 0 for m in meshes) and len({m['id'] for m in meshes}) == len(meshes)
            and sum(m['vertices'] for m in meshes) == report['vertices'], '探针网格清单不完整。')
    require(type(report['headsPerBody']) is int and isinstance(report['bodies'], list)
            and report['headsPerBody'] * len(report['bodies']) == len(report['frames'])
            and all(type(f.get('frame')) is int and f['frame'] == i and isinstance(f.get('head'), dict)
                    for i, f in enumerate(report['frames'])), '探针姿态或帧清单不完整。')
    ranges = {}
    for param in report['parameters']:
        target = param['id']
        require(target in check.params and target not in ranges, 'Core 参数缺失、重复或不在 CDI 中。')
        lo, neutral, hi = (param[k] for k in ('min', 'default', 'max'))
        require(all(map(finite, (lo, neutral, hi))) and lo <= neutral <= hi, 'Core 参数范围或默认值无效。')
        if lo < hi:
            ends = param.get('endpoints', {})
            require(param.get('status') == 'measured' and type(ends.get('paired')) is int
                    and 0 < ends['paired'] <= report['counts']['drawables']
                    and all(finite(ends.get(k)) and ends[k] >= 0 for k in ('maxPx', 'maxOpacityDelta')),
                    '探针缺少参数两端的测量依据。')
        else:
            require(param.get('status') == 'not_tested', '固定参数测量状态不符。')
        ranges[target] = (lo, neutral, hi)
    require(ranges.keys() == check.params, 'CDI 与 Core 参数集不一致。')
    for axis in report['axes'].values():
        target = axis.get('id')
        if target in ranges:
            lo, neutral, hi = ranges[target]
            require(axis['values'] == list(dict.fromkeys((neutral, lo, hi))), '探针姿态轴与参数范围不一致。')
    return ranges


BOUNDS_FIELDS = ('model_min', 'model_default', 'model_max')


def verified_plan(root, plan, ranges, physical):
    fresh = planner.build(root)
    require(fresh['mappings'], '没有可用的标准映射。')
    require(all(e['level'] != '阻断' and e['code'] in {'audio_check', 'no_physics'} for e in fresh['audit']),
            '现场重新审计发现冲突或未决项。先检查 vts_plan.md，不要删除审计行。')
    # Allow only the planner's four measurement blanks to change, not source IDs,
    # ownership, calibration, hotkeys, references or conclusions of the original audit.
    overrides = {}
    for row in plan['mappings']:
        target = row['target']
        require(target in ranges and target not in physical and target not in overrides,
                '输出不在实测清单、被物理占用或重复。')
        filled = tuple(row[k] for k in BOUNDS_FIELDS)
        require(all(x is None for x in filled) or (all(map(finite, filled)) and filled == ranges[target]),
                '自填范围必须三项齐全且与 Core 一致。')
        overrides[target] = row['safe_output']
        for k in (*BOUNDS_FIELDS, 'safe_output'):
            row[k] = None
    # JSON comparison also distinguishes booleans from 0/1.
    def canonical(doc):
        return json.dumps(doc, sort_keys=True, allow_nan=False, ensure_ascii=False)
    require(canonical(plan) == canonical(fresh), '计划不是当前模型的原始计划，或已改动非实测字段。请重新生成。')
    return fresh['mappings'], overrides

LABELS = {
    'ParamAngleX': '头部 · 左右转头', 'ParamAngleY': '头部 · 抬头低头', 'ParamAngleZ': '头部 · 歪头',
    'ParamBodyAngleX': '身体 · 左右转身', 'ParamBodyAngleY': '身体 · 前倾后仰', 'ParamBodyAngleZ': '身体 · 侧倾',
    'ParamMouthOpenY': '嘴巴 · 张合', 'ParamMouthForm': '嘴巴 · 嘴角', 'ParamMouthX': '嘴巴 · 横移',
    'ParamVoiceLevel': '声音 · 音量', **{'ParamVoice'+c: '声音 · 元音 '+c for c in 'AOEIU'},
}
for side, label in (('L', '左'), ('R', '右')):
    LABELS.update({f'ParamEye{side}Open': f'眼睛 · {label}眼开合', f'ParamEye{side}Smile': f'眼睛 · {label}眼笑意',
                   f'ParamBrow{side}Y': f'眉毛 · {label}眉高度', f'ParamBrow{side}Form': f'眉毛 · {label}眉弧度',
                   'ParamEarLift'+side: f'耳朵 · {label}耳根抬起'})
for side, label in (('L', '左眼'), ('R', '右眼'), ('', '待核对侧别')):
    for axis, direction in (('X', '水平'), ('Y', '垂直')):
        LABELS[f'ParamEyeBall{side}{axis}'] = f'视线 · {label}{direction}'


def output_pair(row, bounds, override):
    lo, neutral, hi = bounds
    target, source = row['target'], row['source']
    require(lo < hi, '不能给固定参数分配行程。')
    if target in planner.BLINK:
        pair = [lo, neutral]  # Fully close, but do not force wide-open beyond rest.
    elif source.startswith('Voice') or source in ('MouthOpen', 'MouthSmile'):
        pair = [neutral, (neutral + hi) / 2]
    else:
        half = min(neutral - lo, hi - neutral) / 2
        pair = [neutral - half, neutral + half]
    if override is not None:
        pair = override
    require(isinstance(pair, list) and len(pair) == 2 and all(finite(v) and lo <= v <= hi for v in pair)
            and pair[0] != pair[1], 'OUT 端点越界、退化或方向不明确，需手工复核。')
    a, b = pair
    if target in planner.BLINK:
        require(a < b == neutral, '眼睑需从闭合到默认睁眼。')
    elif source.startswith('Voice') or source in ('MouthOpen', 'MouthSmile'):
        require(a == neutral < b, '单向嘴部、笑眼或声音参数应从中立值起。')
    else:
        require(min(a, b) < neutral < max(a, b) and math.isclose((a+b)/2, neutral, abs_tol=1e-7),
                '双向 OUT 应围绕默认值对称，可整体反向。')
    return a, b


def make_patch(rows, ranges, overrides):
    entries = []
    rules = planner.recipes(ranges.keys())
    for row in rows:
        target, source = row['target'], row['source']
        require(target in LABELS and target in rules and rules[target][0] == source,
                '仅支持已知标准路由，不支持自定义输入或额外元音。')
        x, y = row['input_start']
        start, end = planner.input_limits(source)
        smoothing = row['smoothing_start']
        require(start <= x < y <= end and type(smoothing) is int and 0 <= smoothing <= 100,
                'IN 或平滑值无效。')
        a, b = output_pair(row, ranges[target], overrides[target])
        entries.append(dict(Name=LABELS[target], Input=source, OutputLive2D=target,
                            InputRangeLower=x, InputRangeUpper=y, OutputRangeLower=a, OutputRangeUpper=b,
                            ClampInput=True, ClampOutput=True, UseBlinking=False, UseBreathing=False,
                            Smoothing=smoothing))
    return {'format': 'manual-vts-parameter-patch-v1', 'usage': '仅供逐行手填，不能导入或改名为 VTS 配置',
            'entries': entries}


def instructions(patch, ranges, overrides):
    lines = ['# 中文初始映射 · 手工应用', '', '**只在当前模型的离线工作副本中逐条录入。不可导入补丁、替换配置或改扩展名。**', '',
             '1. 确认是核对过的空白模板。先关闭整模位移、自动眨眼、双眼同步、自动呼吸及待机动作。',
             '2. 按输出 ID 查找参数。若已被占用，停止，不要叠加第二行。按表输入 IN、OUT 和平滑；开启输入、输出限幅。',
             '3. 先校准正脸。分别眨左眼、右眼，再抬眉看四向；确认眼耳联动由原有物理读入，不再绑物理输出。',
             '4. 定肩转头、正脸平移，再试身体左靠头向右及反向；方向不符只对调该双向轴 OUT。',
             '5. 先静音试张口，确认设备支持后才测试声音行。只试 A/O/E/I/U，不补第六路 Ü。',
             '6. 回中、失追、重载各复测一次。IN 与平滑是起点，Core 只测模型范围，不能证明镜头、变形或口型正确。', '',
             '| 中文名称 | 输入 | IN | 输出 | OUT | 平滑 | Core 最小 / 默认 / 最大 | 依据 |',
             '|---|---|---|---|---|---|---|---|']
    for e in patch['entries']:
        target = e['OutputLive2D']
        evidence = '手填复核' if overrides[target] is not None else '初始建议'
        bounds = ' / '.join(map(str, ranges[target]))
        lines.append(f"| {e['Name']} | {e['Input']} | {e['InputRangeLower']} → {e['InputRangeUpper']} "
                     f"| {target} | {e['OutputRangeLower']} → {e['OutputRangeUpper']} | {e['Smoothing']} "
                     f"| {bounds} | {evidence} |")
    return '\n'.join(lines) + '\n'


def run(args):
    root = local(args.model_dir, directory=True)
    template = local(args.template)
    plan_path, probe_path = local(args.plan), local(args.probe)
    dest = local(args.out, output=True)
    require(not dest.is_relative_to(root) and not dest.is_relative_to(template.parent),
            '输出必须在模型与模板的目录之外。')
    require(len({template, plan_path, probe_path}) == 3, '计划、探针、模板必须是不同文件。')
    model, check = bundle(root, template)
    validate_template(template, model, check)
    compare_copy(check, template)
    ranges = probe_ranges(read_json(probe_path), check)
    rows, overrides = verified_plan(root, read_json(plan_path), ranges, check.driven)
    patch = make_patch(rows, ranges, overrides)
    contents = {'apply.md': instructions(patch, ranges, overrides),
                'vts_patch.json': json.dumps(patch, ensure_ascii=False, indent=2, allow_nan=False) + '\n'}
    # No output until all checks succeed. Claim the directory and each file exclusively.
    dest.mkdir(exist_ok=False)
    for name, value in contents.items():
        require(not package.linked(dest), '输出目录被替换，已停止。')
        with (dest / name).open('x', encoding='utf-8', newline='\n') as f:
            f.write(value)
    print(f"已生成 {len(rows)} 条手填映射：vts_patch.json 和 apply.md。未生成模型、VTS 配置或安装内容。")


def main(argv=None):
    parser = argparse.ArgumentParser(description='校验同模型空白模板及 Core 实测范围，仅输出手填参数补丁。',
                                     allow_abbrev=False)
    parser.add_argument('model_dir', metavar='MODEL_DIR')
    parser.add_argument('--plan', required=True, metavar='PLAN_JSON')
    parser.add_argument('--probe', required=True, metavar='PROBE_REPORT_JSON')
    parser.add_argument('--template', required=True, metavar='TRUSTED_VTUBE_JSON')
    parser.add_argument('--out', required=True, metavar='NEW_MODEL_DIR', help='模型外新目录，仅含补丁和说明')
    args = parser.parse_args(argv)
    try:
        run(args)
        return 0
    except Refused as exc:
        message = str(exc)
    except package.Invalid:
        message = '包结构、文件引用、JSON 重名字段或隐私检查失败。请先核对输入及 Pillow 依赖。'
    except OSError:
        message = '目录或文件不存在、不可读写或已被占用；若写入中断，请勿使用不完整结果。'
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RuntimeError):
        message = '输入格式不受支持、缺少字段或包含非法数值。'
    print('拒绝生成：' + message, file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
