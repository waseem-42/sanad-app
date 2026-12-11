"""The skills library (2026-12-10): one home for every skill, copied into each AI switched on. All folders are
temporary (conftest: me.DIR, the fake Codex root with design + graphify, an empty Claude root)."""
from pathlib import Path

import httpx

from aitools import aiskills
from jarvis import brain
from jarvis import me
import server
from conftest import FakeHub


def codex():
    return Path(aiskills.ROOTS()[0]['path'])


def claude():
    return Path(aiskills.ROOTS()[1]['path'])


def lib():
    return aiskills.library_dir()


def write(folder, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'SKILL.md').write_text(text, encoding='utf-8')


def test_add_one_and_add_all():
    got = aiskills.install('design', 'library')
    assert got['ok'] and got['text'].startswith('Added design') and (lib() / 'design' / 'SKILL.md').is_file()
    row = next(r for r in aiskills.scan() if r['id'] == 'design')
    assert row['where'][0]['root'] == 'library' and row['where'][1]['root'] == 'codex'
    assert not aiskills.install('design', 'library')['ok']               # already there
    got = aiskills.collect()
    assert got['added'] == ['graphify'] and (lib() / 'graphify').is_dir()
    assert 'already in your library' in aiskills.collect()['text']
    assert [s['name'] for s in aiskills.library()['skills']] == ['design', 'graphify']
    assert 'library' not in {t['id'] for t in aiskills.targets()}         # Give to… lists only the AIs


def test_collect_leaves_project_only_skills(monkeypatch, tmp_path):
    project = tmp_path / 'proj'
    write(project / 'mine', '---\nname: mine\n---\nproject only')
    roots = aiskills.ROOTS()
    monkeypatch.setattr(aiskills, 'ROOTS', lambda: roots + [dict(id='project:p', label='Project: p', agent='claude',
                                                                 path=project, project=True, install=False)])
    aiskills._cache = None
    assert 'mine' not in aiskills.collect()['added']
    assert aiskills.install('mine', 'library')['ok']                      # one by one it can still go in


def test_connect_copies_keeps_current_and_respects_the_ais_own():
    aiskills.collect()
    got = aiskills.connect('Claude default')
    assert got['ok'] and '2 copied' in got['text']
    assert (claude() / 'design' / 'SKILL.md').read_text(encoding='utf-8') == \
        (lib() / 'design' / 'SKILL.md').read_text(encoding='utf-8')
    assert next(a for a in aiskills.library()['ais'] if a['id'] == 'claude:default')['on']
    # an edit in the library reaches the AI
    write(lib() / 'design', '---\nname: design\ndescription: Better.\n---\nv2')
    assert aiskills.sync()['updated'] == 1 and 'v2' in (claude() / 'design' / 'SKILL.md').read_text(encoding='utf-8')
    # a copy changed inside the AI is never overwritten
    write(claude() / 'design', '---\nname: design\n---\nchanged in Claude')
    write(lib() / 'design', '---\nname: design\n---\nv3')
    r = aiskills.sync()
    assert r['updated'] == 0 and r['kept'] == ['design in Claude (default)']
    assert 'changed in Claude' in (claude() / 'design' / 'SKILL.md').read_text(encoding='utf-8')
    # a new library skill arrives; one taken out leaves (only the unchanged copy Sanad placed)
    write(lib() / 'notes', '---\nname: notes\n---\nn')
    assert aiskills.sync()['copied'] == 1 and (claude() / 'notes').is_dir()
    assert aiskills.remove('notes')['ok'] and not (claude() / 'notes').exists() and not (lib() / 'notes').exists()
    assert any(p.name.endswith('-notes') for p in (me.BACKUP_DIR / 'skills').iterdir())
    assert not aiskills.remove('notes')['ok']


def test_an_ais_own_skill_of_that_name_is_kept_and_disconnect_only_removes_sanads_copies():
    write(claude() / 'design', '---\nname: design\n---\nClaude has its own design skill')
    aiskills._cache = None
    aiskills.collect()                                     # takes design from Claude (first AI root), graphify from Codex
    write(lib() / 'design', '---\nname: design\n---\nlibrary version')
    got = aiskills.connect('codex')
    assert got['ok'] and 'Left 1 alone' in got['text']     # Codex's design differs: kept; graphify is the same: adopted
    assert 'Test skill' in (codex() / 'design' / 'SKILL.md').read_text(encoding='utf-8')
    got = aiskills.disconnect('Codex')
    assert got['ok'] and 'Removed 0 copies' in got['text']
    assert (codex() / 'design').is_dir() and (codex() / 'graphify').is_dir()   # Codex's own skills stay
    assert not aiskills.connect('Gemini')['ok'] and not aiskills.disconnect('nothing')['ok']


def test_disconnect_removes_the_copies_sanad_placed():
    aiskills.collect()
    aiskills.connect('claude:default')
    write(claude() / 'graphify', '---\nname: graphify\n---\nedited in Claude')
    got = aiskills.disconnect('claude default')
    assert 'Removed 1 copy' in got['text']
    assert not (claude() / 'design').exists() and (claude() / 'graphify').is_dir()
    assert (lib() / 'design').is_dir()
    assert not any(a['on'] for a in aiskills.library()['ais'])


def test_create_a_new_skill():
    got = aiskills.create('Weekly Report', 'Use when: I ask for my "weekly" report', 'Step one.\nStep two.')
    assert got['ok'] and got['id'] == 'weekly-report'
    text = (lib() / 'weekly-report' / 'SKILL.md').read_text(encoding='utf-8')
    assert aiskills._front(text, 'x') == ('weekly-report', 'Use when: I ask for my "weekly" report')
    assert not aiskills.create('weekly report', '', 'again')['ok']        # the name is taken
    assert not aiskills.create('design', '', 'clash with Codex')['ok']
    assert not aiskills.create('keys', '', 'my password is hunter2')['ok']
    assert not aiskills.create('', '', 'x')['ok'] and not aiskills.create('x' * 65, '', 'x')['ok']
    assert aiskills.create('short', '', 'First line is the description.\nMore.')['ok']
    assert next(r for r in aiskills.scan() if r['id'] == 'short')['description'] == 'First line is the description.'


def test_broken_state_file_and_links_are_safe():
    lib().mkdir(parents=True)
    (lib() / aiskills.STATE).write_text('[not, json', encoding='utf-8')
    assert aiskills._state() == {'connected': [], 'synced': {}}
    (lib() / aiskills.STATE).write_text('{"connected": ["codex", 3], "synced": {"codex": {"a": 1, "b": {"sig": "x"}}}}',
                                        encoding='utf-8')
    assert aiskills._state() == {'connected': ['codex'], 'synced': {'codex': {'b': {'sig': 'x'}}}}


def test_brain_scan_syncs_and_marks_library_stars():
    aiskills.collect()
    aiskills.connect('claude:default')
    write(lib() / 'design', '---\nname: design\n---\nfrom the scan')
    me.scan(force=True)
    assert 'from the scan' in (claude() / 'design' / 'SKILL.md').read_text(encoding='utf-8')
    stars = {s['title']: s for s in me.galaxy()['stars'] if s['c'] == 'skills'}
    assert stars['design']['lib'] and stars['graphify']['lib']
    assert me.openable(str(lib())) is not None


async def request(path, method='GET', **kwargs):
    transport = httpx.ASGITransport(app=server.app, client=('127.0.0.1', 12345))
    async with httpx.AsyncClient(transport=transport, base_url='http://localhost:8765') as c:
        return await c.request(method, path, **kwargs)


async def test_admin_endpoints():
    got = (await request('/api/admin/skill-library')).json()
    assert got['count'] == 0 and {a['id'] for a in got['ais']} == {'codex', 'claude:default'}
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'collect'})).json()
    assert got['ok'] and got['library']['count'] == 2
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'connect', 'target': 'claude:default'})).json()
    assert got['ok'] and (claude() / 'design').is_dir()
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'sync'})).json()
    assert got['ok'] and 'already up to date' in got['text']
    got = await request('/api/admin/skill-library', 'POST', json={'do': 'create', 'name': 'a b', 'description': 'Use when testing.',
                                                                         'text': 'Do it.'})
    assert got.status_code == 200 and (claude() / 'a-b').is_dir()
    assert (await request('/api/admin/aiskills/a-b/library', 'DELETE')).json()['ok']
    assert not (claude() / 'a-b').exists()
    assert (await request('/api/admin/aiskills/a-b/library', 'DELETE')).status_code == 400
    for body in ({'do': 'explode'}, {'do': 'create', 'name': 3}, [], {'do': 'create', 'name': 'x', 'text': ''}):
        assert (await request('/api/admin/skill-library', 'POST', json=body)).status_code == 400
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'disconnect', 'target': 'claude:default'})).json()
    assert got['ok'] and not (claude() / 'design').exists()


async def test_add_list_delete_flow():
    """The library card: add a skill, see it listed with its description, delete it, see it gone."""
    add = lambda **body: request('/api/admin/skill-library', 'POST', json={'do': 'create', **body})
    got = (await add(name='Weekly Report', description='When I ask for my weekly report', text='Read my tasks.')).json()
    assert got['ok'] and {'id': 'weekly-report', 'name': 'weekly-report',
                          'description': 'When I ask for my weekly report'} in got['library']['skills']
    dup = await add(name='weekly report', description='Again', text='x')               # same name, other spelling
    assert dup.status_code == 400 and 'already exists' in dup.json()['text']
    no_desc = await add(name='other', description='  ', text='x')
    assert no_desc.status_code == 400 and 'short description' in no_desc.json()['text']
    assert (await request('/api/admin/aiskills/weekly-report/library', 'DELETE')).json()['ok']
    listed = (await request('/api/admin/skill-library')).json()['skills']
    assert all(s['id'] != 'weekly-report' for s in listed)
    assert (await request('/api/admin/skill-library')).json()['count'] == len(listed)
    gone = await request('/api/admin/aiskills/weekly-report/library', 'DELETE')         # deleting twice is refused
    assert gone.status_code == 400 and 'Unknown' in gone.json()['text']


async def test_jarvis_uses_the_library():
    b = brain.Brain(FakeHub())
    assert 'No AI uses it yet' in await b.call_tool('ai_skills', {'do': 'library'})
    assert 'Added design' in await b.call_tool('ai_skills', {'do': 'add', 'name': 'design'})
    assert 'Added 1 skill' in await b.call_tool('ai_skills', {'do': 'add', 'name': 'all'})
    assert 'now uses your skills library' in await b.call_tool('ai_skills', {'do': 'connect', 'target': 'my Claude default'})
    assert 'Used by: Claude (default)' in await b.call_tool('ai_skills', {'do': 'library'})
    assert 'already up to date' in await b.call_tool('ai_skills', {'do': 'sync'})
    assert 'Added movie-night' in await b.call_tool('ai_skills', {'do': 'new', 'name': 'movie night', 'description': 'When I say movie night', 'text': 'Dim the lights.'})
    assert (claude() / 'movie-night').is_dir()
    assert 'Took graphify out' in await b.call_tool('ai_skills', {'do': 'remove', 'name': 'graphify'})
    assert 'no longer uses' in await b.call_tool('ai_skills', {'do': 'disconnect', 'target': 'Claude default'})


def test_skills_by_category_best_first(monkeypatch, tmp_path):
    """Your skills under the galaxy (2026-12-10): every skill by category, the best of each first."""
    extra = tmp_path / 'more'
    write(extra / 'hyperframes', '---\nname: hyperframes\ndescription: Make any video with HyperFrames.\n---\nx')
    write(extra / 'hyperframes-audio', '---\nname: hyperframes-audio\ndescription: Mix audio and music.\n---\nx')
    write(extra / 'hyperframes-cli', '---\nname: hyperframes-cli\ndescription: The CLI: render, preview.\n---\nx')
    write(extra / 'edit-tool', '---\nname: edit-tool\ndescription: مونتاج المقاطع\n---\nx')
    write(extra / 'logo', '---\nname: logo\ndescription: Design a brand logo.\n---\nx')
    write(extra / 'notes', '---\nname: notes\ndescription: Something else.\ncategory: Design\n---\nx')
    write(extra / 'pankey-channel', '---\nname: pankey-channel\ndescription: Run my YouTube channel.\n---\nx')
    roots = aiskills.ROOTS()
    monkeypatch.setattr(aiskills, 'ROOTS', lambda: roots + [dict(id='more', label='More', agent='claude', path=extra,
                                                                 project=False, install=False)])
    aiskills._cache = None
    aiskills.install('logo', 'library')                                   # in the library: ranks above notes
    cats = {c['id']: [s['name'] for s in c['skills']] for c in aiskills.by_category()}
    assert cats['video'][0] == 'hyperframes'                              # the head of the family first
    assert 'hyperframes-audio' in cats['video'] and 'audio' not in cats   # a family stays together
    assert 'edit-tool' in cats['video']                                   # Arabic words count too
    assert cats['design'] == ['design', 'logo', 'notes'] or cats['design'][-1] == 'notes'
    assert 'graphify' in cats['code'] and cats['content'] == ['pankey-channel']
    order = [c['id'] for c in aiskills.by_category()]
    assert order == sorted(order, key=[c[0] for c in aiskills.CATEGORIES].index)
    d = aiskills.library()
    assert d['total'] == sum(len(g['skills']) for g in d['groups'])
    tile = next(s for g in d['groups'] for s in g['skills'] if s['name'] == 'logo')
    assert tile['lib'] and not next(s for g in d['groups'] for s in g['skills'] if s['name'] == 'notes')['lib']
    assert aiskills.listing().startswith('Video & editing (') and '- hyperframes: ' in aiskills.listing()


def test_favorites_come_first_and_are_kept():
    """The star on a tile (2026-12-10): a favorite leads its category, and stays after a rescan."""
    first = lambda cid: [s['name'] for c in aiskills.by_category() if c['id'] == cid for s in c['skills']]
    assert aiskills.favorite('design', True)['ok']
    assert 'already' in aiskills.favorite('design', True)['text']
    assert aiskills.favorites() == ['design']
    aiskills._cache = None
    tile = next(s for g in aiskills.library()['groups'] for s in g['skills'] if s['name'] == 'design')
    assert tile['fav']
    assert first('design')[0] == 'design'
    assert 'design (favorite)' in aiskills.listing()
    assert aiskills.favorite('design', False)['ok'] and aiskills.favorites() == []
    assert not aiskills.favorite('nope', True)['ok']


def test_the_local_ai_sorts_and_a_bad_answer_is_refused():
    rows = aiskills.scan()
    assert all(r['id'] in aiskills.ai_prompt() for r in rows)
    bad = aiskills.apply_ai('I think these are great skills!', 'qwen')
    assert not bad['ok'] and 'kept the old order' in bad['text'] and not aiskills.sorted_by()['ai']
    got = aiskills.apply_ai('Here you go:\n- **writing**: graphify, design\nnonsense: x', 'qwen')
    assert got['ok'] and '2 of 2' in got['text']
    cats = {c['id']: [s['name'] for s in c['skills']] for c in aiskills.by_category()}
    assert cats == {'writing': ['graphify', 'design']}                     # the AI's category and order
    assert aiskills.sorted_by() == {'ai': True, 'model': 'qwen', 'ts': aiskills.sorted_by()['ts']}
    aiskills.favorite('design', True)
    assert [s['name'] for s in aiskills.by_category()[0]['skills']] == ['design', 'graphify']
    assert aiskills.by_category()[0]['skills'][1]['best']                  # Best stays the AI's first, not the favorite
    assert aiskills.clear_ai()['ok'] and not aiskills.sorted_by()['ai']


async def test_admin_favorite_and_sort_use_the_local_model_only(monkeypatch):
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'favorite', 'name': 'graphify', 'on': True})).json()
    assert got['ok'] and got['library']['groups'][0]['skills'][0]['fav'] or \
        any(s['fav'] for g in got['library']['groups'] for s in g['skills'] if s['name'] == 'graphify')
    asked = []

    async def local(self, prompt, speak=None, max_tokens=400, quiet=False):
        asked.append((quiet, max_tokens))
        return 'code: graphify, design'
    monkeypatch.setattr(brain.Brain, '_text_local', local)
    got = (await request('/api/admin/skill-library', 'POST', json={'do': 'sort'})).json()
    assert got['ok'] and got['library']['sorted_by']['ai'] and asked == [(True, 1500)]   # quiet: nothing spoken

    async def closed(self, prompt, speak=None, max_tokens=400, quiet=False):
        return None
    monkeypatch.setattr(brain.Brain, '_text_local', closed)
    r = await request('/api/admin/skill-library', 'POST', json={'do': 'sort'})
    assert r.status_code == 503 and 'Bionic' in r.json()['text']
    assert (await request('/api/admin/skill-library', 'POST', json={'do': 'unsort'})).json()['ok']
    assert (await request('/api/admin/skill-library', 'POST', json={'do': 'favorite', 'name': 'x', 'on': 'yes'})).status_code == 400


async def test_jarvis_stars_and_sorts():
    b = brain.Brain(FakeHub())
    assert 'favorite now' in await b.call_tool('ai_skills', {'do': 'favorite', 'name': 'graphify'})
    assert 'no longer a favorite' in await b.call_tool('ai_skills', {'do': 'unfavorite', 'name': 'graphify'})
    assert 'kept the old order' in await b.call_tool('ai_skills', {'do': 'sort'})   # conftest's fake model: no lines


def test_the_ai_cannot_split_a_family(monkeypatch, tmp_path):
    extra = tmp_path / 'fam'
    write(extra / 'hyperframes', '---\nname: hyperframes\ndescription: Make any video.\n---\nx')
    write(extra / 'hyperframes-core', '---\nname: hyperframes-core\ndescription: The composition contract.\n---\nx')
    roots = aiskills.ROOTS()
    monkeypatch.setattr(aiskills, 'ROOTS', lambda: roots + [dict(id='fam', label='Fam', agent='claude', path=extra,
                                                                 project=False, install=False)])
    aiskills._cache = None
    assert '[now video]' in aiskills.ai_prompt()
    assert aiskills.apply_ai('video: hyperframes\ndesign: hyperframes-core, design\ncode: graphify')['ok']
    cats = {c['id']: [s['name'] for s in c['skills']] for c in aiskills.by_category()}
    assert cats['video'] == ['hyperframes', 'hyperframes-core'] and cats['design'] == ['design']
