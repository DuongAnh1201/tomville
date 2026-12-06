"""Tomville's local files are git-ignored by default (#190). Local git only: no herdr, no network."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tomville.cli import main
from tomville.core import ignore, ville
from tomville.core.settings import load_settings


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(__import__('os').environ):
        if name.startswith('TOMVILLE_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude'))  # never the real ~/.claude

    def no_network(args: list[str], project: Path) -> str:
        if args[:2] in (['git', 'remote'], ['git', 'config']):
            raise OSError('no remote')
        raise AssertionError(f'unexpected command: {args}')

    monkeypatch.setattr(ville, 'run_command', no_network)


def git(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(['git', '-C', str(project), *args], capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    project = tmp_path / 'project'
    project.mkdir()
    assert git(project, 'init', '-q').returncode == 0
    return project


def test_a_fresh_project_gets_the_block_and_a_second_run_changes_nothing(tmp_path: Path) -> None:
    assert ignore.install(tmp_path)
    first = (tmp_path / '.gitignore').read_bytes()
    assert first.decode() == ignore.block()
    assert first.decode().startswith('# tomville:start (local, generated; managed by tmv)\n/.tomville/*\n')
    assert not ignore.install(tmp_path)
    assert (tmp_path / '.gitignore').read_bytes() == first


def test_the_users_lines_and_order_are_kept(tmp_path: Path) -> None:
    mine = '.venv/\n# my notes\n/notes/\n!keep.me'  # no final newline
    (tmp_path / '.gitignore').write_text(mine)
    assert ignore.install(tmp_path)
    text = (tmp_path / '.gitignore').read_text()
    assert text == mine + '\n\n' + ignore.block()
    (tmp_path / '.gitignore').write_text(text + 'dist/\n')  # the user adds a line after the block
    assert not ignore.install(tmp_path)
    assert (tmp_path / '.gitignore').read_text().endswith(ignore.END + '\ndist/\n')


def test_only_the_block_is_replaced_and_line_endings_are_kept(tmp_path: Path) -> None:
    old = 'a\r\n# tomville:start (an older version)\r\n/.tomville/events.jsonl\r\n# tomville:end\r\nb\r\n'
    (tmp_path / '.gitignore').write_bytes(old.encode())
    assert ignore.install(tmp_path)
    text = (tmp_path / '.gitignore').read_bytes().decode()
    assert text == 'a\r\n' + ignore.block('\r\n') + 'b\r\n'
    assert text.count('# tomville:start') == 1 and '\n' not in text.replace('\r\n', '')


def test_a_broken_block_is_refused_and_left_alone(tmp_path: Path) -> None:
    (tmp_path / '.gitignore').write_text('# tomville:start\n/.tomville/*\n')
    with pytest.raises(ValueError, match='without'):
        ignore.install(tmp_path)
    assert (tmp_path / '.gitignore').read_text() == '# tomville:start\n/.tomville/*\n'


def test_git_agrees_on_what_is_ignored(repo: Path) -> None:
    ignore.install(repo)
    paths = ['.tomville/events.jsonl', '.tomville/events.lock', 'notes/timeline/2026-12-05.md', '.tomville/ville.toml',
             'notes/plan.md']
    ignored = set(git(repo, 'check-ignore', '--no-index', *paths).stdout.splitlines())
    assert ignored == {'.tomville/events.jsonl', '.tomville/events.lock', 'notes/timeline/2026-12-05.md'}


def test_tmv_new_ignores_the_state_files(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(['new', '--yes', '-C', str(repo)]) == 0
    assert 'gitignore: added the Tomville block to .gitignore' in capsys.readouterr().out
    for name in ('events.jsonl', 'events.lock', 'team.json', 'watch.json'):
        (repo / '.tomville' / name).write_text('{}\n')
    (repo / 'notes/timeline').mkdir(parents=True)
    (repo / 'notes/timeline/2026-12-05.md').write_text('# 2026-12-05\n')
    untracked = git(repo, 'status', '--short', '--untracked-files=all').stdout.split()
    assert untracked[1::2] == ['.gitignore', '.tomville/ville.toml', 'AGENTS.md']  # AGENTS.md: the team's rules
    contents = (repo / '.gitignore').read_bytes()
    assert main(['setup', '--yes', '-C', str(repo)]) == 0
    assert 'gitignore: already there' in capsys.readouterr().out
    assert (repo / '.gitignore').read_bytes() == contents


def test_no_gitignore_writes_nothing(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(['new', '--yes', '--no-gitignore', '-C', str(repo)]) == 0
    assert main(['setup', '--yes', '--no-gitignore', '-C', str(repo)]) == 0
    assert not (repo / '.gitignore').exists() and 'gitignore:' not in capsys.readouterr().out


def test_doctor_warns_without_the_block_and_is_quiet_with_it(repo: Path) -> None:
    missing = ignore.check(repo)
    assert (missing['ok'], missing['required']) == (False, False)
    assert 'no Tomville block' in str(missing['detail']) and missing['fix'].startswith('tmv setup')
    ignore.install(repo)
    assert ignore.check(repo)['ok'] and ignore.check(repo)['fix'] == ''
    with (repo / '.gitignore').open('a') as stream:
        stream.write('!/notes/timeline/\n')  # the user un-ignores the timeline after the block
    undone = ignore.check(repo)
    assert not undone['ok'] and 'notes/timeline/2026-01-01.md' in str(undone['detail'])


def test_the_rules_block_says_never_commit_them(tmp_path: Path) -> None:
    main(['new', '--yes', '--no-gitignore', '-C', str(tmp_path)])
    assert ("- Never commit Tomville's local files (.tomville/ state, notes/timeline/); they are git-ignored. "
            'If git status shows one as untracked, fix .gitignore with tmv setup instead of committing it.'
            in ville.rules_text(load_settings(tmp_path)))
