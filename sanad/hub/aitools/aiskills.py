"""The user's local SKILL.md library. Discovery is read-only; copying is explicit.

Skills library (2026-12-10, user: "a place where I can put all of my skills so I can call them for any AI"): one
folder, `sanad/data/me/skills/` (library_dir(), follows me.DIR so tests use a temp folder), is the home of every skill.
Add one (install(sid, 'library')), Add all (collect()), or write a new one (create()). Each AI switched on
(connect()) gets a copy of the whole library in its own skills folder, kept current by sync() (after every library
change and every Brain scan). Sanad only replaces or removes copies it placed itself and nobody changed since
(`.sanad-sync.json` in the library keeps their fingerprints); a skill of the same name the user keeps there is left
alone. Other AIs: Sanad's MCP (sanad_skills / sanad_skill) or "Copy the whole skill" for a chat AI."""
import ast
import copy
import hashlib
import json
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
    from jarvis import me                   # me.BACKUP_DIR: tests point it at a temp folder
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


# ------------------------------------------------------------------ the skills library (one home for every skill)
LIBRARY = dict(id='library', label='My skills library', agent='sanad', project=False, install=True)
STATE = '.sanad-sync.json'          # in the library: which AIs use it + fingerprints of the copies Sanad placed


def library_dir():
    from jarvis import me                   # me.DIR: tests and the eval point it at a temp folder
    return Path(me.DIR) / 'skills'


def _all_roots():
    """The library first (it wins as the source of a skill), then every AI profile and project."""
    return [dict(LIBRARY, path=library_dir())] + ROOTS()


def _fingerprint(path):
    """(files, sha256 of every file's name and bytes): equal fingerprints = the same skill."""
    files, _ = _tree(path, limited=False)
    digest = hashlib.sha256()
    for file, size in files:
        digest.update(file.relative_to(path).as_posix().encode())
        digest.update(b'\0')
        with file.open('rb') as stream:
            for block in iter(lambda: stream.read(65536), b''):
                digest.update(block)
    return files, digest.hexdigest()


def _state():
    try:
        data = json.loads((library_dir() / STATE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    connected = [x for x in data.get('connected') or [] if isinstance(x, str)]
    synced = data.get('synced') if isinstance(data.get('synced'), dict) else {}
    return dict(connected=list(dict.fromkeys(connected)),
                synced={k: {n: r for n, r in v.items() if isinstance(r, dict) and isinstance(r.get('sig'), str)}
                        for k, v in synced.items() if isinstance(v, dict)})


def _save_state(state):
    folder = library_dir()
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (STATE + '.tmp')
    tmp.write_text(json.dumps(state, indent=1), encoding='utf-8')
    tmp.replace(folder / STATE)


def _library_skills():
    """{folder name: folder} of every skill in the library (regular folders with a SKILL.md only)."""
    folder = library_dir()
    if not folder.is_dir() or not _safe_path(folder):
        return {}
    return {p.name: p for p in sorted(folder.iterdir())
            if not p.name.startswith('.') and not _linked(p) and p.is_dir()
            and (p / 'SKILL.md').is_file() and not _linked(p / 'SKILL.md')}


def _place(source, dest, backup_old=False):
    """Copy a skill folder to dest through a staged folder; an old dest is backed up or deleted."""
    files, skipped = _tree(source, strict=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.sanad-skill-', dir=dest.parent) as staging:
        staged = Path(staging) / dest.name
        staged.mkdir()
        for file, _ in files:
            to = staged / file.relative_to(source)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, to)
        old = None
        if dest.exists():
            old = (_backup_dir() if backup_old else Path(staging)) / (
                time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns()) + '-' + dest.name)
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest), str(old))
        try:
            staged.replace(dest)
        except OSError:
            if old is not None and not dest.exists():
                shutil.move(str(old), str(dest))
            raise
    return skipped


def _remove_copy(dest, record):
    """Delete a copy Sanad placed, only while it is still exactly what Sanad put there."""
    try:
        if record.get('ours') and dest.is_dir() and not _linked(dest) and _fingerprint(dest)[1] == record['sig']:
            shutil.rmtree(dest)
            return True
    except (OSError, ValueError):
        pass
    return False


def sync(only=None):
    """Bring every connected AI's skills folder up to date with the library. Returns counts + what was kept."""
    global _cache
    with _lock:
        state, lib = _state(), _library_skills()
        sigs = {}
        for name, path in lib.items():
            try:
                sigs[name] = _fingerprint(path)[1]
            except (OSError, ValueError):
                continue
        roots = {r['id']: r for r in ROOTS() if r['install']}
        out = dict(copied=0, updated=0, removed=0, kept=[], ais=0)
        for tid in state['connected']:
            root = roots.get(tid)
            if (only and tid != only) or not root:
                continue
            folder = Path(root['path'])
            if not _safe_path(folder):
                out['kept'].append(root['label'] + ' (its skills folder is a link)')
                continue
            out['ais'] += 1
            rec = state['synced'].setdefault(tid, {})
            for name, sig in sigs.items():
                dest, had = folder / name, rec.get(name)
                try:
                    if not dest.exists() and not dest.is_symlink():
                        _place(lib[name], dest)
                        rec[name] = dict(sig=sig, ours=True)
                        out['copied'] += 1
                    elif _linked(dest) or not dest.is_dir():
                        out['kept'].append(f'{name} in {root["label"]}')
                    else:
                        now = _fingerprint(dest)[1]
                        if now == sig:              # already the same (maybe the user's own): follow the library
                            rec[name] = dict(sig=sig, ours=bool(had and had.get('ours')))
                        elif had and had['sig'] == now:     # untouched since Sanad's last copy: update it
                            _place(lib[name], dest, backup_old=not had.get('ours'))
                            rec[name] = dict(sig=sig, ours=had.get('ours', False))
                            out['updated'] += 1
                        else:                       # the user's own skill of that name, or changed there: keep it
                            out['kept'].append(f'{name} in {root["label"]}')
                except (OSError, ValueError):
                    out['kept'].append(f'{name} in {root["label"]}')
            for name in [n for n in rec if n not in sigs]:        # taken out of the library
                if _remove_copy(folder / name, rec[name]):
                    out['removed'] += 1
                rec.pop(name)
        try:
            _save_state(state)
        except OSError:
            pass
        _cache = None
        return out


def _sync_note(r):
    if not r['ais']:
        return ''
    bits = [f'{n} {w}' for n, w in ((r['copied'], 'copied'), (r['updated'], 'updated'), (r['removed'], 'removed')) if n]
    text = ' The AIs that use your library: ' + (', '.join(bits) if bits else 'already up to date') + '.'
    if r['kept']:
        text += (f" Left {len(r['kept'])} alone because that AI has its own different version: "
                 + ', '.join(r['kept'][:5]) + ('…' if len(r['kept']) > 5 else '') + '.')
    return text


def _target(target):
    norm = lambda v: re.sub(r'[^\w]+', ' ', re.sub(r'\b(?:my|the|profile|ai)\b', '', str(v).casefold())).strip()
    rows = [r for r in ROOTS() if r['install'] and _safe_path(Path(r['path']))]
    found = [r for r in rows if norm(target) and norm(target) in (norm(r['id']), norm(r['label']))]
    if len(found) != 1:
        raise ValueError('Choose an AI: ' + ', '.join(r['label'] for r in rows) + '.')
    return found[0]


def connect(target):
    """Switch the library on for an AI: copy every library skill into its skills folder and keep it current."""
    with _lock:
        try:
            root = _target(target)
            state = _state()
            if root['id'] not in state['connected']:
                state['connected'].append(root['id'])
                _save_state(state)
            r = sync(only=root['id'])
            return dict(ok=True, text=f"{root['label']} now uses your skills library." + _sync_note(r))
        except ValueError as exc:
            return dict(ok=False, text=str(exc))
        except OSError:
            return dict(ok=False, text='Could not reach the skills library folder. Check its permissions.')


def disconnect(target):
    """Switch it off: remove the copies Sanad placed there (unchanged ones only); the library keeps every skill."""
    global _cache
    with _lock:
        try:
            root = _target(target)
            state = _state()
            rec = state['synced'].pop(root['id'], {})
            state['connected'] = [x for x in state['connected'] if x != root['id']]
            removed = sum(_remove_copy(Path(root['path']) / n, r) for n, r in rec.items())
            _save_state(state)
            _cache = None
            return dict(ok=True, text=f"{root['label']} no longer uses your skills library. Removed {removed} "
                                      f"cop{'y' if removed == 1 else 'ies'} Sanad had put there; its own skills "
                                      "and your library are untouched.")
        except ValueError as exc:
            return dict(ok=False, text=str(exc))
        except OSError:
            return dict(ok=False, text='Could not reach the skills library folder. Check its permissions.')


def collect():
    """Add all: copy every skill found on this PC into the library (skills that only live inside one project stay
    there; a name already in the library is kept)."""
    global _cache
    with _lock:
        lib = library_dir()
        added, have, failed = [], set(_library_skills()), 0
        for row in scan():
            where = [w for w in row['where'] if w['root'] == LIBRARY['id']]
            outside = [w for w in row['where'] if not w['root'].startswith('project:')]
            if where or not outside:
                continue
            src = Path(outside[0]['path'])
            if src.name in have:
                continue
            try:
                if not _safe_path(src) or not src.is_dir():
                    raise ValueError
                _place(src, lib / src.name)
                have.add(src.name)
                added.append(row['name'])
            except (OSError, ValueError):
                failed += 1
        _cache = None
        text = (f"Added {len(added)} skill{'s' if len(added) != 1 else ''} to your library"
                + (': ' + ', '.join(added[:8]) + ('…' if len(added) > 8 else '') if added else '') + '.'
                if added else 'Every skill on this PC is already in your library.')
        if failed:
            text += f' {failed} could not be copied (links inside, or too big).'
        return dict(ok=True, text=text + _sync_note(sync()), added=added)


def create(name, description, text):
    """Write a new skill into the library: <name>/SKILL.md with the front matter every agent reads."""
    global _cache
    name, description, text = (str(x or '').strip() for x in (name, description, text))
    description = ' '.join(description.split()) or ' '.join(text.split('\n', 1)[0].split())[:200]
    if not name or not text:
        return dict(ok=False, text='A new skill needs a name and its instructions.')
    if len(name) > 64 or len(description) > 300 or len(text) > 40000:
        return dict(ok=False, text='Keep the name under 64 letters, the "when to use it" under 300 and the '
                                   'instructions under 40,000.')
    if any(_SECRET.search(x) for x in (name, description, text)):
        return dict(ok=False, text='This looks like it holds a password, key or card number. Skills are copied to '
                                   'other AIs, so take it out first.')
    slug = _slug(name)[:64]
    with _lock:
        folder, rows = library_dir() / slug, scan()
        if folder.exists() or slug in {s['id'] for s in rows} | {_slug(s['name']) for s in rows}:
            return dict(ok=False, text=f'A skill called {slug} already exists. Choose another name.')
        try:
            folder.parent.mkdir(parents=True, exist_ok=True)
            folder.mkdir()
            (folder / 'SKILL.md').write_text(f'---\nname: {slug}\ndescription: {json.dumps(description, ensure_ascii=False)}'
                                             f'\n---\n\n{text}\n', encoding='utf-8')
        except OSError:
            return dict(ok=False, text='Could not write the skill. Check the library folder permissions.')
        _cache = None
        return dict(ok=True, text=f'Added {slug} to your skills library.' + _sync_note(sync()), id=slug)


def remove(sid):
    """Take a skill out of the library (the folder goes to Brain backups); AIs lose the copies Sanad placed."""
    global _cache
    with _lock:
        try:
            row = _find(sid)
            where = [w for w in row['where'] if w['root'] == LIBRARY['id']]
            if not where:
                raise ValueError(row['name'] + ' is not in your skills library.')
            path = Path(where[0]['path'])
            if not _safe_path(path) or not path.is_dir():
                raise ValueError('This skill is no longer a regular folder in the library.')
            backup = _backup_dir() / (time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns()) + '-' + path.name)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(backup))
            _cache = None
            return dict(ok=True, text=f"Took {row['name']} out of your library (a copy is in Brain backups)."
                                      + _sync_note(sync()))
        except ValueError as exc:
            return dict(ok=False, text=str(exc))
        except OSError:
            return dict(ok=False, text='Could not move the skill. Check folder permissions and retry.')


def library():
    """The library card: its folder, its skills and every AI it can feed (on / off)."""
    state, names, every = _state(), _library_skills(), scan()
    inlib = lambda s: any(w['root'] == LIBRARY['id'] for w in s['where'])
    rows = [dict(id=s['id'], name=s['name'], description=s['description']) for s in every if inlib(s)]
    # every skill on the PC by category, best first (the list right under the galaxy, 2026-12-10)
    groups = [dict(id=c['id'], label=c['label'], icon=c['icon'],
                   skills=[dict(id=s['id'], name=s['name'], description=s['description'], lib=inlib(s),
                                project=s['project'], places=len(s['where']), fav=s['fav'], best=s['best'])
                           for s in c['skills']])
              for c in by_category(every)]
    return dict(folder=str(library_dir()), skills=rows, count=len(names), total=len(every), groups=groups,
                sorted_by=sorted_by(),
                ais=[dict(id=r['id'], label=r['label'], path=str(r['path']), on=r['id'] in state['connected'])
                     for r in ROOTS() if r['install'] and _safe_path(Path(r['path']))])


def library_listing():
    d = library()
    on = [a['label'] for a in d['ais'] if a['on']]
    head = (f"Your skills library ({d['folder']}) has {d['count']} skill{'s' if d['count'] != 1 else ''}. "
            + ('Used by: ' + ', '.join(on) + '.' if on else 'No AI uses it yet: say "use my skills library in '
               'Codex" (or Claude, Agents, Antigravity).'))
    return head + ''.join('\n- ' + s['name'] + ': ' + s['description'] for s in d['skills'])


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


def _front(text, fallback, extra=None):
    """(name, description); `extra` (a dict) also gets the optional `category`."""
    lines = text.lstrip('\ufeff').splitlines()
    values = {}
    if lines and lines[0].strip() == '---':
        i = 1
        while i < len(lines) and lines[i].strip() not in ('---', '...'):
            match = re.match(r'^(name|description|category):\s*(.*)$', lines[i])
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
    if extra is not None:
        extra['category'] = values.get('category', '')
    return name, ('[hidden]' if _SECRET.search(description) else description)[:300]


# Categories (2026-12-10, user: "sort the skills by category, the best of each first"). They grew out of the old
# icon buckets (video / design / graph+code / audio / web / other) plus the user's own examples (design, Claude Code,
# editing). Order = the order on the page. Words count 3x in the skill's name, 1x in its description; the most points
# wins, ties go to the earlier category. A SKILL.md can say `category: design` (id or label) to place itself.
CATEGORIES = (
    ('video', 'Video & editing', 'video',
     ('video', 'hyperframes', 'edit', 'editing', 'montage', 'motion', 'animation', 'animate', 'render', 'footage',
      'talking head', 'clip', 'timeline', 'مونتاج', 'فيديو')),
    ('design', 'Design', 'image',
     ('design', 'designer', 'frontend', 'ui', 'ux', 'logo', 'brand', 'figma', 'website', 'websites', 'layout',
      'typography', 'poster', 'تصميم', 'شعار')),
    ('code', 'Claude Code & coding', 'code',
     ('code', 'codebase', 'coding', 'cli', 'claude code', 'graph', 'graphify', 'test', 'tests', 'debug', 'adb',
      'git', 'commit', 'endpoint', 'feature', 'api', 'reverse engineer', 'firmware', 'root')),
    ('content', 'Content & channels', 'spark',
     ('channel', 'tiktok', 'instagram', 'youtube', 'creator', 'episode', 'trends', 'ideas', 'voice-over', 'report',
      'script',
      'audience', 'post', 'قناة', 'محتوى')),
    ('writing', 'Writing & prompts', 'spark',
     ('prompt', 'prompts', 'write', 'writing', 'docs', 'document', 'email', 'translate', 'summary')),
    ('audio', 'Audio & music', 'music', ('audio', 'music', 'sound', 'voice', 'podcast')),
    ('web', 'Web & browser', 'globe', ('web', 'browser', 'scrape', 'search')),
    ('other', 'Other', 'spark', ()),
)
_CAT_RE = {cid: [re.compile(r'(?<![\w-])' + re.escape(w).replace(r'\ ', r'[\s_-]+') + r's?(?![\w])', re.I)
                 for w in words] for cid, _l, _i, words in CATEGORIES}


def _declared(declared):
    """The category a SKILL.md names for itself (`category: design`, id or label), or ''."""
    want = (declared or '').strip().casefold()
    return next((cid for cid, label, _i, _w in CATEGORIES if want and want in (cid, label.casefold())), '')


def _category(name, description, declared=''):
    """The category id of a skill: its own `category:` if it names one, else the keyword points (see CATEGORIES)."""
    if _declared(declared):
        return _declared(declared)
    name = name.replace('-', ' ').replace('_', ' ')
    best, points = 'other', 0
    for cid, _label, _icon, _w in CATEGORIES:
        got = sum(3 * bool(r.search(name)) + bool(r.search(description)) for r in _CAT_RE[cid])
        if got > points:
            best, points = cid, got
    return best


def _families(rows):
    """A family stays together: hyperframes-audio sits with hyperframes (the rules, and the local AI's answer too)."""
    heads = {r['name'].casefold(): r for r in rows}
    for r in rows:
        parts = r['name'].casefold().split('-')
        head = next((heads[h] for h in ('-'.join(parts[:n]) for n in range(len(parts) - 1, 0, -1)) if h in heads), None)
        if head and r['category'] != head['category'] and not r.get('own_category'):
            r['category'], r['icon'] = head['category'], head['icon']


def _children(row, rows):
    """How many skills are this skill's family (hyperframes -> hyperframes-cli, hyperframes-audio, ...)."""
    head = row['name'].casefold() + '-'
    return sum(r['name'].casefold().startswith(head) for r in rows)


def _rank(row, rows):
    """Best first (2026-12-10). The best skill of a category = (1) the head of a family (the others build on it:
    hyperframes before hyperframes-cli), (2) used in more places (more AIs / profiles have it), (3) in the skills
    library, (4) works for every project (not project-only), then by name."""
    return (-_children(row, rows), -len(row['where']), not any(w['root'] == LIBRARY['id'] for w in row['where']),
            row['project'], row['name'].casefold())


# ------------------------------------------------ favorites + the local AI's sort (2026-12-10, user: "let me make
# my favorites so I can choose with the star, and make the AI sort them right, my local one")
# One small file in the Me folder (gitignored): {"favorites": [skill ids], "ai": {"model", "ts", "skills": {id:
# {"category", "rank"}}}}. Order inside a category: your favorites (★) first, then the local AI's order (when it has
# sorted), then the rules (_rank). Category: the SKILL.md's own `category:` line, else the local AI's, else the words.
SORT_FILE = 'skills-sort.json'


def _sort_path():
    return library_dir().parent / SORT_FILE


def _prefs():
    try:
        data = json.loads(_sort_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    favs = [x for x in data.get('favorites') or [] if isinstance(x, str)]
    ai = data.get('ai') if isinstance(data.get('ai'), dict) else None
    if ai is not None:
        ok = {c[0] for c in CATEGORIES}
        skills = ai.get('skills') if isinstance(ai.get('skills'), dict) else {}
        ai = dict(model=str(ai.get('model') or ''), ts=float(ai.get('ts') or 0),
                  skills={k: v for k, v in skills.items() if isinstance(v, dict) and v.get('category') in ok
                          and isinstance(v.get('rank'), int)})
    return dict(favorites=list(dict.fromkeys(favs)), ai=ai)


def _save_prefs(prefs):
    path = _sort_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(prefs, indent=1, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)


def favorite(sid, on=True):
    """Star (on) or unstar one skill: a favorite comes first in its category."""
    with _lock:
        try:
            row = _find(sid)
        except ValueError as e:
            return dict(ok=False, text=str(e))
        prefs = _prefs()
        favs = [f for f in prefs['favorites'] if f != row['id']] + ([row['id']] if on else [])
        if favs == prefs['favorites']:
            return dict(ok=True, text=f"{row['name']} is {'already' if on else 'not'} a favorite.")
        prefs['favorites'] = favs
        _save_prefs(prefs)
    return dict(ok=True, text=f"{row['name']} is a favorite now." if on else f"{row['name']} is no longer a favorite.")


def favorites():
    return _prefs()['favorites']


def ai_prompt(rows=None):
    """What the local model gets: the categories and every skill (descriptions cut so ~3k tokens fit its 4k context)."""
    rows = scan() if rows is None else rows
    cut = max(40, min(160, 9000 // max(1, len(rows)) - 30))
    cats = '\n'.join(f'{cid}: {label}' for cid, label, _i, _w in CATEGORIES)
    skills = '\n'.join(f"{r['id']} [now {r['category']}]{' (project only)' if r['project'] else ''}: "
                       f"{' '.join(r['description'].split())[:cut]}" for r in rows)
    return ('Sort these AI skills for me. Put every skill in exactly one category, and order each category from the '
            'most useful skill to the least. [now x] is a first guess by keywords: keep it unless another category '
            'clearly fits better. A family stays together and its main skill comes first (hyperframes before '
            'hyperframes-cli). Skills marked (project only) go after the general ones.\n\n'
            f'Categories (id: name):\n{cats}\n\nSkills (id: what it does):\n{skills}\n\n'
            'Answer with one line per category that has skills, nothing else, exactly like:\n'
            'video: skill-id, skill-id\ncode: skill-id\nUse only the ids above.')


def apply_ai(answer, model=''):
    """Read the local model's lines ("category: id, id") and keep them. Unknown ids / categories are skipped; a skill
    it forgot keeps the rules. Refuses an answer that placed fewer than half the skills."""
    rows = scan()
    ids = {r['id'].casefold(): r['id'] for r in rows}
    cats = {c[0] for c in CATEGORIES}
    labels = {c[1].casefold(): c[0] for c in CATEGORIES}
    got = {}
    for line in (answer or '').splitlines():
        m = re.match(r'^\s*[-*#]*\s*\**([\w &-]+?)\**\s*:\s*(.+)$', line)
        if not m:
            continue
        cid = m.group(1).strip().casefold()
        cid = cid if cid in cats else labels.get(cid, '')
        if not cid:
            continue
        for rank, raw in enumerate(x.strip(' `*.') for x in m.group(2).split(',')):
            sid = ids.get(raw.casefold())
            if sid and sid not in got:
                got[sid] = dict(category=cid, rank=len([1 for v in got.values() if v['category'] == cid]))
    if len(got) < max(1, len(rows) // 2):
        return dict(ok=False, text=f"Your local AI's answer placed only {len(got)} of {len(rows)} skills, so I kept "
                                   'the old order. Try again.')
    with _lock:
        prefs = _prefs()
        prefs['ai'] = dict(model=model, ts=time.time(), skills=got)
        _save_prefs(prefs)
    return dict(ok=True, text=f'Your local AI sorted {len(got)} of {len(rows)} skills'
                              + (f' ({model}).' if model else '.'))


def clear_ai():
    with _lock:
        prefs = _prefs()
        prefs['ai'] = None
        _save_prefs(prefs)
    return dict(ok=True, text='Back to the built-in sort.')


def by_category(rows=None):
    """[{id, label, icon, skills}] in page order, empty categories left out. Each skill gets fav (starred) and best
    (the first of its category by the AI / the rules, favorites aside); favorites first, then the AI's or the rules'
    order."""
    rows = copy.deepcopy(scan() if rows is None else rows)
    prefs = _prefs()
    favs, ai = set(prefs['favorites']), (prefs['ai'] or {}).get('skills') or {}
    for r in rows:
        if r['id'] in ai and not r.get('own_category'):
            r['category'] = ai[r['id']]['category']
        r['fav'] = r['id'] in favs
    if ai:
        _families(rows)

    def order(r):
        return (r['id'] not in ai, ai[r['id']]['rank'] if r['id'] in ai else 0, _rank(r, rows))
    out = []
    for cid, label, icon, _w in CATEGORIES:
        mine = sorted((r for r in rows if r['category'] == cid), key=order)
        if not mine:
            continue
        for i, r in enumerate(mine):
            r['best'] = i == 0 and len(mine) > 1
        mine.sort(key=lambda r: not r['fav'])               # stable: favorites first, each part keeps its order
        out.append(dict(id=cid, label=label, icon=icon, skills=mine))
    return out


def sorted_by():
    """Who sorted the list: {"ai": True, "model", "ts"} or {"ai": False}."""
    ai = _prefs()['ai']
    return dict(ai=True, model=ai['model'], ts=ai['ts']) if ai and ai['skills'] else dict(ai=False)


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
    roots = _all_roots()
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
                        extra = {}
                        name, description = _front(stream.read(40000), path.name, extra)
                    files, signature = _fingerprint(path)
                except (OSError, ValueError):
                    continue
                group = name.casefold()
                if group not in groups:
                    sid = _slug(name)
                    if any(r['id'] == sid for r in groups.values()):
                        sid += '-' + hashlib.sha256(group.encode()).hexdigest()[:8]
                    cat = _category(name, description, extra['category'])
                    groups[group] = dict(id=sid, name=name, description=description, category=cat,
                                         own_category=bool(_declared(extra['category'])),
                                         icon=next(c[2] for c in CATEGORIES if c[0] == cat), where=[], project=False)
                    hashes[group] = signature
                row = groups[group]
                row['project'] = row['project'] or root['project']
                row['where'].append(dict(root=root['id'], label=root['label'], agent=root['agent'],
                                         path=str(path), files=len(files), bytes=sum(s for _, s in files),
                                         same=signature == hashes[group]))
        rows = sorted(groups.values(), key=lambda r: r['name'].casefold())
        _families(rows)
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
    """Every skill by category, the best of each first (Jarvis: "what are my best design skills")."""
    out = []
    for c in by_category():
        out.append(f"{c['label']} ({len(c['skills'])}, favorites then best first):")
        out += ['- ' + r['name'] + (' (favorite)' if r['fav'] else '') + ': ' + r['description'] for r in c['skills']]
    return '\n'.join(out) or 'No AI skills found.'


def install(sid, target, overwrite=False):
    """Stage a safe copy first; keep the complete previous folder when replacing it."""
    global _cache
    with _lock:
        try:
            row = _find(sid)
            roots = [r for r in _all_roots() if r['install'] and target in (r['id'], r['label'])]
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
            if roots[0]['id'] == LIBRARY['id']:
                text = text.replace('Copied ', 'Added ', 1) + _sync_note(sync())
            return dict(ok=True, text=text)
        except ValueError as exc:
            return dict(ok=False, text=str(exc))
        except OSError:
            return dict(ok=False, text='Could not copy the skill. Check folder permissions and retry.')
