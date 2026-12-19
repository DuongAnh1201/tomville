from __future__ import annotations

import inspect
import os
import shlex
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from tomville.core import settings


REPO_ROOT = Path(__file__).parents[1].resolve()
REPO_VILLE = REPO_ROOT / '.tomville' / 'ville.toml'
# Set inside a herdr pane; with them, pane lookups ask the real herdr (#245).
HERDR_VARIABLES = ('HERDR_ENV', 'HERDR_PANE_ID', 'HERDR_SOCKET_PATH')


class RealHerdrCall(BaseException):
    """A test started a real herdr. BaseException, so `except OSError` in the code can't hide it."""


@pytest.fixture(autouse=True)
def outside_herdr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests run as outside herdr, even when pytest runs in an agent's herdr pane (#245).
    A test that needs a pane sets these itself."""
    for name in HERDR_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def _real_herdr(programs: list[str], env: Mapping[str, str] | None, fakes: Path) -> str | None:
    """The real herdr among `programs`, or None (none is herdr, or it is a fake in the tests' temp folder)."""
    for program in programs:
        if Path(program).name != 'herdr':
            continue
        found = shutil.which(program, path=(env if env is not None else os.environ).get('PATH'))
        if not (found and Path(found).resolve().is_relative_to(fakes)):
            return found or program
    return None


def _popen_programs(args: object, executable: object, shell: bool) -> list[str]:
    """What a Popen call may start: `executable` (the shell, with shell=True), then every word of a
    shell command (`env herdr`, `a; herdr`) or argv[0]."""
    chosen = [os.fsdecode(executable)] if executable is not None else []  # type: ignore[call-overload]
    one = isinstance(args, (str, bytes, os.PathLike))
    words = [os.fsdecode(args)] if one else [os.fsdecode(word) for word in args]  # type: ignore[attr-defined]
    if not shell:
        return chosen + words[:1]
    lexer = shlex.shlex(words[0] if words else '', posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return chosen + list(lexer)
    except ValueError:  # unbalanced quotes: the shell will fail too, but check the plain words
        return chosen + (words[0].split() if words else [])


@pytest.fixture(autouse=True)
def no_real_herdr(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Fail any test that starts a real herdr: tests use recorded JSON in tests/fixtures/ (#245).
    Popen covers subprocess.run and asyncio subprocesses; execvp covers the attach path."""
    fakes = tmp_path_factory.getbasetemp().resolve()
    popen_init = subprocess.Popen.__init__
    popen_signature = inspect.signature(popen_init)

    def guarded_popen(self: subprocess.Popen, *args: object, **options: object) -> None:
        call = popen_signature.bind(self, *args, **options).arguments  # shell, env etc. may be positional
        env = call.get('env')
        programs = _popen_programs(call['args'], call.get('executable'), bool(call.get('shell')))
        if (herdr := _real_herdr(programs, env if isinstance(env, Mapping) else None, fakes)) is not None:
            raise RealHerdrCall(f'test started a real herdr ({herdr}); stub it instead')
        popen_init(self, *args, **options)  # type: ignore[arg-type]

    execvp = os.execvp

    def guarded_execvp(file: str, args: list[str]) -> None:
        if (herdr := _real_herdr([file], None, fakes)) is not None:
            raise RealHerdrCall(f'test would exec a real herdr ({herdr}); stub it instead')
        execvp(file, args)

    monkeypatch.setattr(subprocess.Popen, '__init__', guarded_popen)
    monkeypatch.setattr(os, 'execvp', guarded_execvp)


@pytest.fixture(autouse=True)
def reject_repo_ville(monkeypatch):
    """Tests must provide their own project instead of using the live ville."""
    read_toml = settings.read_toml

    def guarded_read_toml(path):
        if Path(path).resolve() == REPO_VILLE:
            pytest.fail(
                'test read the checkout\'s .tomville/ville.toml; '
                'use tmp_path and pass it as the project with -C'
            )
        return read_toml(path)

    monkeypatch.setattr(settings, 'read_toml', guarded_read_toml)


@pytest.fixture(autouse=True)
def isolate_hook_homes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hook setup tests must never read or write the real Claude/Codex configuration."""
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude-config'))
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'codex-config'))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line('markers', 'real_git_check: use the real "is this a git repository?" check of the CLI (#197)')


@pytest.fixture(autouse=True)
def projects_are_git_repos(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests use a plain temp folder as the project: count it as a git repository, so
    the CLI's refusal outside a repository (#197) only runs where a test asks for it."""
    if request.node.get_closest_marker('real_git_check') is None:
        from tomville import cli
        monkeypatch.setattr(cli, 'is_git_repo', lambda path: True)
