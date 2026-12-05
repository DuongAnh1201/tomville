"""Drafts keep Project-doc edits out of main until the lead applies them on a branch."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess

import pytest

from tomville.cli import main
from tomville.core import docs, drafts, messages, watch
from tomville.core.settings import OfficeSettings

ROOTS = ('.', 'notes')
BASE = '# Guide\n\n## First\none\n\n## Second\ntwo\n'


def git(root: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
               GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.com')
    return subprocess.run(['git', *args], cwd=root, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def no_agent() -> None:
    return None


def lead_agent() -> str:
    return 'claude'


def no_github(project: Path, repo: str, limit: int) -> dict[str, object]:
    return {}


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / 'main'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    (root / 'README.md').write_text(BASE)
    (root / '.gitignore').write_text('.tomville/\nnotes/\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'Initial')
    work = tmp_path / 'worker'
    git(root, 'worktree', 'add', '-q', '-b', 'draft-review', str(work))
    tag = docs.read_doc(root, ROOTS, 'README.md')['version']
    return root, work, tag


def test_save_update_list_show_drop_and_notify(repo: tuple[Path, Path, str]) -> None:
    root, work, tag = repo
    first = drafts.save_draft(root, ROOTS, 'README.md', tag, BASE.replace('one', 'draft one'), lead='boss')
    assert (root / 'README.md').read_text() == BASE and (work / 'README.md').read_text() == BASE
    assert first['base_tag'] == tag and first['base_text'] == BASE and first['who'] == 'tom'
    assert len(drafts.list_drafts(work, ROOTS)) == 1
    second = drafts.save_draft(work, ROOTS, 'README.md', tag, BASE.replace('one', 'updated'), 'codex1', lead='boss')
    assert second['id'] == first['id'] and second['time'] >= first['time']
    rows = drafts.list_drafts(root, ROOTS)
    assert len(rows) == 1 and rows[0]['who'] == 'codex1'
    assert 'text' not in rows[0] and 'base_text' not in rows[0]
    shown = drafts.show_draft(work, ROOTS, first['id'])
    assert '+updated' in shown['diff'] and '-one' in shown['diff'] and 'draft one' not in shown['diff']
    assert shown['text'] == second['text']
    notices = messages.LogFollower(messages.log_path(root)).read_new()
    assert [(notice.sender, notice.to, notice.via) for notice in notices] == [
        ('tom', 'boss', 'doc-draft'), ('codex1', 'boss', 'doc-draft')]
    assert notices[0].text == 'Draft README.md saved by tom'
    # Draft saves never alter the live doc's observation/history.
    assert [entry['op'] for entry in docs.log_doc(root, ROOTS, 'README.md')] == ['seen']
    assert git(root, 'status', '--porcelain') == ''
    assert drafts.drop_draft(work, ROOTS, first['id'])['dropped']
    assert drafts.list_drafts(root, ROOTS) == []
    with pytest.raises(docs.DocError, match='no draft'):
        drafts.show_draft(root, ROOTS, first['id'])


def test_apply_merges_and_keeps_draft(repo: tuple[Path, Path, str]) -> None:
    root, work, tag = repo
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, BASE.replace('one', 'draft one'))
    (work / 'README.md').write_text(BASE.replace('two', 'branch two'))
    # Move the ordinary history past its retention window. Applying to a different
    # checkout also records an outside edit, which prunes before the merge loads its base.
    current = tag
    for number in range(3):
        current = docs.edit_doc(root, ROOTS, 'README.md', current,
                                BASE.replace('two', f'root {number}'), keep=1)['version']
    assert not (root / '.tomville/doc-objects' / tag).exists()
    applied = drafts.apply_draft(work, ROOTS, entry['id'], who='claude', keep=1)
    assert applied['merged'] and applied['written']
    assert (root / 'README.md').read_text() == BASE.replace('two', 'root 2')
    assert (work / 'README.md').read_text() == BASE.replace('one', 'draft one').replace('two', 'branch two')
    assert drafts.list_drafts(root, ROOTS)[0]['id'] == entry['id']
    history = docs.log_doc(work, ROOTS, 'README.md', state_root=root)
    assert history[-1]['who'] == 'claude' and history[-1]['draft_id'] == entry['id']
    assert not drafts.apply_draft(work, ROOTS, entry['id'])['written']


def test_apply_conflict_leaves_file_and_draft(repo: tuple[Path, Path, str]) -> None:
    root, work, tag = repo
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, BASE.replace('one', 'draft one'))
    current = BASE.replace('one', 'branch one')
    (work / 'README.md').write_text(current)
    with pytest.raises(docs.DocConflict) as caught:
        drafts.apply_draft(work, ROOTS, entry['id'])
    assert '+branch one' in caught.value.diff
    assert (work / 'README.md').read_text() == current
    assert not docs.is_conflicted(work, 'README.md')
    assert drafts.show_draft(root, ROOTS, entry['id'])['text'] == BASE.replace('one', 'draft one')


def test_apply_refuses_main_detached_and_non_git(repo: tuple[Path, Path, str], tmp_path: Path) -> None:
    root, work, tag = repo
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, 'draft\n')
    with pytest.raises(docs.DocError, match='other than main'):
        drafts.apply_draft(root, ROOTS, entry['id'])
    git(work, 'checkout', '--detach', '-q')
    with pytest.raises(docs.DocError, match='other than main'):
        drafts.apply_draft(work, ROOTS, entry['id'])
    assert (root / 'README.md').read_text() == BASE
    plain = tmp_path / 'plain'
    plain.mkdir()
    (plain / 'README.md').write_text(BASE)
    docs.read_doc(plain, ROOTS, 'README.md')
    entry = drafts.save_draft(plain, ROOTS, 'README.md', tag, 'draft\n')
    with pytest.raises(docs.DocError, match='branch checkout'):
        drafts.apply_draft(plain, ROOTS, entry['id'])
    assert (plain / 'README.md').read_text() == BASE


def test_draft_safety(repo: tuple[Path, Path, str], tmp_path: Path) -> None:
    root, work, tag = repo
    (root / 'notes').mkdir()
    (root / 'notes/p.md').write_text(BASE)
    (root / 'alias.md').symlink_to(root / 'notes/p.md')
    (root / 'outside.md').symlink_to(tmp_path / 'outside.md')
    for path, message in [('notes/p.md', 'Team notes'), ('alias.md', 'Team notes'),
                          ('../escape.md', 'outside'), ('outside.md', 'symlink'), ('code.py', 'only .md'),
                          ('missing.md', 'no such doc')]:
        with pytest.raises(docs.DocError, match=message):
            drafts.save_draft(root, ROOTS, path, tag, 'no\n')
    with pytest.raises(docs.DocError, match='not under a docs root'):
        drafts.save_draft(root, ('docs',), 'README.md', tag, 'no\n')
    for bad_tag in ('../../elsewhere', 'a' * 12):
        with pytest.raises(docs.DocError, match='version'):
            drafts.save_draft(root, ROOTS, 'README.md', bad_tag, 'no\n')
    for bad_id in ('../README.md', 'not-an-id', 'a' * 15):
        for operation in (drafts.show_draft, drafts.drop_draft, drafts.apply_draft):
            with pytest.raises(docs.DocError, match='bad draft ID'):
                operation(work, ROOTS, bad_id)
    with pytest.raises(docs.DocError, match='does not match'):
        docs.edit_doc(root, ROOTS, 'README.md', tag, 'no\n', base_text='wrong base')
    assert not (root / drafts.FOLDER).exists()


def test_storage_safety_and_corrupt_draft(repo: tuple[Path, Path, str], tmp_path: Path) -> None:
    root, work, tag = repo
    outside = tmp_path / 'outside'
    outside.mkdir()
    folder = root / drafts.FOLDER
    folder.symlink_to(outside)
    with pytest.raises(docs.DocError, match='outside'):
        drafts.save_draft(root, ROOTS, 'README.md', tag, 'no\n')
    folder.unlink()
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, 'draft\n')
    stored = folder / f"{entry['id']}.json"
    stored.write_text('bad json')
    with pytest.raises(docs.DocError, match='invalid draft'):
        drafts.list_drafts(work, ROOTS)
    stored.write_text(json.dumps(dict(entry, path='../elsewhere.md')))
    with pytest.raises(docs.DocError, match='invalid draft'):
        drafts.show_draft(root, ROOTS, entry['id'])
    stored.unlink()
    stored.symlink_to(outside / 'fake.json')
    with pytest.raises(docs.DocError, match='symlinks'):
        drafts.save_draft(root, ROOTS, 'README.md', tag, 'no\n')


def test_empty_text_is_a_valid_edit(repo: tuple[Path, Path, str]) -> None:
    root, work, tag = repo
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, '')
    drafts.apply_draft(work, ROOTS, entry['id'])
    assert (work / 'README.md').read_bytes() == b''
    assert (root / 'README.md').read_text() == BASE


def test_watch_draft_save_update_and_own_filter(repo: tuple[Path, Path, str]) -> None:
    root, work, tag = repo
    cfg = OfficeSettings()
    entry = drafts.save_draft(root, ROOTS, 'README.md', tag, 'first\n')
    assert watch.doc_changes(root, cfg) == []  # first invocation is a silent baseline
    drafts.save_draft(work, ROOTS, 'README.md', tag, 'updated\n')
    found = watch.doc_changes(root, cfg)
    assert len(found) == 1 and found[0]['kind'] == 'draft' and found[0]['id'] == entry['id']
    assert watch.format_change(found[0]) == 'Draft README.md saved by tom'
    assert watch.doc_changes(root, cfg) == []
    drafts.save_draft(root, ROOTS, 'README.md', tag, 'own\n', who='claude')
    assert watch.doc_changes(root, cfg, me='claude') == []
    assert drafts.change_line({'path': 'doc\n.md', 'who': 'tom\x1b'}) == 'Draft doc .md saved by tom'


def test_watch_run_exits_for_draft(repo: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
    root, _, tag = repo
    monkeypatch.setattr(watch, 'fetch', no_github)
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lead_agent)

    def save_during_wait(seconds: float) -> None:
        drafts.save_draft(root, ROOTS, 'README.md', tag, 'new\n')

    found = watch.run(root, OfficeSettings(repo='owner/repo', check_seconds=10), sleep=save_during_wait)
    assert [watch.format_change(event) for event in found] == ['Draft README.md saved by tom']


def test_journal_torn_invalid_and_truncated_lines(repo: tuple[Path, Path, str]) -> None:
    root, _, tag = repo
    drafts.save_draft(root, ROOTS, 'README.md', tag, BASE)
    log = root / drafts.FOLDER / 'events.jsonl'
    line = log.read_text()
    log.write_text(line + 'broken\n{}\n{"half"')
    found, offset = drafts.read_log_since(root, 0)
    assert len(found) == 1
    assert drafts.read_log_since(root, offset) == ([], offset)
    log.write_text('')
    assert drafts.read_log_since(root, offset) == ([], 0)


def test_cli_drafts(repo: tuple[Path, Path, str], monkeypatch: pytest.MonkeyPatch,
                    capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    root, work, tag = repo
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', no_agent)

    def run(*argv: str, project: Path = root, text: str = '') -> tuple[int, dict[str, object] | list[dict[str, str]]]:
        monkeypatch.setattr('sys.stdin', io.StringIO(text))
        code = main(['doc', *argv, '-C', str(project), '--json'])
        return code, json.loads(capsys.readouterr().out)

    assert run('drafts') == (0, [])
    code, entry = run('draft', 'save', 'README.md', '--base', tag, '--as', 'tom', text=BASE.replace('one', 'new'))
    assert code == 0 and isinstance(entry, dict)
    draft_id = str(entry['id'])
    assert run('drafts', project=work)[1][0]['id'] == draft_id
    assert '+new' in run('draft', 'show', draft_id)[1]['diff']
    assert run('draft', 'apply', draft_id)[0] == 2
    (work / 'README.md').write_text(BASE.replace('one', 'branch'))
    code, conflict = run('draft', 'apply', draft_id, project=work)
    assert code == 3 and conflict['conflict']
    (work / 'README.md').write_text(BASE.replace('two', 'branch'))
    monkeypatch.setattr('tomville.core.tasks.agent_from_pane', lead_agent)
    assert run('draft', 'apply', draft_id, '--as', 'ignored', project=work)[0] == 0
    assert docs.log_doc(work, ROOTS, 'README.md', state_root=root)[-1]['who'] == 'claude'
    assert (root / 'README.md').read_text() == BASE
    assert run('draft', 'drop', draft_id)[0] == 0
    assert run('drafts')[1] == []
    assert run('draft', 'show', draft_id)[0] == 2
