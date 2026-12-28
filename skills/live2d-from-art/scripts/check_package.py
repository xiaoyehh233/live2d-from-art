#!/usr/bin/env python3
"""Offline structural checks and allowlist-only packaging for one Cubism model."""
import argparse
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata
import warnings
import zipfile
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def text(value, where):
    require(isinstance(value, str) and value.strip(), f'{where}: 需要非空字符串')
    return value


def obj(value, where):
    require(isinstance(value, dict), f'{where}: 需要 JSON 对象')
    return value


def array(value, where):
    require(isinstance(value, list), f'{where}: 需要数组')
    return value


def rows(values, where):
    for i, item in enumerate(array(values, where)):
        label = f'{where}[{i}]'
        yield label, obj(item, label)


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


# Match complete words, not substrings of normal author/parameter names.
PRIVATE = re.compile(
    r'(?:^|[. _-])(?:refs?|references?|ref\d+|references?\d+|backups?|bak|private|'
    r'secrets?|credentials?|passwords?|(?:api|private)[ _-]?keys?|tokens?|cookies?|'
    r'\.?(?:env|git|ssh)|logs?|cache|temp|tmp|psd|cmo3|can3|pem|pfx|keychain|key|crt|p12|db|sqlite|psb)(?=$|[. _-])'
    r'|参考(?:图|资料|模型)?|原画|源文件|备份|私密|密钥|密码|令牌', re.I)
DEVICE = re.compile(r'^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$) *(?:\.|$)', re.I)
SECRET = re.compile(r'password|passwd|secret|apikey|privatekey|accesstoken|refreshtoken|'
                    r'authtoken|authorization|credential|sessioncookie|^token$|^cookie$|webhookurl|clienttoken|bottoken|sessiontoken')
LOCAL = re.compile(r'^(?:[a-z]:[\\/]|\\\\|//|/(?:home|users|root|var|tmp|mnt|etc)/|file:|'
                   r'-----BEGIN [\w ]*PRIVATE KEY-----|Bearer\s+\S+)', re.I)


def relative(value, where):
    raw = text(value, where).replace('\\', '/')
    parts = []
    require(not raw.endswith(('/', '/.')), f'{where}: 文件名为空')
    for part in raw.split('/'):
        if part == '.':
            continue
        require(part and not part.startswith('.') and not part.endswith((' ', '.'))
                and not re.search(r'[<>:"|?*\x00-\x1f\ud800-\udfff]|%(?:2e|2f|5c|00)', part, re.I)
                and not DEVICE.match(part), f'{where}: 路径越界或文件名不安全')
        require(not PRIVATE.search(unicodedata.normalize('NFKC', part)), f'{where}: 禁止引用参考、备份或敏感文件')
        parts.append(part)
    require(parts, f'{where}: 路径为空')
    return '/'.join(parts)


def linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def key(name):
    return unicodedata.normalize('NFC', name).casefold()


def unique_pairs(items):
    result = {}
    for k, v in items:
        require(k not in result, 'JSON 包含重名字段')
        result[k] = v
    return result


def check_private(value, where):
    if isinstance(value, dict):
        for k, v in value.items():
            if v and SECRET.search(re.sub('[^a-z]', '', k.lower())):
                raise Invalid(f'{where}: 检出疑似凭据字段，请在独立副本中清理')
            check_private(v, where)
    elif isinstance(value, list):
        for v in value:
            check_private(v, where)
    elif isinstance(value, str):
        require(not LOCAL.match(value.strip()), f'{where}: 疑似本机路径或私密信息')
    elif isinstance(value, float):
        require(math.isfinite(value), f'{where}: 非有限数字')


def check_extra_refs(value):
    """Even ignored extension fields must not carry traversal into a shared JSON."""
    if isinstance(value, dict):
        for child in value.values():
            check_extra_refs(child)
    elif isinstance(value, list):
        for child in value:
            check_extra_refs(child)
    elif isinstance(value, str) and value:
        relative(value, 'FileReferences')


def check_image(data, where, icon=False):
    try:
        from PIL import Image
    except ImportError:
        raise Invalid('需要 Pillow：请在当前 Python 环境安装 Pillow') from None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                require(image.format in (('PNG', 'JPEG') if icon else ('PNG',)),
                        f'{where}: 图像格式不符')
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()  # verify alone does not decode the image pixels.
                check_private(image.info, where)
                require(not image.getexif().get(34853), f'{where}: 图像含 GPS 元数据')
    except Invalid:
        raise
    except Exception:
        raise Invalid(f'{where}: 图像无法完整解码或超过 Pillow 安全限制') from None


SUFFIXES = {'model': ('.model3.json',), 'vts': ('.vtube.json',), 'moc': ('.moc3',),
            'texture': ('.png',), 'icon': ('.png', '.jpg', '.jpeg'),
            'sound': ('.wav', '.ogg', '.mp3')}


class Check:
    def __init__(self, root, archive):
        self.root, self.archive = root, archive
        self.files = {}
        self.types = Counter()
        self.warnings = []
        self.params, self.used = set(), set()
        self.groups, self.driven = set(), set()
        self.prefix = ''
        self.vts_index = None

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def locate(self, name, where):
        path = self.root
        try:
            for component in name.split('/'):
                path = path / component
                require(not linked(path), f'{where}: 不允许链接或重解析点')
            info = path.stat()
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and path.resolve(strict=True).is_relative_to(self.root),
                    f'{where}: 不是目录内的独立文件')
        except OSError:
            raise Invalid(f'{where}: 文件缺失或不可读 ({name})') from None
        return path

    def asset(self, value, role, where):
        name = relative(value, where)
        require(name.lower().endswith(SUFFIXES.get(role, ('.json',))), f'{where}: 文件类型不符')
        existing = self.files.get(key(name))
        if existing:
            old, kind, result = existing
            require(name == old and (role == kind or {role, kind} == {'icon', 'texture'}),
                    f'{where}: 文件名大小写、规范化或用途冲突')
            return result
        path = self.locate(name, where)
        data = path.read_bytes()
        result = None
        if role == 'moc':
            require(data.startswith(b'MOC3') and len(data) > 4, f'{where}: MOC3 基础签名错误或文件截断')
        elif role in ('texture', 'icon'):
            check_image(data, where, role == 'icon')
        elif role == 'sound':
            require((data.startswith(b'RIFF') and data[8:12] == b'WAVE') or data.startswith((b'OggS', b'ID3'))
                    or (len(data) > 1 and data[0] == 255 and data[1] & 224 == 224), f'{where}: 音频头不符')
        else:
            try:
                result = obj(json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique_pairs), where)
            except (UnicodeError, json.JSONDecodeError):
                raise Invalid(f'{where}: 无效的 UTF-8 JSON ({name})') from None
            check_private(result, where)
            if role in ('motion', 'expression', 'display', 'pose', 'userdata'):
                field = {'motion': 'Curves', 'expression': 'Parameters', 'display': 'Parameters',
                         'pose': 'Groups', 'userdata': 'UserData'}[role]
                items = array(result.get(field), f'{where}.{field}')
                if role in ('motion', 'expression', 'display'):
                    for label, row in rows(items, f'{where}.{field}'):
                        if role == 'motion' and row.get('Target') != 'Parameter':
                            continue
                        ident = text(row.get('Id'), label + '.Id')
                        if role == 'display':
                            if ident in self.params:
                                self.warn('DisplayInfo 存在重复参数 ID')
                            self.params.add(ident)
                        else:
                            self.used.add(ident)
        if self.archive is not None:
            # Never reopen a validated pathname while building the archive.
            self.archive.writestr(f'{self.prefix}/{name}', data)
        self.files[key(name)] = name, role, result
        self.types[role] += 1
        return result

    def physics(self, doc):
        meta = obj(doc.get('Meta', {}), 'Physics.Meta')
        counts = Counter()
        for label, group in rows(doc.get('PhysicsSettings'), 'PhysicsSettings'):
            ident = text(group.get('Id'), label + '.Id')
            require(ident not in self.groups, label + ': 物理分组 ID 重复')
            self.groups.add(ident)
            vertices = array(group.get('Vertices'), label + '.Vertices')
            require(all(isinstance(v, dict) for v in vertices), label + ': 无效的物理顶点')
            counts['VertexCount'] += len(vertices)
            inputs, outputs = set(), set()
            for side, field, targets in [('Input', 'Source', inputs), ('Output', 'Destination', outputs)]:
                items = array(group.get(side), label + '.' + side)
                counts['Total' + side + 'Count'] += len(items)
                if not items:
                    self.warn(f'{label}: {side} 为空，请确认分组用途')
                for pos, row in rows(items, label + '.' + side):
                    ref = obj(row.get(field), pos + '.' + field)
                    require(ref.get('Target', 'Parameter') == 'Parameter', pos + ': 目标应为 Parameter')
                    param = text(ref.get('Id'), pos + '.' + field + '.Id')
                    self.used.add(param)
                    if side == 'Output':
                        index = row.get('VertexIndex')
                        require(type(index) is int and 0 < index < len(vertices), pos + ': VertexIndex 越界')
                        if param in self.driven:
                            self.warn(pos + ': 多个物理输出写入同一参数，请复核混合权重和顺序')
                        self.driven.add(param)
                    targets.add(param)
            if inputs & outputs:
                self.warn(label + ': 同一组读写相同参数，请复核反馈')
        counts['PhysicsSettingCount'] = len(self.groups)
        for field in ('PhysicsSettingCount', 'TotalInputCount', 'TotalOutputCount', 'VertexCount'):
            if field in meta:
                require(type(meta[field]) is int and meta[field] == counts[field], f'Physics.Meta.{field}: 数量不符')
        if 'PhysicsDictionary' in meta:
            ids = [text(r.get('Id'), k + '.Id') for k, r in rows(meta['PhysicsDictionary'], 'PhysicsDictionary')]
            if set(ids) != self.groups or len(set(ids)) != len(ids):
                self.warn('PhysicsDictionary 与物理分组 ID 不完全一致')

    def model(self, name):
        doc = self.asset(name, 'model', 'model3')
        require(doc.get('Version') == 3, 'model3.Version 应为 3')
        refs = obj(doc.get('FileReferences'), 'FileReferences')
        self.asset(refs.get('Moc'), 'moc', 'Moc')
        textures = array(refs.get('Textures'), 'Textures')
        require(textures, 'Textures 不能为空')
        for i, value in enumerate(textures):
            self.asset(value, 'texture', f'Textures[{i}]')
        optional = {'Physics': 'physics', 'DisplayInfo': 'display', 'UserData': 'userdata', 'Pose': 'pose'}
        for field, role in optional.items():
            if field in refs:
                data = self.asset(refs[field], role, field)
                if role == 'physics':
                    self.physics(data)
        for k, row in rows(refs.get('Expressions', []), 'Expressions'):
            self.asset(row.get('File'), 'expression', k + '.File')
        for i, entries in enumerate(obj(refs.get('Motions', {}), 'Motions').values()):
            for k, row in rows(entries, f'Motions#{i}'):
                self.asset(row.get('File'), 'motion', k + '.File')
                if row.get('Sound') not in (None, ''):
                    self.asset(row['Sound'], 'sound', k + '.Sound')
        for k, group in rows(doc.get('Groups', []), 'Groups'):
            if group.get('Target') == 'Parameter':
                for ident in array(group.get('Ids'), k + '.Ids'):
                    self.used.add(text(ident, k + '.Ids'))
        extra = refs.keys() - optional.keys() - {'Moc', 'Textures', 'Expressions', 'Motions'}
        if extra:
            check_extra_refs([refs[k] for k in extra])
            self.warn('有未识别的 model3 引用字段，未追随或打包；请人工核对')

    def vts_asset(self, value, role, where):
        # VTS can store a basename, even when the Cubism entry includes a folder.
        name = relative(value, where)
        if '/' not in name and role in ('motion', 'expression'):
            if self.vts_index is None:
                self.vts_index = defaultdict(list)
                for folder, dirs, files in os.walk(self.root):
                    for item in dirs[:]:
                        try:
                            relative(item, 'VTS')
                            if not linked(Path(folder) / item):
                                continue
                        except (Invalid, OSError):
                            pass
                        dirs.remove(item)
                    for item in files:
                        if item.lower().endswith('.json'):
                            self.vts_index[key(item)].append((Path(folder) / item).relative_to(self.root).as_posix())
            matches = self.vts_index[key(name)]
            require(len(matches) == 1, where + ': VTS 文件名缺失或不唯一，请用明确相对路径')
            name = matches[0]
        self.asset(name, role, where)

    def vts(self, name, model):
        doc = self.asset(name, 'vts', 'VTS')
        refs = obj(doc.get('FileReferences'), 'VTS.FileReferences')
        require(key(relative(refs.get('Model'), 'VTS.Model')) == key(model), 'VTS.Model 未指向本模型')
        for field in ('Icon', 'IdleAnimation', 'IdleAnimationWhenTrackingLost'):
            if refs.get(field) not in (None, ''):
                self.vts_asset(refs[field], 'icon' if field == 'Icon' else 'motion', 'VTS.' + field)
        extra = refs.keys() - {'Icon', 'Model', 'IdleAnimation', 'IdleAnimationWhenTrackingLost'}
        if extra:
            check_extra_refs([refs[k] for k in extra])
            self.warn('有未识别的 VTS 引用字段，未追随或打包；请人工核对')
        outputs = set()
        settings = array(doc.get('ParameterSettings'), 'ParameterSettings')
        if not settings:
            self.warn('VTS 未配置输入映射')
        for k, row in rows(settings, 'ParameterSettings'):
            if row.get('IsActive') is False:
                continue
            out = text(row.get('OutputLive2D'), k + '.OutputLive2D')
            if not (row.get('UseBlinking') or row.get('UseBreathing')) or row.get('Input'):
                text(row.get('Input'), k + '.Input')
            if out in outputs:
                self.warn(k + ': 多个 VTS 输入写入同一参数，请复核叠加效果')
            if out in self.driven:
                self.warn(k + ': VTS 与物理同时写入同一参数，请复核优先级')
            outputs.add(out)
            self.used.add(out)
            for side in ('Input', 'Output'):
                lo, hi = side + 'RangeLower', side + 'RangeUpper'
                if lo in row or hi in row:
                    require(number(row.get(lo)) and number(row.get(hi)), k + ': 映射区间无效')
                    if row[lo] == row[hi]:
                        self.warn(k + ': 映射区间为常量，请确认')
        custom = obj(doc.get('PhysicsCustomizationSettings', {}), 'PhysicsCustomizationSettings')
        for field, values in custom.items():
            if field.endswith('PerPhysicsGroup'):
                for k, row in rows(values, 'PerPhysicsGroup'):
                    if row.get('ID', row.get('Id')) not in self.groups:
                        self.warn('VTS 物理自定义项包含未匹配的分组 ID')
        ids, chords = set(), set()
        for k, row in rows(doc.get('Hotkeys', []), 'Hotkeys'):
            action = text(row.get('Action'), k + '.Action').casefold()
            ident = row.get('HotkeyID')
            if ident:
                require(text(ident, k + '.HotkeyID') not in ids, k + ': HotkeyID 重复')
                ids.add(ident)
            file = row.get('File')
            if file:
                file = relative(file, k + '.File')
            if action in ('toggleexpression', 'setexpression', 'triggerexpression'):
                self.vts_asset(file, 'expression', k + '.File')
            elif action in ('triggeranimation', 'changeidleanimation', 'playanimation'):
                self.vts_asset(file, 'motion', k + '.File')
            elif file and file.lower().endswith(('.exp3.json', '.motion3.json')):
                self.vts_asset(file, 'expression' if file.lower().endswith('.exp3.json') else 'motion', k + '.File')
            elif file:
                self.warn(k + ': 非模型热键资源未纳入 ZIP')
            if obj(row.get('SoundConfig', {}), k + '.SoundConfig').get('SoundActive'):
                self.warn('VTS 外部热键音效未纳入 ZIP')
            triggers = obj(row.get('Triggers', {}), k + '.Triggers')
            chord = tuple(sorted(str(triggers[t]).casefold() for t in ('Trigger1', 'Trigger2', 'Trigger3')
                                 if triggers.get(t) and triggers[t] != 'None'))
            if chord and row.get('IsActive', True):
                if chord in chords:
                    self.warn(k + ': 多个启用的 VTS 热键使用同一组合键，请确认是否联动')
                chords.add(chord)
        self.types['vts_inputs'] = len(settings)
        self.types['hotkeys'] = len(doc.get('Hotkeys', []))

    def run(self, require_vts):
        require(self.root.is_dir(), 'MODEL_DIR 必须是模型根目录')
        names = [p.name for p in self.root.iterdir() if not p.name.startswith('.')]
        models = [s for s in names if s.lower().endswith('.model3.json')]
        require(len(models) == 1, '根目录必须恰有一个 *.model3.json')
        self.prefix = relative(models[0][:-len('.model3.json')], '模型名')
        self.model(models[0])
        configs = [s for s in names if s.lower().endswith('.vtube.json')]
        require(len(configs) <= 1, '存在多个 *.vtube.json，请在独立副本中仅保留匹配项')
        require(configs or not require_vts, '要求 VTS 但缺少 *.vtube.json')
        if configs:
            self.vts(configs[0], models[0])
        self.types['physics_groups'] = len(self.groups)
        self.types['physics_output_parameters'] = len(self.driven)
        if self.params and self.used - self.params:
            self.warn(f'有 {len(self.used - self.params)} 个参数未列入 DisplayInfo；以 Core 为准')


@contextmanager
def atomic(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        tmp = Path(fp.name)
    try:
        yield tmp
        # 新建而不是替换旧分享包，同一卷上用硬链接原子发布。
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def output_path(path, root):
    if path is None:
        return None
    require(path.name and not path.is_symlink() and not (path.exists() and linked(path)), '输出不能是链接')
    dest = path.resolve()
    require(not dest.is_relative_to(root) and not root.is_relative_to(dest), '输出须在模型目录之外')
    require(not dest.exists(), '目标已存在，请使用新的 ZIP 或报告名')
    require(':' not in dest.name and not DEVICE.match(dest.name) and not dest.name.endswith(('.', ' ')), '输出名不安全')
    return dest


def main():
    parser = argparse.ArgumentParser(description='离线检查一个 Live2D 成品，可选生成最小分享包；不替代 Core。')
    parser.add_argument('MODEL_DIR', type=Path)
    parser.add_argument('--zip', type=Path, metavar='FILE', help='模型目录外的 ZIP')
    parser.add_argument('--report', type=Path, metavar='FILE', help='模型目录外的 UTF-8 JSON 报告')
    parser.add_argument('--require-vts', action='store_true', help='要求根目录含匹配的 VTS 配置')
    args = parser.parse_args()
    report = {'ok': False, 'core_verified': False, 'zip_created': False, 'errors': [], 'warnings': []}
    output = check = None
    try:
        root = args.MODEL_DIR.resolve()
        dest = output_path(args.zip, root)
        target = output_path(args.report, root)
        require(not target or dest != target, '--zip 和 --report 不能指向同一文件')
        output = target
        with atomic(dest) if dest else nullcontext() as tmp:
            with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) if tmp else nullcontext() as archive:
                check = Check(root, archive)
                check.run(args.require_vts)
        report.update(ok=True, zip_created=bool(dest))
    except Invalid as exc:
        report['errors'].append(str(exc))
    except (OSError, RuntimeError, ValueError, TypeError, OverflowError, zipfile.LargeZipFile) as exc:
        report['errors'].append(f'无法处理输入或输出，请检查文件结构、权限及空间 ({type(exc).__name__})')
    if check:
        report.update(warnings=check.warnings, counts=dict(check.types), file_count=len(check.files),
                      files=sorted(record[0] for record in check.files.values()))
    if output:
        try:
            with atomic(output) as tmp:
                tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        except (OSError, ValueError):
            report['errors'].append('无法保存 JSON 报告')
            report['ok'] = False
    for kind in ('errors', 'warnings'):
        for message in report[kind]:
            print(f'{kind}: {message}', file=sys.stderr)
    print('PASS' if report['ok'] else 'FAIL', f"| 已检查 {report.get('file_count', 0)} 个文件",
          '| ZIP 已生成' if report['zip_created'] else '| 未生成 ZIP', '| 未运行 Core，仍须运行时验收')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
