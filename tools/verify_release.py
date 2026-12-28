"""Check the distributable against the tracked skill without running the skill."""
from __future__ import annotations

import ast
import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = 'live2d-from-art'
SKILL = ROOT / 'skills' / NAME
DIST = ROOT / 'dist'
ZIP = DIST / (NAME + '.zip')
REQUIRED = {
    'SKILL.md', 'assets/trace.html', 'assets/mesh.svg', 'agents/openai.yaml',
    'scripts/vendor/autorig/LICENSE', 'scripts/run.py', 'references/setup.md',
}


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def main() -> None:
    digest = hashlib.sha256(ZIP.read_bytes()).hexdigest()
    check((DIST / 'SHA256SUMS').read_text('ascii').strip() == f'{digest}  {ZIP.name}',
          'SHA-256 mismatch')
    files = {}
    for path in SKILL.rglob('*'):
        rel = path.relative_to(SKILL).as_posix()
        check(not path.is_symlink(), 'Symlink in distribution: ' + rel)
        if path.is_dir() or '__pycache__' in path.parts:
            continue
        check(path.suffix in {'.py', '.cjs', '.md', '.html', '.svg', '.yaml'}
              or rel == 'scripts/vendor/autorig/LICENSE', 'Unexpected file: ' + rel)
        files[rel] = path
    check(REQUIRED <= set(files), 'Missing required skill files')
    with zipfile.ZipFile(ZIP) as z:
        members = z.namelist()
        check(len(set(n.casefold() for n in members)) == len(members), 'Duplicate members')
        check(set(members) == {NAME + '/' + n for n in files}, 'ZIP/source list mismatch')
        check(z.testzip() is None, 'ZIP CRC failure')
        for rel, path in files.items():
            entry = z.getinfo(NAME + '/' + rel)
            check((entry.external_attr >> 16) & 0o170000 != 0o120000, 'Link in ZIP: ' + rel)
            raw = path.read_bytes()
            check(entry.file_size == len(raw) and z.read(entry) == raw, 'Source mismatch: ' + rel)
            text = raw.decode('utf-8-sig')
            if path.suffix == '.py':
                ast.parse(text, filename=rel)
            if path.suffix == '.md':
                for ref in re.findall(r'\]\(([^)\s]+)\)', text):
                    if '://' not in ref and not ref.startswith('#'):
                        target = (path.parent / ref.split('#')[0]).resolve()
                        check(target.is_relative_to(SKILL) and target.is_file(), 'Missing reference: ' + ref)
    print(f'OK: {len(files)} files match {ZIP.name}; SHA-256 {digest}')


if __name__ == '__main__':
    main()
