"""Local skill discovery, safe copies and read-only sharing; all roots are temporary."""
import io
from pathlib import Path
import subprocess
import urllib.parse

import httpx
import pytest

from aitools import aiskills
import agent_bridge
from jarvis import brain
import config
from jarvis import me
import server
from routes import routes_admin  # noqa: F401 (import order: routes_admin before the tests patch it)
from conftest import FakeHub


def source(name='design'):
    root = Path(aiskills.ROOTS()[0]['path'])
    return root / name


def destination(name='design'):
    return Path(aiskills.ROOTS()[1]['path']) / name


def refresh():
    aiskills._cache = None
    return aiskills.scan()


def skill(folder, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'SKILL.md').write_text(text, encoding='utf-8')


def link(path, target):
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        if not target.is_dir():
            pytest.skip('File symlinks require Windows developer mode.')
        proc = subprocess.run(['cmd', '/c', 'mklink', '/J', str(path), str(target)], capture_output=True)
        if proc.returncode:
            pytest.skip('Links are unavailable.')


def test_scan_groups_copies_and_content_changes():
    assert aiskills.install('design', 'claude:default')['ok']
    row = next(r for r in aiskills.scan() if r['id'] == 'design')
    assert row.keys() == {'id', 'name', 'description', 'category', 'own_category', 'icon', 'where', 'project'}
    assert row['icon'] == 'image' and len(row['where']) == 2
    assert all(r['same'] for r in row['where'])
    assert row['where'][0].keys() == {'root', 'label', 'agent', 'path', 'files', 'bytes', 'same'}
    (destination() / 'SKILL.md').write_text('---\nname: design\n---\nDifferent.', encoding='utf-8')
    row = next(r for r in refresh() if r['id'] == 'design')
    assert [r['same'] for r in row['where']] == [True, False]


def test_scan_skips_hidden_empty_and_linked_folders():
    (source().parent / 'synced').mkdir()
    skill(source('.hidden'), 'Hidden')
    link(source('linked'), source())
    try:
        assert {r['name'] for r in refresh()} == {'design', 'graphify'}
    finally:
        source('linked').rmdir()


@pytest.mark.parametrize('front,expected', [
    ('---\nname: Example\ndescription: A simple skill # comment\n---\nBody', ('Example', 'A simple skill')),
    ('---\nname: "Quoted"\ndescription: >-\n  First line\n  second line\n---', ('Quoted', 'First line second line')),
    ("---\nname: 'It''s a skill'\ndescription: |\n  One\n  two\n---", ("It's a skill", 'One two')),
    ('Body only', ('fallback', '')),
    ('---\nname:\ndescription: null\n---', ('fallback', 'null')),
])
def test_front_matter(front, expected):
    assert aiskills._front(front, 'fallback') == expected


def test_description_cap_and_slug_collision():
    skill(source('first'), '---\nname: a b\ndescription: ' + 'x' * 500 + '\n---')
    skill(source('second'), '---\nname: a-b\n---')
    rows = [r for r in refresh() if r['name'] in ('a b', 'a-b')]
    assert len({r['id'] for r in rows}) == 2
    assert len(next(r for r in rows if r['name'] == 'a b')['description']) == 300


def test_read_hides_secret_lines_and_names():
    (source() / 'SKILL.md').write_text('---\nname: design\n---\nUseful step.\npassword: example-value\n'
                                     'ghp_example-value\nLast step.', encoding='utf-8')
    for name in ('.env', '.env.local', 'example.key', 'access-token.txt', 'my-secret.json', 'credentials.json'):
        (source() / name).write_text('never shared', encoding='utf-8')
    (source() / 'references').mkdir()
    (source() / 'references' / 'guide.txt').write_text('Reference', encoding='utf-8')
    (source() / 'references' / 'SKILL.md').write_text('Nested reference', encoding='utf-8')
    result = aiskills.read('design')
    assert 'example-value' not in result['text'] and result['text'].count('[hidden]') == 2
    assert {r['path']: r['bytes'] for r in result['files']} == {'references/SKILL.md': 16, 'references/guide.txt': 9}
    copied = aiskills.install('design', 'claude:default')
    assert copied['ok'] and 'Skipped 6' in copied['text']
    assert {p.name for p in destination().iterdir()} == {'SKILL.md', 'references'}


def test_read_caps_text_and_file_list():
    (source() / 'SKILL.md').write_text('x' * 50000, encoding='utf-8')
    for i in range(210):
        (source() / f'file-{i}.txt').write_text('x', encoding='utf-8')
    assert len(aiskills.read('design')['text']) == 40000
    assert len(aiskills.read('design')['files']) == 200


def test_cache_is_bounded_and_cannot_be_mutated(monkeypatch):
    rows = aiskills.scan()
    rows[0]['name'] = 'Changed'
    assert aiskills.scan()[0]['name'] == 'design'
    skill(source('added'), 'New')
    assert len(aiskills.scan()) == 2
    monkeypatch.setattr(aiskills.time, 'monotonic', lambda: aiskills._cache[1] + 61)
    assert len(aiskills.scan()) == 3


def test_install_unknown_existing_and_backup():
    assert not aiskills.install('missing', 'claude:default')['ok']
    assert not aiskills.install('des', 'claude:default')['ok']
    assert not aiskills.install('design', 'missing')['ok']
    assert not aiskills.install('design', '../elsewhere')['ok']
    assert not aiskills.install('design', 'codex', overwrite=True)['ok']
    assert aiskills.install('design', 'claude:default')['ok']
    assert not aiskills.install('design', 'claude:default')['ok']
    (destination() / 'old.txt').write_text('Keep this copy.', encoding='utf-8')
    assert aiskills.install('design', 'claude:default', overwrite=True)['ok']
    assert not (destination() / 'old.txt').exists()
    backups = list((me.BACKUP_DIR / 'skills').glob('*/old.txt'))
    assert len(backups) == 1 and backups[0].read_text() == 'Keep this copy.'


@pytest.mark.parametrize('limit', ['files', 'bytes'])
def test_install_refuses_large_skills(monkeypatch, limit):
    aiskills.scan()
    monkeypatch.setattr(aiskills, 'MAX_FILES' if limit == 'files' else 'MAX_BYTES', 0)
    result = aiskills.install('design', 'claude:default')
    assert not result['ok'] and '25 MB' in result['text']
    assert not destination().exists()


def test_install_refuses_links_inside_and_destination_links(tmp_path):
    linked = source() / 'linked'
    link(linked, source('graphify'))
    try:
        assert not aiskills.install('design', 'claude:default')['ok']
    finally:
        linked.rmdir()
    link(destination(), source('graphify'))
    try:
        assert not aiskills.install('design', 'claude:default', overwrite=True)['ok']
        assert (source('graphify') / 'SKILL.md').exists()
    finally:
        destination().rmdir()


def test_runtime_roots_and_targets(tmp_path, monkeypatch):
    # Restore the real discovery function, using only fake home/profile/project paths.
    import importlib.util
    spec = importlib.util.spec_from_file_location('aiskills_discovery', aiskills.__file__)
    discovery = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(discovery)
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: home))
    profile = home / '.claude'
    profile.mkdir()
    monkeypatch.setattr(config, 'CLAUDE_PROFILES', {'default': profile, 'absent': home / 'absent'})
    projects = tmp_path / 'projects'
    monkeypatch.setattr(config, 'PROJECTS_DIR', projects)
    for rel in ('.codex', '.agents', '.gemini/antigravity'):
        (home / rel).mkdir(parents=True)
    skill(projects / 'Example' / '.claude' / 'skills' / 'project-skill', '---\nname: Project skill\n---')
    roots = discovery.ROOTS()
    assert {r['label'] for r in roots} == {'Claude (default)', 'Codex', 'Agents', 'Gemini', 'Antigravity', 'Project: Example'}
    assert {r['id'] for r in discovery.targets()} == {'claude:default', 'codex', 'agents', 'antigravity'}
    assert discovery.scan()[0]['project'] is True
    assert not (home / '.codex' / 'skills').exists()


async def request(path, client='127.0.0.1', method='GET', **kwargs):
    transport = httpx.ASGITransport(app=server.app, client=(client, 12345))
    async with httpx.AsyncClient(transport=transport, base_url='http://localhost:8765') as c:
        return await c.request(method, path, **kwargs)


async def test_admin_endpoints():
    got = (await request('/api/admin/aiskills')).json()
    assert got.keys() == {'skills', 'targets'}
    assert len(got['skills']) == 2 and len(got['targets']) == 2
    detail = (await request('/api/admin/aiskills/design')).json()
    assert detail.keys() == {'skill', 'text', 'files'}
    assert (await request('/api/admin/aiskills/unknown')).status_code == 404
    copied = (await request('/api/admin/aiskills/design/install', method='POST', json={'target': 'claude:default'})).json()
    assert copied['ok'] and len(copied['skills'][0]['where']) == 2
    exists = (await request('/api/admin/aiskills/design/install', method='POST', json={'target': 'claude:default'})).json()
    assert not exists['ok']
    for body in ({'target': 'claude:default', 'overwrite': 'yes'}, [], {}):
        assert (await request('/api/admin/aiskills/design/install', method='POST', json=body)).status_code == 400


@pytest.mark.parametrize('client', ['192.168.50.20', '100.64.0.10', '::ffff:192.168.50.20'])
@pytest.mark.parametrize('path', ['/api/brain/skills', '/api/brain/skill?name=design', '/api/brain/skills/'])
async def test_loopback_only(client, path):
    got = await request(path, client, headers={'X-Forwarded-For': '127.0.0.1'})
    assert got.status_code == 403 and 'Example design' not in got.text


async def test_skills_for_local_ais():
    """Sanad's MCP bridge reads the skills (no sharing switch since the Me folder, 2026-12-08: it's on this PC only)."""
    assert '- design: Example design' in (await request('/api/brain/skills?from=test')).text
    got = await request('/api/brain/skill?name=design&from=test')
    assert got.status_code == 200 and 'Test skill' in got.text and 'Other files' in got.text
    assert got.headers['cache-control'] == 'no-store'
    assert (await request('/api/brain/skill?name=unknown')).status_code == 404


def call(name, arguments=None):
    return agent_bridge.rpc({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments or {}}})


def test_bridge_tools_are_read_only_and_encode_names(monkeypatch):
    seen = []
    def fake_open(url, timeout):
        seen.append(url)
        return io.BytesIO(b'Example skill')
    monkeypatch.setattr(agent_bridge.urllib.request, 'urlopen', fake_open)
    listed = agent_bridge.rpc({'id': 1, 'method': 'tools/list'})['result']['tools']
    assert {'sanad_skills', 'sanad_skill'} <= {r['name'] for r in listed}
    init = agent_bridge.rpc({'id': 1, 'method': 'initialize'})['result']['instructions']
    assert 'sanad_skills' in init and 'sanad_skill' in init
    assert call('sanad_skills')['result']['content'][0]['text'] == 'Example skill'
    assert call('sanad_skill', {'name': 'Example & more?#'})['result']['content'][0]['text'] == 'Example skill'
    assert seen[0].endswith('/api/brain/skills?from=mcp')
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(seen[1]).query) == {'from': ['mcp'], 'name': ['Example & more?#']}
    assert 'error' in call('sanad_skill', {'name': 42})
    assert 'error' in call('sanad_install', {'name': 'design', 'target': 'codex'})
    assert len(seen) == 2


async def test_jarvis_list_show_install_and_target_selection():
    b = brain.Brain(FakeHub())
    assert 'design' in await b.call_tool('ai_skills', {'do': 'list'})
    assert 'Test skill' in await b.call_tool('ai_skills', {'do': 'show', 'name': 'design'})
    assert 'Choose an AI profile' in await b.call_tool('ai_skills', {'do': 'install', 'name': 'design', 'target': 'Claude'})
    got = await b.call_tool('ai_skills', {'do': 'install', 'name': 'design', 'target': 'Claude default'})
    assert 'Copied design' in got and destination().is_dir()
