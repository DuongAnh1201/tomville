import json
import os
import subprocess

import pytest

from tomville.cli import main
from tomville.core import docs

ROOTS = ('.', 'notes')

SAMPLE = """# Guide

Intro.

## Setup

### Linux
apt stuff

### Mac
brew stuff

## Usage

```
# not a heading
```

~~~md
## also not
~~~

### Linux
second linux

## Setup
again
"""


def test_headings_skip_fences_and_nest():
    paths = [h.path for h in docs.parse_headings(SAMPLE)]
    assert ('Guide', 'Setup', 'Linux') in paths
    assert not any('not a heading' in p[-1] or 'also not' in p[-1] for p in paths)
    guide = docs.parse_headings(SAMPLE)[0]
    assert guide.end == len(SAMPLE.splitlines())


def test_section_runs_to_next_same_or_higher_level():
    text = docs.section_text(SAMPLE, 'Guide > Setup > Mac')
    assert text.strip() == '### Mac\nbrew stuff'
    assert 'Linux' in docs.section_text(SAMPLE, 'Guide > Usage > Linux')
    usage = docs.section_text(SAMPLE, 'Usage')
    assert '# not a heading' in usage and 'second linux' in usage and 'again' not in usage


def test_duplicate_and_unknown_sections():
    with pytest.raises(docs.DocError, match='matches 2 headings'):
        docs.find_section(SAMPLE, 'Setup')
    with pytest.raises(docs.DocError, match='matches 2 headings'):
        docs.find_section(SAMPLE, 'Linux')
    with pytest.raises(docs.DocError, match='no section'):
        docs.find_section(SAMPLE, 'Nope')
    with pytest.raises(docs.DocError, match='bad section path'):
        docs.find_section(SAMPLE, 'A > ')


def test_version_tag_is_content_hash():
    assert docs.version_tag('a') == docs.version_tag(b'a') != docs.version_tag('b')
    assert len(docs.version_tag('a')) == 12


def test_safety_rules(tmp_path):
    root = tmp_path / 'proj'
    (root / 'notes').mkdir(parents=True)
    (root / 'a.md').write_text('# A\n')
    outside = tmp_path / 'out.md'
    outside.write_text('# Out\n')
    (root / 'link.md').symlink_to(outside)
    (root / 'txtlink.md').symlink_to(root / 'a.md')
    (root / 'a.txt').write_text('x')
    (root / '.git').mkdir()
    (root / '.git' / 'x.md').write_text('x')
    assert docs.resolve_doc(root, ROOTS, 'a.md') == (root / 'a.md').resolve()
    assert docs.resolve_doc(root, ROOTS, 'txtlink.md') == (root / 'a.md').resolve()
    for bad, message in [('a.txt', 'only .md'), ('../out.md', 'outside the project'),
                         (str(outside), 'outside the project'), ('link.md', 'symlink'),
                         ('.git/x.md', '.git'), ('missing.md', 'no such doc')]:
        with pytest.raises(docs.DocError, match=message):
            docs.resolve_doc(root, ROOTS, bad)
    with pytest.raises(docs.DocError, match='not under a docs root'):
        docs.resolve_doc(root, ('notes',), 'a.md')
    with pytest.raises(docs.DocError, match='outside the project'):
        docs.doc_roots(root, ('..',))


def test_new_refuses_existing_and_lists(tmp_path):
    result = docs.new_doc(tmp_path, ROOTS, 'notes/plan.md', 'The plan')
    assert (tmp_path / 'notes/plan.md').read_text() == '# The plan\n\n'
    with pytest.raises(docs.DocError, match='already exists'):
        docs.new_doc(tmp_path, ROOTS, 'notes/plan.md', 'Other')
    with pytest.raises(docs.DocError, match='only .md'):
        docs.new_doc(tmp_path, ROOTS, 'notes/plan.txt', 'x')
    rows = docs.list_docs(tmp_path, ROOTS)
    assert [(r['path'], r['title'], r['version']) for r in rows] == [('notes/plan.md', 'The plan', result['version'])]
    assert docs.list_docs(tmp_path, ROOTS, 'nothing') == []


def test_list_uses_git_editor(tmp_path):
    env = dict(os.environ, GIT_AUTHOR_NAME='Ada', GIT_AUTHOR_EMAIL='a@x', GIT_COMMITTER_NAME='Ada', GIT_COMMITTER_EMAIL='a@x')
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    (tmp_path / 'a.md').write_text('# A\n')
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qm', 'x'], cwd=tmp_path, check=True, env=env)
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes/n.md').write_text('# N\n')
    assert docs.list_docs(tmp_path, ROOTS, '.')[0]['editor'] == 'Ada'
    rows = {r['path']: r for r in docs.list_docs(tmp_path, ROOTS, '.')}
    assert rows['a.md']['editor'] == 'Ada' and rows['notes/n.md']['editor'] == ''


def test_cli_doc(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    base = ['-C', str(tmp_path), '--json']
    assert main(['doc', 'new', 'notes/x.md', '--title', 'X', *base]) == 0
    assert json.loads(capsys.readouterr().out)['path'] == 'notes/x.md'
    assert main(['doc', 'new', 'notes/x.md', '--title', 'X', *base]) == 2
    assert 'already exists' in json.loads(capsys.readouterr().out)['error']
    (tmp_path / 'notes/x.md').write_text(SAMPLE)
    assert main(['doc', 'read', 'notes/x.md', '--section', 'Guide > Setup > Mac', *base]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['text'].startswith('### Mac') and out['version'] == docs.version_tag(SAMPLE)
    assert main(['doc', 'read', 'notes/x.md', '--section', 'Setup', *base]) == 2
    capsys.readouterr()
    assert main(['doc', 'list', *base]) == 0
    assert json.loads(capsys.readouterr().out)[0]['title'] == 'Guide'
    assert main(['doc', 'read', '../etc.md', *base]) == 2
    (tmp_path / '.tomville').mkdir(exist_ok=True)
    (tmp_path / '.tomville/ville.toml').write_text('[docs]\nroots=["notes"]\n')
    (tmp_path / 'r.md').write_text('# R\n')
    assert main(['doc', 'read', 'r.md', *base]) == 2


# --- edit, merge, conflicts ---------------------------------------------------------

import multiprocessing

NOTE = """# Plan

## Alpha
a1
a2

## Beta
b1
b2

## Gamma
g1
"""


@pytest.fixture
def note(tmp_path):
    path = tmp_path / 'notes/plan.md'
    path.parent.mkdir()
    path.write_text(NOTE)
    return tmp_path, path, docs.version_tag(NOTE)


def edit(root, base, text, **kw):
    return docs.edit_doc(root, ROOTS, 'notes/plan.md', base, text, **kw)


def test_same_tag_writes(note):
    root, path, tag = note
    result = edit(root, tag, '## Beta\nnew b\n', section='Beta')
    assert path.read_text() == NOTE.replace('b1\nb2\n\n', 'new b\n\n')
    assert result['version'] == docs.version_tag(path.read_text()) and not result['merged']
    edit(root, result['version'], 'tail\n', mode='append')
    assert path.read_text().endswith('g1\ntail\n')


def test_append_to_section_goes_before_trailing_blank(note):
    root, path, tag = note
    edit(root, tag, 'a3', section='Alpha', mode='append')
    assert '## Alpha\na1\na2\na3\n\n## Beta' in path.read_text()


def test_replace_section_needs_its_heading(note):
    root, _, tag = note
    with pytest.raises(docs.DocError, match='heading line'):
        edit(root, tag, 'no heading\n', section='Beta')
    with pytest.raises(docs.DocError, match='empty'):
        edit(root, tag, '  \n')


def test_disjoint_concurrent_edits_merge(note):
    root, path, tag = note
    docs.read_doc(root, ROOTS, 'notes/plan.md')  # keeps the base object
    edit(root, tag, '## Alpha\nA!\n', section='Alpha')
    result = edit(root, tag, '## Gamma\nG!\n', section='Gamma')
    text = path.read_text()
    assert result['merged'] and not result['conflicted']
    assert 'A!' in text and 'G!' in text and 'a1' not in text and 'g1' not in text
    # adjacent sections replaced from the same base also merge
    edit(root, tag, 'x\n', section='Beta', mode='append')
    assert 'b2\nx\n' in path.read_text()


def test_same_lines_refused_with_other_change(note):
    root, path, tag = note
    docs.read_doc(root, ROOTS, 'notes/plan.md')
    edit(root, tag, '## Beta\ntheirs\n', section='Beta')
    before = path.read_text()
    with pytest.raises(docs.DocConflict) as caught:
        edit(root, tag, '## Beta\nours\n', section='Beta')
    assert path.read_text() == before
    assert '+theirs' in caught.value.diff and caught.value.version == docs.version_tag(before)
    assert not docs.is_conflicted(root, 'notes/plan.md')


def test_identical_changes_do_not_conflict(note):
    root, path, tag = note
    edit(root, tag, '## Beta\nsame\n', section='Beta')
    result = edit(root, tag, '## Beta\nsame\n', section='Beta')
    assert not result['conflicted'] and path.read_text().count('same') == 1


def test_merge_writes_markers_and_blocks_until_resolved(note):
    root, path, tag = note
    edit(root, tag, '## Beta\ntheirs\n', section='Beta')
    result = edit(root, tag, '## Beta\nours\n', section='Beta', merge=True)
    text = path.read_text()
    assert result['conflicted'] and result['conflicts'] == 1
    assert '## Beta\n<<<<<<< ours\nours\n=======\ntheirs\n>>>>>>> theirs\n\n## Gamma' in text
    assert docs.read_doc(root, ROOTS, 'notes/plan.md')['conflicted']
    with pytest.raises(docs.DocError, match='unresolved'):
        edit(root, docs.version_tag(text), 'x\n', mode='append')
    with pytest.raises(docs.DocError, match='still has conflict markers'):
        docs.resolve_doc_conflicts(root, ROOTS, 'notes/plan.md')
    path.write_text(NOTE.replace('b1\nb2', 'both'))
    done = docs.resolve_doc_conflicts(root, ROOTS, 'notes/plan.md')
    assert not done['conflicted'] and not docs.is_conflicted(root, 'notes/plan.md')
    with pytest.raises(docs.DocError, match='not marked'):
        docs.resolve_doc_conflicts(root, ROOTS, 'notes/plan.md')
    edit(root, done['version'], 'ok\n', mode='append')


def test_unknown_or_bad_base(note):
    root, path, tag = note
    path.write_text(NOTE + 'extra\n')
    with pytest.raises(docs.DocError, match='unknown version'):
        edit(root, 'abcdefabcdef', 'x\n', mode='append')
    with pytest.raises(docs.DocError, match='bad version tag'):
        edit(root, '../../etc', 'x\n', mode='append')


def test_tom_edits_in_an_editor(note):
    root, path, tag = note
    docs.read_doc(root, ROOTS, 'notes/plan.md')
    path.write_text(NOTE.replace('g1', 'g1 by Tom'))  # no lock, just a save
    edit(root, tag, '## Alpha\nA!\n', section='Alpha')
    assert 'g1 by Tom' in path.read_text() and 'A!' in path.read_text()


def _racer(args):
    root, tag, section = args
    docs.edit_doc(root, ROOTS, 'notes/plan.md', tag, f'## {section}\n{section} wrote\n', section=section)


def test_two_processes_racing_on_the_lock(note):
    root, path, tag = note
    docs.read_doc(root, ROOTS, 'notes/plan.md')
    with multiprocessing.get_context('fork').Pool(3) as pool:
        pool.map(_racer, [(root, tag, name) for name in ('Alpha', 'Beta', 'Gamma')])
    text = path.read_text()
    assert all(f'{name} wrote' in text for name in ('Alpha', 'Beta', 'Gamma'))
    assert not any(p.name.endswith('.tmp') or p.name.startswith('.plan') for p in path.parent.iterdir())


def test_merge3_unit():
    assert docs.merge3('a\nb\nc\n', 'A\nb\nc\n', 'a\nb\nC\n') == ('A\nb\nC\n', 0)
    text, n = docs.merge3('a\n', 'x\n', 'y\n')
    assert n == 1 and text == '<<<<<<< ours\nx\n=======\ny\n>>>>>>> theirs\n'


def test_cli_edit_and_resolve(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    base = ['-C', str(tmp_path), '--json']
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes/p.md').write_text(NOTE)
    assert main(['doc', 'read', 'notes/p.md', *base]) == 0
    tag = json.loads(capsys.readouterr().out)['version']

    def run(*argv, text):
        monkeypatch.setattr('sys.stdin', __import__('io').StringIO(text))
        code = main(['doc', *argv, *base])
        return code, json.loads(capsys.readouterr().out)

    assert run('edit', 'notes/p.md', '--base', tag, '--section', 'Beta', text='## Beta\ntheirs\n')[0] == 0
    code, out = run('edit', 'notes/p.md', '--base', tag, '--section', 'Beta', text='## Beta\nours\n')
    assert code == 3 and out['conflict'] and '+theirs' in out['diff']
    code, out = run('edit', 'notes/p.md', '--base', tag, '--section', 'Beta', '--merge', text='## Beta\nours\n')
    assert code == 0 and out['conflicted']
    code, out = run('edit', 'notes/p.md', '--base', out['version'], '--append', text='x\n')
    assert code == 2 and 'unresolved' in out['error']
    assert run('resolve', 'notes/p.md', text='')[0] == 2
    (tmp_path / 'notes/p.md').write_text(NOTE)
    assert run('resolve', 'notes/p.md', text='')[0] == 0


def test_project_docs_are_written_in_the_callers_worktree(tmp_path):
    main_repo = tmp_path / 'main'
    main_repo.mkdir()
    env = dict(os.environ, GIT_AUTHOR_NAME='A', GIT_AUTHOR_EMAIL='a@x', GIT_COMMITTER_NAME='A', GIT_COMMITTER_EMAIL='a@x')
    run = lambda *a, cwd=main_repo: subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, env=env)
    run('init', '-q', '-b', 'main')
    (main_repo / 'README.md').write_text('# R\n')
    run('add', '.')
    run('commit', '-qm', 'x')
    work = tmp_path / 'work'
    run('worktree', 'add', '-q', '-b', 'b', str(work))
    assert docs.locate(work, 'README.md') == (work.resolve(), main_repo.resolve())
    assert docs.locate(work, 'notes/x.md') == (main_repo.resolve(), main_repo.resolve())
    assert docs.locate(work, str(main_repo / 'notes/x.md'))[0] == main_repo.resolve()


# --- change log ---------------------------------------------------------------------------

def log(root, **kw):
    return docs.log_doc(root, ROOTS, 'notes/plan.md', **kw)


def test_log_attribution_and_ops(note):
    root, path, tag = note
    r1 = edit(root, tag, '## Beta\nb!\n', section='Beta', who='codex1')
    edit(root, r1['version'], 'tail\n', mode='append')
    entries = log(root)
    assert [(e['who'], e['op'], e['section']) for e in entries] == [('codex1', 'edit', 'Beta'), ('tom', 'edit', None)]
    assert entries[0]['before'] == tag and entries[0]['after'] == r1['version'] == entries[1]['before']
    assert docs.log_doc(root, ROOTS, 'notes/plan.md', n=1) == entries[1:]
    new = docs.new_doc(root, ROOTS, 'notes/n.md', 'N', who='claude2')
    last = docs.log_by_path(root)['notes/n.md'][0]
    assert (last['op'], last['who'], last['before'], last['after']) == ('new', 'claude2', '', new['version'])


def test_outside_edit_is_logged_as_tom_editor(note):
    root, path, tag = note
    docs.read_doc(root, ROOTS, 'notes/plan.md')  # first sight: baseline
    assert [e['op'] for e in log(root)] == ['seen']
    path.write_text(NOTE + 'by hand\n')
    (entry,) = log(root)[1:]
    assert entry['who'] == docs.OUTSIDE and entry['before'] == tag and entry['after'] == docs.version_tag(NOTE + 'by hand\n')
    assert len(log(root)) == 2  # seen once, not logged again
    path.write_text(NOTE + 'again\n')
    edit(root, docs.version_tag(NOTE + 'again\n'), 'x\n', mode='append', who='codex1')
    assert [e['who'] for e in log(root)][-2:] == [docs.OUTSIDE, 'codex1']


def test_list_uses_the_log(note):
    root, path, tag = note
    edit(root, tag, '## Beta\nb!\n', section='Beta', who='codex1')
    row = docs.list_docs(root, ROOTS)[0]
    assert row['editor'] == 'codex1' and row['changed'] == log(root)[-1]['time']
    path.write_text(path.read_text() + 'by hand\n')
    assert docs.list_docs(root, ROOTS)[0]['editor'] == docs.OUTSIDE


def test_diff_default_and_since(note):
    root, path, tag = note
    r1 = edit(root, tag, '## Beta\nb!\n', section='Beta')
    edit(root, r1['version'], 'tail\n', mode='append')
    last = docs.diff_doc(root, ROOTS, 'notes/plan.md')
    assert '+tail' in last['diff'] and 'b!' not in last['diff'] and last['since'] == r1['version']
    since = docs.diff_doc(root, ROOTS, 'notes/plan.md', since=tag)['diff']
    assert '+b!' in since and '-b1' in since and '+tail' in since
    with pytest.raises(docs.DocError, match='unknown version'):
        docs.diff_doc(root, ROOTS, 'notes/plan.md', since='abcdefabcdef')
    (root / 'notes/fresh.md').write_text('# F\n')
    with pytest.raises(docs.DocError, match='no history'):
        docs.diff_doc(root, ROOTS, 'notes/fresh.md')


def test_revert_restores_and_is_logged(note):
    root, path, tag = note
    r1 = edit(root, tag, '## Beta\nb!\n', section='Beta')
    result = docs.revert_doc(root, ROOTS, 'notes/plan.md', tag, who='claude2')
    assert path.read_text() == NOTE and result['version'] == tag
    last = log(root)[-1]
    assert (last['op'], last['who'], last['to'], last['before'], last['after']) == ('revert', 'claude2', tag, r1['version'], tag)
    assert not docs.revert_doc(root, ROOTS, 'notes/plan.md', tag)['written']
    with pytest.raises(docs.DocError, match='unknown version'):
        docs.revert_doc(root, ROOTS, 'notes/plan.md', 'abcdefabcdef')


def test_revert_goes_through_the_conflict_path(note):
    root, path, tag = note
    r1 = edit(root, tag, '## Beta\nb!\n', section='Beta')
    r2 = edit(root, r1['version'], '## Gamma\nG!\n', section='Gamma')
    # the caller last read r1; Gamma changed since, Beta is reverted: both survive
    docs.revert_doc(root, ROOTS, 'notes/plan.md', tag, base_tag=r1['version'])
    text = path.read_text()
    assert 'b1' in text and 'b!' not in text and 'G!' in text
    # reverting to a version from before a later change to the same lines: conflict
    r3 = edit(root, docs.version_tag(text), '## Beta\nnewer\n', section='Beta')
    with pytest.raises(docs.DocConflict):
        docs.revert_doc(root, ROOTS, 'notes/plan.md', r1['version'], base_tag=docs.version_tag(text))
    result = docs.revert_doc(root, ROOTS, 'notes/plan.md', r1['version'], base_tag=docs.version_tag(text), merge=True)
    assert result['conflicted'] and docs.is_conflicted(root, 'notes/plan.md')
    assert log(root)[-1]['conflicted'] and log(root)[-1]['op'] == 'revert'
    with pytest.raises(docs.DocError, match='unresolved'):
        docs.revert_doc(root, ROOTS, 'notes/plan.md', tag)


def test_object_store_keeps_last_versions(note):
    root, path, tag = note
    version = tag
    seen = [tag]
    for i in range(6):
        version = edit(root, version, f'## Beta\nv{i}\n', section='Beta', keep=3)['version']
        seen.append(version)
    objects = {p.name for p in (root / '.tomville/doc-objects').iterdir()}
    assert set(seen[-3:]) <= objects and not set(seen[:3]) & objects
    docs.read_doc(root, ROOTS, 'notes/plan.md')
    old = root / '.tomville/doc-objects' / seen[-1]
    os.utime(old, (0, 0))
    docs.store_object(root, 'never logged\n')
    stale = root / '.tomville/doc-objects' / docs.version_tag('never logged\n')
    os.utime(stale, (0, 0))
    docs.prune_objects(root, 3)
    assert old.exists() and not stale.exists()  # logged versions are kept by count, unlogged ones expire


def test_bad_log_lines_are_skipped(note):
    root, path, tag = note
    edit(root, tag, 'x\n', mode='append')
    with open(root / docs.LOG, 'a') as stream:
        stream.write('not json\n{"path": 1}\n')
    assert len(log(root)) == 1


def test_cli_log_diff_revert_and_attribution(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lambda: None)
    base = ['-C', str(tmp_path), '--json']
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes/p.md').write_text(NOTE)

    def run(*argv, text=''):
        monkeypatch.setattr('sys.stdin', __import__('io').StringIO(text))
        code = main(['doc', *argv, *base])
        return code, json.loads(capsys.readouterr().out)

    tag = run('read', 'notes/p.md')[1]['version']
    assert run('edit', 'notes/p.md', '--base', tag, '--append', '--as', 'codex1', text='one\n')[0] == 0
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lambda: 'claude2')
    assert run('edit', 'notes/p.md', '--base', run('read', 'notes/p.md')[1]['version'], '--append', '--as', 'ignored', text='two\n')[0] == 0
    code, rows = run('log', 'notes/p.md')
    assert code == 0 and [r['who'] for r in rows if r['op'] == 'edit'] == ['codex1', 'claude2']
    assert run('log', 'notes/p.md', '-n', '1')[1][0]['who'] == 'claude2'
    code, out = run('diff', 'notes/p.md')
    assert code == 0 and '+two' in out['diff'] and '+one' not in out['diff']
    code, out = run('revert', 'notes/p.md', tag, '--as', 'tom')
    assert code == 0 and (tmp_path / 'notes/p.md').read_text() == NOTE
    assert run('log', 'notes/p.md')[1][-1]['op'] == 'revert'
    assert run('revert', 'notes/p.md', 'zzzzzzzzzzzz')[0] == 2
    monkeypatch.undo()
    (tmp_path / '.tomville').mkdir(exist_ok=True)
    (tmp_path / '.tomville/ville.toml').write_text('[docs]\nkeep_versions = 0\n')
    assert run('list')[0] == 2


# --- search, move and recoverable delete (M21) ---------------------------------------------

def test_search_titles_text_sections_and_safety(tmp_path):
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes/a.md').write_text('Before NEEDLE\n# Needle title\n## Child\nNeedle text\n```\n# fake needle\n```\n')
    (tmp_path / 'notes/code.py').write_text('needle')
    (tmp_path / 'notes/escape.md').symlink_to(tmp_path.parent / 'outside.md')
    hits = docs.search_docs(tmp_path, ('notes',), 'nEeDlE')
    assert [(h['line'], h['section']) for h in hits] == [(1, None), (2, 'Needle title'),
                                                               (4, 'Needle title > Child'), (6, 'Needle title > Child')]
    assert hits[2]['text'] == 'Needle text' and hits[2]['path'] == 'notes/a.md'
    assert docs.search_docs(tmp_path, ROOTS, 'absent') == []
    assert docs.search_docs(tmp_path, ROOTS, 'needle', 'missing') == []
    for text, folder, message in [(' ', 'notes', 'empty'), ('x', '..', 'outside'),
                                  ('x', 'private', 'not under'), ('x', 'notes/a.md', 'not a folder')]:
        with pytest.raises(docs.DocError, match=message):
            docs.search_docs(tmp_path, ('notes',), text, folder)


def test_move_keeps_history_versions_and_conflict_state(note):
    root, path, tag = note
    edited = edit(root, tag, 'tail\n', mode='append')
    history = log(root)
    docs.move_doc(root, ROOTS, 'notes/plan.md', 'notes/sub/renamed.md', who='codex1', keep=2)
    assert not path.exists()
    new_path = root / 'notes/sub/renamed.md'
    assert new_path.read_text() == NOTE + 'tail\n'
    entries = docs.log_doc(root, ROOTS, 'notes/sub/renamed.md')
    assert entries[:-1] == history
    assert entries[-1]['op'] == 'move' and entries[-1]['from_path'] == 'notes/plan.md'
    assert docs.load_object(root, tag) == NOTE
    assert '+tail' in docs.diff_doc(root, ROOTS, 'notes/sub/renamed.md', since=tag)['diff']
    docs.revert_doc(root, ROOTS, 'notes/sub/renamed.md', tag)
    assert new_path.read_text() == NOTE
    docs.edit_doc(root, ROOTS, 'notes/sub/renamed.md', tag, 'theirs\n')
    docs.edit_doc(root, ROOTS, 'notes/sub/renamed.md', tag, 'ours\n', merge=True)
    docs.move_doc(root, ROOTS, 'notes/sub/renamed.md', 'notes/final.md')
    assert docs.is_conflicted(root, 'notes/final.md')
    assert not docs.is_conflicted(root, 'notes/sub/renamed.md')
    with pytest.raises(docs.DocError, match='unresolved'):
        docs.edit_doc(root, ROOTS, 'notes/final.md', edited['version'], 'oops')


def test_move_refuses_targets_and_unsafe_paths(note, tmp_path):
    root, path, tag = note
    (root / 'notes/existing.md').write_text('keep')
    (root / 'notes/dangling.md').symlink_to(root / 'notes/missing.md')
    (root / 'notes/link').symlink_to(tmp_path.parent)
    for dest, message in [('notes/existing.md', 'already exists'), ('notes/plan.md', 'already exists'),
                          ('notes/dangling.md', 'already exists'), ('../out.md', 'outside'),
                          ('notes/link/out.md', 'outside'), ('notes/no.py', 'only .md'), ('out.md', 'not under')]:
        with pytest.raises(docs.DocError, match=message):
            docs.move_doc(root, ('notes',), 'notes/plan.md', dest)
        assert path.read_text() == NOTE
    assert (root / 'notes/existing.md').read_text() == 'keep'


def test_deleted_history_diff_and_restore(note):
    root, path, tag = note
    edited = edit(root, tag, 'tail\n', mode='append')
    deleted = docs.delete_doc(root, ROOTS, 'notes/plan.md', who='codex1', keep=1)
    assert not path.exists() and deleted['version'] == edited['version']
    entries = log(root)
    assert entries[-1]['op'] == 'delete' and entries[-1]['who'] == 'codex1'
    assert docs.load_object(root, deleted['version']) == NOTE + 'tail\n'
    assert '-tail' in docs.diff_doc(root, ROOTS, 'notes/plan.md')['diff']
    with pytest.raises(docs.DocConflict, match='deleted'):
        docs.revert_doc(root, ROOTS, 'notes/plan.md', deleted['version'], base_tag=deleted['version'])
    restored = docs.revert_doc(root, ROOTS, 'notes/plan.md', deleted['version'])
    assert restored['written'] and path.read_text() == NOTE + 'tail\n'
    assert log(root)[-1]['op'] == 'revert'
    with pytest.raises(docs.DocError, match='no deleted doc'):
        docs.revert_doc(root, ROOTS, 'notes/unknown.md', deleted['version'])


def test_delete_restore_exact_bytes_and_conflicts(tmp_path):
    path = tmp_path / 'notes/exact.md'
    path.parent.mkdir()
    content = b'# Exact\r\n\r\nno final newline'
    path.write_bytes(content)
    result = docs.delete_doc(tmp_path, ROOTS, 'notes/exact.md')
    docs.revert_doc(tmp_path, ROOTS, 'notes/exact.md', result['version'])
    assert path.read_bytes() == content
    path.write_text('<<<<<<< ours\nx\n=======\ny\n>>>>>>> theirs\n')
    result = docs.delete_doc(tmp_path, ROOTS, 'notes/exact.md')
    restored = docs.revert_doc(tmp_path, ROOTS, 'notes/exact.md', result['version'])
    assert restored['conflicted']
    with pytest.raises(docs.DocError, match='unresolved'):
        docs.edit_doc(tmp_path, ROOTS, 'notes/exact.md', result['version'], 'oops')


def test_cli_search_move_delete_restore(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lambda: None)
    base = ['-C', str(tmp_path), '--json']

    def run(*argv):
        code = main(['doc', *argv, *base])
        return code, json.loads(capsys.readouterr().out)

    assert run('new', 'notes/p.md', '--title', 'Find Me')[0] == 0
    assert run('search', 'find')[1][0]['section'] == 'Find Me'
    assert run('search', 'absent') == (0, [])
    assert run('move', 'notes/p.md', 'notes/new/q.md', '--as', 'codex1')[0] == 0
    assert run('log', 'notes/new/q.md')[1][-1]['who'] == 'codex1'
    code, deleted = run('delete', 'notes/new/q.md', '--as', 'tom')
    assert code == 0 and run('log', 'notes/new/q.md')[1][-1]['op'] == 'delete'
    assert run('revert', 'notes/new/q.md', deleted['version'])[0] == 0
    assert (tmp_path / 'notes/new/q.md').read_text() == '# Find Me\n\n'
    assert run('move', 'notes/new/q.md', '../escape.md')[0] == 2


def test_move_between_shared_notes_and_checkout(tmp_path):
    shared, checkout = tmp_path / 'shared', tmp_path / 'checkout'
    shared.mkdir()
    checkout.mkdir()
    original = docs.new_doc(shared, ROOTS, 'notes/p.md', 'Plan')
    docs.move_doc(shared, ROOTS, 'notes/p.md', 'docs/p.md', new_root=checkout, state_root=shared)
    assert not (shared / 'notes/p.md').exists()
    assert (checkout / 'docs/p.md').read_text() == '# Plan\n\n'
    assert [e['op'] for e in docs.log_doc(checkout, ROOTS, 'docs/p.md', state_root=shared)] == ['new', 'move']
    docs.delete_doc(checkout, ROOTS, 'docs/p.md', state_root=shared)
    docs.revert_doc(checkout, ROOTS, 'docs/p.md', original['version'], state_root=shared)
    assert not (checkout / '.tomville/doc-objects').exists()
    assert (checkout / 'docs/p.md').read_text() == '# Plan\n\n'


@pytest.mark.parametrize('outcome', ['success', 'existing', 'unavailable'])
def test_move_across_filesystems(note, monkeypatch, outcome):
    import errno

    root, source, tag = note
    original = source.read_bytes()
    target = root / 'notes/elsewhere/moved.md'
    link = os.link
    calls = []

    def cross_device(src, dest):
        calls.append((src, dest))
        if src == source:
            raise OSError(errno.EXDEV, 'Invalid cross-device link')
        assert src.parent == target.parent  # the staged copy lives on the destination filesystem
        assert src.read_bytes() == original
        if outcome == 'existing':
            target.write_text('racing writer\n')
        elif outcome == 'unavailable':
            raise OSError(errno.EOPNOTSUPP, 'Operation not supported')
        return link(src, dest)

    monkeypatch.setattr(os, 'link', cross_device)
    if outcome == 'success':
        docs.move_doc(root, ROOTS, 'notes/plan.md', 'notes/elsewhere/moved.md')
        assert not source.exists() and target.read_bytes() == original
        assert docs.log_doc(root, ROOTS, 'notes/elsewhere/moved.md')[-1]['op'] == 'move'
        docs.revert_doc(root, ROOTS, 'notes/elsewhere/moved.md', tag)
    else:
        message = 'already exists' if outcome == 'existing' else 'could not move'
        with pytest.raises(docs.DocError, match=message):
            docs.move_doc(root, ROOTS, 'notes/plan.md', 'notes/elsewhere/moved.md')
        assert source.read_bytes() == original
        assert not any(e['op'] == 'move' for e in docs.log_doc(root, ROOTS, 'notes/plan.md'))
        if outcome == 'existing':
            assert target.read_text() == 'racing writer\n'
        else:
            assert not target.exists()
    assert len(calls) == 2
    assert not list(target.parent.glob('.*.tmp'))
