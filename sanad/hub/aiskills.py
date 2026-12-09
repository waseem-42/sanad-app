"""The user's local SKILL.md library. Discovery is read-only; copying is explicit."""
import ast
import copy
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

import config
# passwords, card / bank / ID numbers and API keys are never shown (was brainbox._SECRET)
_SECRET = re.compile(r"password|passcode|\bpin\b|iban|swift|cvv|card number|national id|iqama|passport (?:no|number)|"
                     r"gsk_|sk-ant-|ghp_|github_pat_|-----BEGIN|\b(?:\d[ -]?){13,19}\b", re.I)

MAX_FILES = 500


def _backup_dir():
    import me                   # me.BACKUP_DIR: tests point it at a temp folder
    return me.BACKUP_DIR / 'skills'


MAX_BYTES = 25 * 1024 * 1024
_cache = None
_lock = threading.RLock()


def ROOTS():
    """Resolve profiles and projects when requested, without creating any folders."""
    home = Path.home()
    rows = [dict(id='claude:' + name, label=f'Claude ({name})', agent='claude',
                 path=Path(path) / 'skills', project=False, install=True)
            for name, path in config.CLAUDE_PROFILES.items() if Path(path).is_dir()]
    for rid, label, rel, installable in (
            ('codex', 'Codex', '.codex/skills', True),
            ('agents', 'Agents', '.agents/skills', True),
            ('gemini', 'Gemini', '.gemini/skills', False),
            ('antigravity', 'Antigravity', '.gemini/antigravity/skills', True)):
        path = home / rel
        if path.parent.is_dir():
            rows.append(dict(id=rid, label=label, agent=rid, path=path, project=False, install=installable))
    projects = Path(config.PROJECTS_DIR)
    if projects.is_dir() and not _linked(projects):
        for p in sorted(projects.iterdir()):
            if p.name.startswith('.') or _linked(p) or not p.is_dir():
                continue
            path = p / '.claude' / 'skills'
            if path.is_dir():
                rows.append(dict(id='project:' + p.name, label='Project: ' + p.name, agent='claude',
                                 path=path, project=True, install=False))
    return rows


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_file_attributes', 0) & 0x400)


def _safe_path(path):
    """Reject junctions as well as symlinks, including a redirected skills root."""
    return all(not _linked(p) for p in (path, *path.parents) if p.exists() or p.is_symlink())


def _secret_name(path):
    name = path.name.lower()
    return (name == '.env' or name.startswith('.env.') or name.endswith('.key')
            or 'token' in name or 'secret' in name or name.startswith('credentials'))


def _slug(name):
    return re.sub(r'[^\w-]+', '-', name.casefold(), flags=re.UNICODE).strip('-') or 'skill'


def _clean(text):
    return '\n'.join('[hidden]' if _SECRET.search(line) else line for line in text.splitlines())


def _front(text, fallback):
    lines = text.lstrip('\ufeff').splitlines()
    values = {}
    if lines and lines[0].strip() == '---':
        i = 1
        while i < len(lines) and lines[i].strip() not in ('---', '...'):
            match = re.match(r'^(name|description):\s*(.*)$', lines[i])
            i += 1
            if not match:
                continue
            key, value = match.groups()
            if not value or value in ('>', '>-', '>+', '|', '|-', '|+'):
                block = []
                while i < len(lines) and (not lines[i].strip() or lines[i][0].isspace()):
                    block.append(lines[i].strip())
                    i += 1
                value = ' '.join(block)
            elif value.startswith("'") and value.endswith("'"):
                value = value[1:-1].replace("''", "'")
            elif value.startswith('"') and value.endswith('"'):
                try:
                    value = ast.literal_eval(value)
                except (ValueError, SyntaxError):
                    value = value[1:-1]
            else:
                value = re.split(r'\s+#', value, maxsplit=1)[0]
            values[key] = ' '.join(str(value).split())
    name = values.get('name') or fallback
    if _SECRET.search(name):
        name = 'Hidden skill'
    description = values.get('description', '')
    return name, ('[hidden]' if _SECRET.search(description) else description)[:300]


def _icon(name, description):
    text = (name + ' ' + description).lower()
    for words, icon in ((('video', 'hyperframes'), 'video'), (('design', 'frontend', 'ui'), 'image'),
                        (('graph',), 'brain'), (('audio', 'music'), 'music'),
                        (('code', 'cli'), 'code'), (('web', 'browser'), 'globe')):
        if any(word in text for word in words):
            return icon
    return 'spark'


def _tree(folder, strict=False, limited=True):
    """Only regular files; never follow links or read secret-named files."""
    files, skipped, total, count = [], [], 0, 0
    for base, dirs, names in os.walk(folder, followlinks=False):
        for name in sorted(dirs + names):
            path = Path(base) / name
            if _linked(path):
                if strict:
                    raise ValueError('Skills containing links or junctions cannot be copied.')
                if name in dirs:
                    dirs.remove(name)
                continue
            if any(_secret_name(p) for p in (path, *path.relative_to(folder).parents) if p.name):
                skipped.append(path.relative_to(folder).as_posix())
                continue
            if path.is_file():
                size = path.stat().st_size
                count += 1
                total += size
                if limited and (count > MAX_FILES or total > MAX_BYTES):
                    raise ValueError('A skill may contain at most 500 files and 25 MB.')
                files.append((path, size))
        dirs.sort()
    return sorted(files), skipped


def _source(row):
    path = Path(row['where'][0]['path'])
    if not _safe_path(path) or not path.is_dir() or _linked(path / 'SKILL.md'):
        raise ValueError('This skill is no longer available as a regular folder.')
    return path


def scan():
    global _cache
    roots = ROOTS()
    key = tuple((r['id'], str(r['path'])) for r in roots)
    with _lock:
        if _cache and _cache[0] == key and time.monotonic() - _cache[1] < 60:
            return copy.deepcopy(_cache[2])
        groups, hashes = {}, {}
        for root in roots:
            folder = Path(root['path'])
            if not folder.is_dir() or not _safe_path(folder):
                continue
            for path in sorted(folder.iterdir()):
                if path.name.startswith('.') or _linked(path) or not path.is_dir():
                    continue
                skill = path / 'SKILL.md'
                if not skill.is_file() or _linked(skill):
                    continue
                try:
                    with skill.open(encoding='utf-8', errors='replace') as stream:
                        name, description = _front(stream.read(40000), path.name)
                    files, _ = _tree(path, limited=False)
                    digest = hashlib.sha256()
                    for file, size in files:
                        digest.update(file.relative_to(path).as_posix().encode())
                        digest.update(b'\0')
                        with file.open('rb') as stream:
                            for block in iter(lambda: stream.read(65536), b''):
                                digest.update(block)
                    signature = digest.hexdigest()
                except (OSError, ValueError):
                    continue
                group = name.casefold()
                if group not in groups:
                    sid = _slug(name)
                    if any(r['id'] == sid for r in groups.values()):
                        sid += '-' + hashlib.sha256(group.encode()).hexdigest()[:8]
                    groups[group] = dict(id=sid, name=name, description=description,
                                         icon=_icon(name, description), where=[], project=False)
                    hashes[group] = signature
                row = groups[group]
                row['project'] = row['project'] or root['project']
                row['where'].append(dict(root=root['id'], label=root['label'], agent=root['agent'],
                                         path=str(path), files=len(files), bytes=sum(s for _, s in files),
                                         same=signature == hashes[group]))
        rows = sorted(groups.values(), key=lambda r: r['name'].casefold())
        _cache = key, time.monotonic(), rows
        return copy.deepcopy(rows)


def _find(sid):
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError('Choose an AI skill by name.')
    rows = scan()
    matches = [r for r in rows if sid.casefold() in (r['id'].casefold(), r['name'].casefold())]
    if len(matches) != 1:
        raise ValueError('Unknown or ambiguous AI skill. List the skills and choose a name.')
    return matches[0]


def read(sid):
    row = _find(sid)
    path = _source(row)
    files, _ = _tree(path)
    with (path / 'SKILL.md').open(encoding='utf-8', errors='replace') as stream:
        text = _clean(stream.read(40000))[:40000]
    return dict(skill=row, text=text, files=[dict(path=p.relative_to(path).as_posix(), bytes=s)
                                            for p, s in files if p != path / 'SKILL.md'][:200])


def targets():
    return [dict(id=r['id'], label=r['label']) for r in ROOTS()
            if r['install'] and _safe_path(Path(r['path']))]


def listing():
    return '\n'.join('- ' + r['name'] + ': ' + r['description'] for r in scan()) or 'No AI skills found.'


def install(sid, target, overwrite=False):
    """Stage a safe copy first; keep the complete previous folder when replacing it."""
    global _cache
    with _lock:
        try:
            row = _find(sid)
            roots = [r for r in ROOTS() if r['install'] and target in (r['id'], r['label'])]
            if len(roots) != 1:
                raise ValueError('Unknown install target. Choose an installed AI profile.')
            source = _source(row)
            root = Path(roots[0]['path'])
            dest = root / source.name
            if not _safe_path(dest):
                raise ValueError('The destination must not contain links or junctions.')
            if source.resolve() == dest.resolve():
                raise ValueError('This skill is already in that profile.')
            if dest.exists() and not overwrite:
                raise ValueError('This skill is already there. Choose overwrite to back it up and replace it.')
            if dest.exists() and not dest.is_dir():
                raise ValueError('The destination is not a skill folder.')
            files, skipped = _tree(source, strict=True)
            if dest.exists():
                _tree(dest, strict=True)
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.sanad-skill-', dir=root) as staging:
                staged = Path(staging) / source.name
                staged.mkdir()
                for file, _ in files:
                    to = staged / file.relative_to(source)
                    to.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(file, to)
                backup = None
                if dest.exists():
                    backup = _backup_dir() / (time.strftime('%Y%m%d-%H%M%S')
                              + '-' + str(time.time_ns()) + '-' + source.name)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dest), str(backup))
                try:
                    staged.replace(dest)
                except OSError:
                    if backup is not None and not dest.exists():
                        shutil.move(str(backup), str(dest))
                    raise
            _cache = None
            text = 'Copied ' + row['name'] + ' to ' + roots[0]['label'] + '.'
            if backup is not None:
                text += ' The previous folder was backed up in Brain backups.'
            if skipped:
                text += f' Skipped {len(skipped)} secret-named files or folders.'
            return dict(ok=True, text=text)
        except ValueError as exc:
            return dict(ok=False, text=str(exc))
        except OSError:
            return dict(ok=False, text='Could not copy the skill. Check folder permissions and retry.')
