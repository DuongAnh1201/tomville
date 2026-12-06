"""Real-Git scratch worktrees and stubbed doctor dependencies; no live herdr."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from tomville import cli
from tomville.core import doctor, worktrees
from tomville.core.models import Agent


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'settings.toml'))
    project = tmp_path / 'repo'
    project.mkdir()
    git(project, 'init', '-b', 'main')
    git(project, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '--allow-empty', '-m', 'initial')
    return project


def git(project: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=project, text=True, capture_output=True, check=True).stdout


def test_only_external_worktree_reported_and_dirty_state_preserved(repo: Path) -> None:
    outside = repo.parent / 'old checkout'
    inside = repo / '.tomville/worktrees/worker'
    sibling = repo / '.tomville/worktrees-other/worker'
    git(repo, 'worktree', 'add', str(outside), '-b', 'legacy')
    git(repo, 'worktree', 'add', str(inside), '-b', 'worker')
    git(repo, 'worktree', 'add', str(sibling), '-b', 'sibling')
    dirty = outside / 'unfinished.txt'
    dirty.write_text('preserve this work')
    before = git(repo, 'worktree', 'list', '--porcelain')
    check = worktrees.external_check(repo)
    assert not check['ok'] and not check['required']
    entries = check['worktrees']
    assert entries == [{'path': str(outside), 'branch': 'legacy', 'dirty': True},
                       {'path': str(sibling), 'branch': 'sibling', 'dirty': False}]
    assert 'uncommitted changes' in check['detail']
    assert 'git worktree remove' in check['fix'] and '#196' in check['fix']
    assert git(repo, 'worktree', 'list', '--porcelain') == before
    assert dirty.read_text() == 'preserve this work'
    # Running doctor from a managed checkout still excludes the main and managed paths.
    assert worktrees.external_check(inside)['worktrees'] == entries


def test_main_only_has_no_warning(repo: Path) -> None:
    assert worktrees.external_check(repo)['ok']
    assert worktrees.external_check(repo)['worktrees'] == []


def test_detached_and_unusual_paths(repo: Path) -> None:
    path = repo.parent / 'quote " and newline\ncheckout'
    git(repo, 'worktree', 'add', '--detach', str(path))
    assert worktrees.external_check(repo)['worktrees'] == [{'path': str(path), 'branch': '(detached)', 'dirty': False}]


@pytest.mark.parametrize('mode', ['timeout', 'budget', 'missing'])
def test_status_failures_still_list_checkout(repo: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    path = repo.parent / 'old'
    git(repo, 'worktree', 'add', str(path), '-b', 'legacy')
    original = worktrees.run_command
    calls: list[list[str]] = []

    def run(args: list[str], project: Path, *, timeout: float = 30) -> str:
        if 'status' in args:
            calls.append(args)
            assert 0 < timeout <= .5
            if mode == 'timeout':
                raise subprocess.TimeoutExpired(args, timeout)
            raise OSError('fixture missing checkout')
        assert timeout == 1
        return original(args, project, timeout=timeout)

    ticks = [0]

    def clock() -> float:
        ticks[0] += 1
        return 0. if ticks[0] == 1 else 4.

    if mode == 'budget':
        monkeypatch.setattr(worktrees.time, 'monotonic', clock)
    monkeypatch.setattr(worktrees, 'run_command', run)
    check = worktrees.external_check(repo)
    assert not check['ok'] and not check['required']
    [entry] = check['worktrees']
    assert entry['path'] == str(path) and entry['dirty'] is None and entry['error']
    assert len(calls) == (0 if mode == 'budget' else 1)


def test_doctor_json_and_text_carry_warning_without_failing(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    outside = repo.parent / 'old'
    git(repo, 'worktree', 'add', str(outside), '-b', 'legacy')
    (outside / 'unfinished.txt').write_text('unfinished')
    monkeypatch.setenv('HERDR_ENV', '1')

    async def agents() -> list[Agent]:
        return []

    def unavailable(name: str) -> str | None:
        return '/fixture/herdr' if name == 'herdr' else None

    def recorded(args: list[str], project: Path, **kwargs: object) -> str:
        return 'herdr 0.9.5' if '--version' in args else ''

    monkeypatch.setattr(doctor, 'agent_list', agents)
    monkeypatch.setattr(doctor.shutil, 'which', unavailable)
    monkeypatch.setattr(doctor, 'run_command', recorded)
    monkeypatch.setattr(doctor.EventReader, 'update_board', lambda self: [])
    monkeypatch.setattr(cli, 'dependency_checks', lambda: [])
    (repo / '.tomville').mkdir()
    (repo / '.tomville/ville.toml').write_text('[board]\nsource="tasks-md"\n')
    assert cli.main(['doctor', '--json', '-C', str(repo)]) == 0
    result = json.loads(capsys.readouterr().out)
    check = next(row for row in result['checks'] if row['name'] == 'External worktrees')
    assert not check['required'] and not check['ok'] and result['problems'] == 0
    assert check['worktrees'] == [{'path': str(outside), 'branch': 'legacy', 'dirty': True}]
    assert cli.main(['doctor', '-C', str(repo)]) == 0
    text = capsys.readouterr().out
    assert 'WARN External worktrees' in text and 'branch legacy' in text and 'uncommitted changes' in text
    assert (outside / 'unfinished.txt').read_text() == 'unfinished'
