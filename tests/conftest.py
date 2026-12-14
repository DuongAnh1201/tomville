from pathlib import Path

import pytest

from tomville.core import settings


REPO_ROOT = Path(__file__).parents[1].resolve()
REPO_VILLE = REPO_ROOT / '.tomville' / 'ville.toml'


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
