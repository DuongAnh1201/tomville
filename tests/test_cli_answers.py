"""Each agent's CLI profile from the setup answers (#159). No herdr, no network.

Every kind in ville.KINDS has a built-in file (#163), so these use kinds outside that list."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tomllib

import pytest

from tomville import cli
from tomville.core import clis, doctor, team, ville
from tomville.core.settings import AgentSpec, load_settings, settings_from_data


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


def scripted(answers: dict[str, str]) -> Callable[[str, str], str]:
    """Answer by the start of the question; everything else gets its default. Records the questions."""
    asked: list[str] = []

    def ask(question: str, default: str) -> str:
        asked.append(question)
        return next((value for start, value in answers.items() if question.startswith(start)), default)

    ask.asked = asked  # type: ignore[attr-defined]
    return ask


def answers_for(tmp_path: Path, kinds: dict[str, str], extra: dict[str, str]) -> ville.Answers:
    script = {'Boss agent': 'boss', 'Worker agents': 'w1,w2', 'Add a secretary': 'no', 'Board (': 'tasks-md',
              **{f'Kind of agent for {name}': kind for name, kind in kinds.items()}, **extra}
    return ville.ask_answers(tmp_path, 'V', scripted(script))


def ville_data(ask_answers: ville.Answers) -> dict[str, object]:
    return settings_from_data(ask_answers.data()).clis


# --- tmv new ------------------------------------------------------------------------------------

def test_built_in_kinds_add_nothing(tmp_path: Path) -> None:
    ask = scripted({'Boss agent': 'boss', 'Worker agents': 'w1', 'Add a secretary': 'no', 'Board (': 'tasks-md'})
    a = ville.ask_answers(tmp_path, 'V', ask)
    assert a.clis == {} and 'clis' not in a.data()
    assert not any('start options' in q or '--model' in q for q in ask.asked)


def test_other_kind_is_asked_once_and_saved(tmp_path: Path) -> None:
    ask = scripted({'Boss agent': 'boss', 'Worker agents': 'w1,w2', 'Add a secretary': 'no', 'Board (': 'tasks-md',
                    'Kind of agent for w1': 'goose', 'Kind of agent for w2': 'goose',
                    'Extra start options for goose': '--sandbox --approval-mode "auto edit"',
                    'Does goose take a model with --model': 'yes'})
    a = ville.ask_answers(tmp_path, 'V', ask)
    assert sum(q.startswith('Extra start options for goose') for q in ask.asked) == 1
    assert a.clis == {'goose': {'start_args': ['--sandbox', '--approval-mode', 'auto edit'], 'model_flag': '--model'}}
    path = ville.write_ville(tmp_path, a.data())
    saved = tomllib.loads(path.read_text())
    assert saved['clis'] == {'goose': {'start_args': ['--sandbox', '--approval-mode', 'auto edit'], 'model_flag': '--model'}}
    assert load_settings(tmp_path).clis == saved['clis']


def test_empty_answers_are_saved_as_no_options_and_no_model_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a = answers_for(tmp_path, {'w1': 'aider'}, {'Model for w1': 'aider-9'})
    assert a.clis == {'aider': {'start_args': [], 'model_flag': ''}}
    assert 'aider takes no --model, so the model aider-9 is not passed to it' in capsys.readouterr().out


def test_unbalanced_quotes_are_asked_again(tmp_path: Path) -> None:
    replies = iter(['--x "open', '--x'])

    def ask(question: str, default: str) -> str:
        return next(replies) if question.startswith('Extra start options') else default

    assert ville.cli_answers(ask, 'droid') == {'start_args': ['--x'], 'model_flag': ''}
    assert ville.cli_answers(scripted({}), 'codex') == {}  # built-in file: only empty options, nothing saved


# --- the loader and tmv up's start command ------------------------------------------------------

@pytest.mark.parametrize('model, expected', [('', ['--sandbox']), ('g-2', ['--sandbox', '-m', 'g-2'])])
def test_start_args_for_an_unknown_kind(model: str, expected: list[str]) -> None:
    user = {'goose': {'start_args': ['--sandbox'], 'model_flag': '-m'}}
    assert team.agent_cli_args(AgentSpec(name='w', kind='goose', model=model), user) == expected


def test_a_kind_without_a_model_flag_gets_no_model() -> None:
    user = {'crush': {'start_args': [], 'model_flag': ''}}
    assert team.agent_cli_args(AgentSpec(name='w', kind='crush', model='q-1'), user) == []
    assert team.agent_cli_args(AgentSpec(name='w', kind='crush', model='q-1')) == ['--model', 'q-1']  # no answers: defaults


def test_answers_go_over_the_built_in_profile_but_never_its_hooks() -> None:
    profile = clis.profile_for('codex', {'codex': {'start_args': ['--x'], 'model_flag': '-m'}})
    assert profile.start_args == ('--no-daemon', '--x') and profile.model_flag == '-m'
    assert profile.events == clis.load('codex').events and profile.owner_check == 'session'
    assert clis.profile_for('codex', {'goose': {'start_args': ['--y']}}) == clis.load('codex')


@pytest.mark.parametrize('ville_args, expected', [([], ['--no-daemon']), (['--x'], ['--no-daemon', '--x'])])
def test_ville_start_args_never_remove_the_built_in_ones(tmp_path: Path, ville_args: list[str], expected: list[str]) -> None:
    # #155: a hand-written [clis.codex] must not drop --no-daemon; the ville's options come after it.
    path = ville.write_ville(tmp_path, {'clis': {'codex': {'start_args': ville_args}}})
    settings = load_settings(path.parent.parent)
    spec = AgentSpec(name='codex1', kind='codex')
    assert team.agent_cli_args(spec, settings.clis) == expected
    assert team.agent_cli_args(AgentSpec(name='codex1', kind='codex', model='m'), settings.clis) == [*expected, '--model', 'm']


@pytest.mark.parametrize('key, value', [('hooks_file', 'settings.json'), ('events', {'stop': {'event': 'Stop'}}),
                                        ('answer_format', 'claude-json'), ('owner_check', 'pane'),
                                        ('quit_command', '/quit')])
def test_hook_keys_in_ville_toml_are_refused(key: str, value: object) -> None:
    with pytest.raises(ValueError, match=rf'\[clis.goose\] in .tomville/ville.toml: {key} not allowed; hooks'):
        settings_from_data({'clis': {'goose': {'start_args': [], key: value}}})


@pytest.mark.parametrize('table, problem', [
    ({'colour': 'red'}, 'unknown key colour; only start_args and model_flag'),
    ({'start_args': '--x'}, 'start_args must be a list'),
    ({'model_flag': 'model'}, 'model_flag must be an option'),
])
def test_bad_answers_are_refused(table: dict[str, object], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        settings_from_data({'clis': {'goose': table}})
    with pytest.raises(ValueError, match='not an agent kind'):
        settings_from_data({'clis': {'Bad Kind': {}}})


# --- tmv setup and tmv doctor -------------------------------------------------------------------

def gemini_ville(tmp_path: Path) -> Path:
    a = answers_for(tmp_path, {'w1': 'goose'}, {'Model for w1': 'goose-x'})
    ville.write_ville(tmp_path, a.data())
    return tmp_path


def test_setup_cli_redoes_the_questions_for_an_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    project = gemini_ville(tmp_path)
    assert load_settings(project).clis == {'goose': {'start_args': [], 'model_flag': ''}}
    monkeypatch.setattr(cli, 'prompt', scripted({'Extra start options for goose': '--sandbox',
                                                 'Does goose take a model': 'yes'}))
    assert cli.main(['-C', str(project), 'setup', 'cli', 'w1']) == 0
    assert '[clis.goose]' in capsys.readouterr().out
    assert load_settings(project).clis == {'goose': {'start_args': ['--sandbox'], 'model_flag': '--model'}}
    monkeypatch.setattr(cli, 'prompt', scripted({'Extra start options for claude': '--x'}))
    assert cli.main(['-C', str(project), 'setup', 'cli', 'boss']) == 0  # a built-in kind gets its options too
    assert load_settings(project).clis == {'goose': {'start_args': ['--sandbox'], 'model_flag': '--model'},
                                           'claude': {'start_args': ['--x']}}


def test_built_in_kind_asks_only_the_start_options(tmp_path: Path) -> None:
    ask = scripted({'Extra start options for gemini': '--sandbox'})
    answers = ville.cli_answers(ask, 'gemini')
    assert answers == {'start_args': ['--sandbox']} and ask.asked == ['Extra start options for gemini? (empty = none)']


def test_built_in_kind_is_shown_its_options_first(capsys: pytest.CaptureFixture[str]) -> None:
    ville.cli_answers(scripted({'Extra start options for codex': '--x'}), 'codex')
    assert 'built in: --no-daemon; yours are added after them' in capsys.readouterr().out


def test_unconfirmed_model_flag_is_asked_for_a_built_in_kind(tmp_path: Path) -> None:
    ask = scripted({'Extra start options for amp': '', 'Does amp take a model': 'yes'})
    assert ville.cli_answers(ask, 'amp') == {'model_flag': '--model'}
    assert any(q.startswith('Does amp take a model') for q in ask.asked)


def test_redo_cli_codex_saves_and_then_removes_the_options(tmp_path: Path) -> None:
    ville.write_ville(tmp_path, {'clis': {}})
    ville.redo_cli(tmp_path, 'codex', scripted({'Extra start options for codex': '--x'}))
    assert load_settings(tmp_path).clis == {'codex': {'start_args': ['--x']}}
    assert clis.profile_for('codex', load_settings(tmp_path).clis).start_args == ('--no-daemon', '--x')
    ville.redo_cli(tmp_path, 'codex', scripted({'Extra start options for codex': ''}))
    assert load_settings(tmp_path).clis == {}
    assert clis.profile_for('codex', {}).start_args == ('--no-daemon',)


def test_interactive_setup_offers_the_cli_questions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = gemini_ville(tmp_path)
    ask = scripted({'Redo the emoji test': 'no', 'Redo the CLI questions for goose': 'yes', 'Redo ': 'no',
                    'Extra start options for goose': '-s'})
    monkeypatch.setattr(cli, 'prompt', ask)
    assert cli.main(['-C', str(project), 'setup']) == 0
    assert load_settings(project).clis['goose'] == {'start_args': ['-s'], 'model_flag': ''}
    assert ville.asked_kinds(load_settings(project)) == ['goose']


def test_doctor_lists_each_agents_profile_and_features(tmp_path: Path) -> None:
    lines = {c['name']: c['detail'] for c in doctor.profile_checks(load_settings(gemini_ville(tmp_path)))}
    assert set(lines) == {'CLI boss', 'CLI w1', 'CLI w2'}
    assert lines['CLI w1'].startswith('kind goose, profile ville.toml; start options: none; '
                                      'model: not passed (goose takes no model flag): goose-x; on: none; off: ')
    assert 'Telegram approval routing' in lines['CLI w1'].split('off: ')[1]
    assert lines['CLI boss'].startswith('kind claude, profile built-in;') and 'on: Telegram approval routing' in lines['CLI boss']
    assert 'profile built-in;' in lines['CLI w2'] and 'off: Telegram denial notices' in lines['CLI w2']
    other = settings_from_data({'agents': {'x': {'kind': 'droid'}}})
    assert doctor.profile_checks(other)[0]['detail'].startswith('kind droid, profile none;')


def test_tmv_new_prints_the_setup_cli_hint_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    import argparse
    monkeypatch.setattr(cli, 'prompt', scripted({'Boss agent': 'boss', 'Worker agents': 'w1,w2', 'Add a secretary': 'no',
                                                 'Board (': 'tasks-md', 'Kind of agent for w1': 'gemini',
                                                 'Kind of agent for w2': 'codex'}))
    monkeypatch.setattr(ville, 'run_steps', lambda *a, **k: 0)
    args = argparse.Namespace(name='V', yes=False, config=None, claude_settings=None)
    assert cli.new_command(args, tmp_path, start=False) == 0
    assert capsys.readouterr().out.count('Extra start options for an agent: `tmv setup cli AGENT`.') == 1
