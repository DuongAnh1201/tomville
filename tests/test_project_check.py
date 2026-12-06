"""One worktree per agent, and no ville in the home folder or outside git (#197, #109 part 2).

No herdr, no network: temp folders, a scratch HOME and `git init` only.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tomville import cli
from tomville.cli import HOME_REFUSAL, main
from tomville.core import team, ville
from tomville.core.settings import AgentSpec, settings_from_data
from tomville.tui.app import TomvilleApp

pytestmark = pytest.mark.real_git_check

WORKTREE_LINE = ('- Workers: one worktree each, at .tomville/worktrees/<name>. Make a branch per issue inside it; '
                 'never create worktrees anywhere else.')


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """A scratch HOME and user settings, and no gh or git remote calls from `tmv new`."""
    for name in list(__import__('os').environ):
        if name.startswith('TOMVILLE_'):
            monkeypatch.delenv(name)
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    calls: list[list[str]] = []

    def no_network(args: list[str], project: Path) -> str:
        calls.append(args)
        if args[:2] in (['git', 'remote'], ['git', 'config']):
            raise OSError('no remote')
        raise AssertionError(f'unexpected command: {args}')

    monkeypatch.setattr(ville, 'run_command', no_network)
    return calls


def git_init(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(path)], check=True)
    return path


def refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2
    return capsys.readouterr().err


# --- the prompt and the rules ----------------------------------------------------------------------

@pytest.mark.parametrize('place', ['worktree', 'pane'])
def test_a_worker_is_told_its_one_worktree(tmp_path: Path, place: str) -> None:
    prompt = team.first_prompt(AgentSpec('codex1', 'codex', place=place), 'claude', {}, tmp_path)
    assert 'Your worktree is .tomville/worktrees/codex1, yours for good.' in prompt
    assert 'git switch -c <branch> origin/main' in prompt and 'never run git worktree add' in prompt
    assert prompt.startswith('Read AGENTS.md. Your lead is claude.')


def test_a_worker_in_the_project_folder_makes_branches_there(tmp_path: Path) -> None:
    prompt = team.first_prompt(AgentSpec('helper', 'claude', place='tab'), 'claude', {}, tmp_path)
    assert 'project folder' in prompt and 'never run git worktree add' in prompt and '.tomville/worktrees' not in prompt


def test_the_leads_prompt_is_unchanged(tmp_path: Path) -> None:
    specs = {'claude': AgentSpec('claude', 'claude', place='here'), 'codex1': AgentSpec('codex1', 'codex')}
    assert team.first_prompt(specs['claude'], 'claude', specs, tmp_path) == (
        f'Read AGENTS.md in {tmp_path}. You lead this team: codex1 (worker). '
        'Use tmv task for issues and tmv send for handoffs. Wait for the user’s goal.')


@pytest.mark.parametrize('source', ['github', 'tasks-md'])
def test_every_rules_block_has_the_worktree_line(source: str) -> None:
    settings = settings_from_data({'board': {'source': source, 'repo': 'o/r'}, 'team': {'lead': 'claude'}})
    assert WORKTREE_LINE in ville.rules_text(settings).splitlines()


# --- the home folder -------------------------------------------------------------------------------

@pytest.mark.parametrize('argv', [['status'], ['up'], ['down'], ['task', 'list'], ['send', 'codex1', 'hi'],
                                  ['watch'], ['doc', 'list'], ['setup'], ['new', '--yes'], []])
def test_the_home_folder_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    home = Path.home()
    git_init(home)  # even a home folder that is a repository is not a project
    assert HOME_REFUSAL in refused([*argv, '-C', str(home)], capsys)
    assert not (home / '.tomville').exists()


def test_demo_config_and_clis_work_in_the_home_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    home = str(Path.home())
    started: list[str] = []
    monkeypatch.setattr(TomvilleApp, 'run', lambda self: started.append('office'))
    assert main(['--demo', '-C', home]) == 0 and started == ['office']
    assert main(['status', '--demo', '-C', home]) == 0
    assert main(['config', 'path', '-C', home]) == 0
    assert main(['clis', '-C', home]) == 0
    with pytest.raises(SystemExit) as stop:
        main(['--version'])
    assert stop.value.code == 0


# --- folders that are not git repositories ---------------------------------------------------------

def test_new_outside_git_refuses_even_with_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    err = refused(['new', '--yes', '-C', str(plain)], capsys)
    assert "isn't a git repository" in err and '--not-git' in err
    assert not ville.has_ville(plain)


def test_new_not_git_creates_the_ville(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    assert main(['new', '--yes', '--not-git', '-C', str(plain), '--claude-settings', str(tmp_path / 'c.json')]) == 0
    assert ville.has_ville(plain) and WORKTREE_LINE in (plain / 'AGENTS.md').read_text()


@pytest.mark.parametrize(('answer', 'made'), [('', False), ('no', False), ('yes', True)])
def test_new_in_a_terminal_asks_first_and_no_is_the_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str], answer: str,
                                                             made: bool) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    asked: list[str] = []

    def reply(question: str) -> str:
        asked.append(question)
        return answer

    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('builtins.input', reply)
    argv = ['new', '--yes', '-C', str(plain), '--claude-settings', str(tmp_path / 'c.json')]
    if made:
        assert main(argv) == 0
    else:
        refused(argv, capsys)
    assert asked[0] == "This folder isn't a git repository. Create the ville anyway? (yes/no) [no]: "
    assert ville.has_ville(plain) is made


@pytest.mark.parametrize('argv', [['status'], ['task', 'list'], ['doc', 'list'], []])
def test_other_ville_commands_outside_git_say_git_init(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                       argv: list[str]) -> None:
    plain = tmp_path / 'plain'
    plain.mkdir()
    assert '`git init`' in refused([*argv, '-C', str(plain)], capsys)


def test_a_git_repository_and_its_subfolders_are_projects(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = git_init(tmp_path / 'repo')
    (repo / 'src').mkdir()
    assert cli.is_git_repo(repo) and cli.is_git_repo(repo / 'src') and not cli.is_git_repo(tmp_path)
    assert main(['new', '--yes', '-C', str(repo), '--claude-settings', str(tmp_path / 'c.json')]) == 0
    assert WORKTREE_LINE in (repo / 'AGENTS.md').read_text()
    for command in sorted(cli.VILLE_COMMANDS - {None}) + [None]:
        cli.check_project(command, repo / 'src', demo=False)  # not refused
