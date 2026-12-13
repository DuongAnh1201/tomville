import json
from pathlib import Path

import pytest

from tomville.cli import main
from tomville.core import ville
from tomville.core.settings import OfficeSettings, load_settings, settings_from_data


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in list(__import__('os').environ):
        if name.startswith('TOMVILLE_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude'))  # never the real ~/.claude
    calls = []

    def no_network(args, project):  # never gh or git remote from a test
        calls.append(args)
        if args[:2] in (['git', 'remote'], ['git', 'config']):
            raise OSError('no remote')
        raise AssertionError(f'unexpected command: {args}')

    monkeypatch.setattr(ville, 'run_command', no_network)
    return calls


def scripted(*answers):
    it = iter(answers)
    asked = []

    def ask(question, default):
        asked.append(question)
        value = next(it)
        return default if value is None else value

    ask.asked = asked
    return ask


def test_questions_for_lead_and_workers(tmp_path):
    ask = scripted('Tom ville', 'lead', 'boss', 'w1, w2', None, None, None, None, None, None, None, None, 'no', 'dog', 'sheep', 'cat', 'tasks-md', '30', 'no', None)
    a = ville.ask_answers(tmp_path, None, ask)
    assert (a.name, a.shape, a.lead, a.workers) == ('Tom ville', 'lead', 'boss', ['w1', 'w2'])
    assert a.pets == {'boss': 'dog', 'w1': 'sheep', 'w2': 'cat'}
    assert (a.source, a.check_seconds, a.style) == ('tasks-md', 30, 'ascii')
    settings = settings_from_data(a.data())
    assert settings.name == 'Tom ville' and settings.lead == 'boss' and settings.pets['w1'] == {'sprite': 'sheep'}
    assert settings.style == 'ascii' and settings.source == 'tasks-md'


def wizard(tmp_path, *agent_answers, tail=('dog', 'sheep', 'cat', 'tasks-md', '30', 'yes', None)):
    ask = scripted('V', 'lead', 'boss', 'w1,w2', *agent_answers, *tail)
    return ville.ask_answers(tmp_path, None, ask)


def test_agent_defaults_with_a_secretary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ville, 'run_command', lambda args, project: 'tom@example.com\n')
    a = wizard(tmp_path, *[None] * 8, None, None, None, None, tail=(None,) * 4 + ('tasks-md', '30', 'yes', None))  # yes, kind, model, email
    assert list(a.agent_specs) == ['boss', 'w1', 'w2', 'secretary']
    assert a.agent_specs['boss'] == {'kind': 'claude', 'model': '', 'place': 'here'}
    assert a.agent_specs['w1'] == {'kind': 'codex', 'model': '', 'place': 'worktree'}
    assert a.agent_specs['secretary'] == {'kind': 'claude', 'model': 'claude-haiku-5-5', 'place': 'tab', 'role': 'secretary', 'email': 'tom@example.com'}
    settings = settings_from_data(a.data())
    assert list(settings.agents) == ['boss', 'w1', 'w2', 'secretary'] and settings.agents['secretary'].role == 'secretary'
    assert set(settings.pets) == {'boss', 'w1', 'w2', 'secretary'}


def test_custom_model_each_place_and_no_secretary(tmp_path):
    a = wizard(tmp_path, 'claude', 'claude-opus-5-5', 'goose', 'goose-x', '--sandbox', 'yes', 'tab', 'codex', '', 'pane', 'no',
               tail=(None,) * 3 + ('tasks-md', '30', 'yes', None))
    assert a.agent_specs == {
        'boss': {'kind': 'claude', 'model': 'claude-opus-5-5', 'place': 'here'},
        'w1': {'kind': 'goose', 'model': 'goose-x', 'place': 'tab'},
        'w2': {'kind': 'codex', 'model': '', 'place': 'pane'},
    }
    assert a.secretary == '' and 'secretary' not in settings_from_data(a.data()).agents
    assert a.clis == {'goose': {'start_args': ['--sandbox'], 'model_flag': '--model'}}  # built-in kinds add nothing


def test_bad_place_and_kind_are_asked_again(tmp_path):
    a = wizard(tmp_path, None, None, 'Bad Kind!', 'codex', '', 'moon', 'tab', None, None, None, 'no', tail=(None,) * 3 + ('tasks-md', '30', 'yes', None))
    assert a.agent_specs['w1'] == {'kind': 'codex', 'model': '', 'place': 'tab'}


def test_questions_for_a_pipeline_and_bad_answers_are_asked_again(tmp_path):
    ask = scripted(None, 'pipeline', 'plan coder test', None, None, None, 'github', None, 'x', '5', '15', None, None)
    a = ville.ask_answers(tmp_path, 'Pipe', ask)
    settings = settings_from_data(a.data())
    assert settings.team == 'pipeline' and settings.stages == ('plan', 'coder', 'test') and settings.lead is None
    assert set(settings.pets) == {'plan', 'coder', 'test'}
    assert a.check_seconds == 15 and a.style == 'emoji'


def test_repo_from_the_origin_remote(tmp_path, monkeypatch):
    for url, repo in [
        ('https://github.com/DuongAnh1201/tomville.git', 'DuongAnh1201/tomville'),
        ('git@github.com:owner/name.git', 'owner/name'),
        ('https://github.com/owner/name', 'owner/name'),
        ('https://example.com/owner/name.git', ''),
    ]:
        monkeypatch.setattr(ville, 'run_command', lambda args, project, url=url: url)
        assert ville.github_repo(tmp_path) == repo


def test_ville_file_must_load(tmp_path):
    with pytest.raises(ValueError):
        ville.write_ville(tmp_path, {'style': 'neon'})
    assert not ville.has_ville(tmp_path)


def settings(source='github', lead='claude', workers=('codex1',), repo=''):
    return ville.Answers('v', 'lead', lead, list(workers), source=source, repo=repo)


def make_settings(**kw):
    return settings_from_data(settings(**kw).data())


def test_labels_only_missing_ones_are_created(monkeypatch):
    seen = []

    def fake(args, project):
        seen.append(args)
        if args[:3] == ['gh', 'label', 'list']:
            return json.dumps([{'name': 'status:todo'}, {'name': 'agent:claude'}])
        return ''

    monkeypatch.setattr(ville, 'run_command', fake)
    created = ville.ensure_labels(None, make_settings(repo='o/r'))
    assert created == ['status:doing', 'status:review', 'agent:codex1']
    creates = [a for a in seen if a[:3] == ['gh', 'label', 'create']]
    assert [a[3] for a in creates] == created and all(a[-2:] == ['--repo', 'o/r'] for a in creates)


def test_no_labels_for_a_tasks_md_board(isolated):
    assert ville.ensure_labels(None, make_settings(source='tasks-md')) == []
    assert isolated == []


def test_rules_are_created_appended_and_refreshed(tmp_path: Path) -> None:
    s = make_settings()
    assert ville.install_rules(tmp_path, s) == [tmp_path / 'AGENTS.md']  # neither file: AGENTS.md
    first = (tmp_path / 'AGENTS.md').read_text()
    assert 'tmv send' in first and 'tmv task take' in first
    assert ville.install_rules(tmp_path, s) == []  # again: nothing changes
    (tmp_path / 'CLAUDE.md').write_text('# Mine\n\nkeep this')
    changed = ville.install_rules(tmp_path, make_settings(source='tasks-md'))
    assert {p.name for p in changed} == {'AGENTS.md', 'CLAUDE.md'}
    assert (tmp_path / 'CLAUDE.md').read_text() == '@AGENTS.md\n\n# Mine\n\nkeep this'  # imports the rules, no copy
    agents = (tmp_path / 'AGENTS.md').read_text()
    assert agents.count(ville.RULES_START) == 1 and 'TASKS.md' in agents and 'tmv task' not in agents  # replaced in place


def test_hook_matches_the_one_in_claude_settings() -> None:
    assert ville.HOOK_COMMAND == 'tmv hook claude-pre-tool-use'


def test_hook_added_kept_and_updated(tmp_path):
    path = tmp_path / 'settings.json'
    other = {'matcher': '^(startup)$', 'hooks': [{'type': 'command', 'command': 'echo hi'}]}
    path.write_text(json.dumps({'model': 'x', 'hooks': {'SessionStart': [other], 'PreToolUse': [{'matcher': 'Edit', 'hooks': []}]}}))
    assert ville.install_hook(path) == 'added'
    data = json.loads(path.read_text())
    assert data['model'] == 'x' and data['hooks']['SessionStart'] == [other]
    assert data['hooks']['PreToolUse'][1] == {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': ville.HOOK_COMMAND, 'timeout': 10}]}
    assert ville.install_hook(path) == 'unchanged'
    data['hooks']['PreToolUse'][1]['hooks'][0]['command'] = 'tmv hook claude-pre-tool-use # old'
    path.write_text(json.dumps(data))
    assert ville.install_hook(path) == 'updated'
    assert json.loads(path.read_text())['hooks']['PreToolUse'][1]['hooks'][0]['command'] == ville.HOOK_COMMAND
    assert len(json.loads(path.read_text())['hooks']['PreToolUse']) == 3


def test_hook_refuses_a_file_it_does_not_understand(tmp_path):
    path = tmp_path / 'settings.json'
    path.write_text('[1]')
    with pytest.raises(ValueError):
        ville.install_hook(path)
    path.write_text('{oops')
    with pytest.raises(ValueError):
        ville.install_hook(path)
    assert path.read_text() == '{oops'


def test_new_yes_makes_a_working_ville(tmp_path, capsys, isolated):
    assert main(['new', 'Tom ville', '--yes', '-C', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    settings = load_settings(tmp_path)
    assert (settings.name, settings.source, settings.lead, settings.style) == ('Tom ville', 'tasks-md', 'claude', 'emoji')
    assert set(settings.pets) == {'claude', 'codex1', 'codex2', 'secretary'}
    assert list(settings.agents) == ['claude', 'codex1', 'codex2', 'secretary'] and settings.agents['claude'].place == 'here'
    assert 'labels: not needed' in out and 'rules: written to AGENTS.md' in out and 'hook: added' in out
    assert (tmp_path / 'AGENTS.md').exists()
    hook = json.loads((tmp_path / 'claude' / 'settings.json').read_text())
    assert hook['hooks']['PreToolUse'][0]['hooks'][0]['command'] == ville.HOOK_COMMAND
    with pytest.raises(SystemExit) as exit:  # already a ville
        main(['new', '--yes', '-C', str(tmp_path)])
    assert exit.value.code == 2


def test_new_asks_the_questions(tmp_path, monkeypatch):
    answers = iter(['Mine', 'lead', 'claude', 'codex1', '', '', '', '', 'worktree', 'no', 'cat', 'dog', 'tasks-md', '60', 'yes', 'no', 'no'])
    monkeypatch.setattr('builtins.input', lambda text: next(answers))
    assert main(['new', '-C', str(tmp_path), '--claude-settings', str(tmp_path / 'c.json')]) == 0
    assert load_settings(tmp_path).name == 'Mine' and (tmp_path / 'c.json').exists()


def test_cancelled_wizard_leaves_nothing_behind(tmp_path, monkeypatch, capsys):
    def eof(text):
        raise EOFError

    monkeypatch.setattr('builtins.input', eof)
    assert main(['new', '-C', str(tmp_path)]) == 1
    assert not ville.has_ville(tmp_path) and 'cancelled' in capsys.readouterr().err


def test_setup_needs_a_ville(tmp_path):
    with pytest.raises(SystemExit) as exit:
        main(['setup', '--yes', '-C', str(tmp_path)])
    assert exit.value.code == 2


def test_setup_redoes_parts_and_reports_failures(tmp_path, monkeypatch, capsys):
    assert main(['new', '--yes', '-C', str(tmp_path)]) == 0
    (tmp_path / 'AGENTS.md').unlink()
    (tmp_path / 'claude' / 'settings.json').unlink()
    capsys.readouterr()
    assert main(['setup', '--yes', '--style', 'ascii', '--theme', 'game-boy', '-C', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'rules: written to AGENTS.md' in out and 'hook: added' in out
    settings = load_settings(tmp_path)
    assert (settings.style, settings.theme) == ('ascii', 'game-boy')
    monkeypatch.setattr(ville, 'ensure_labels', lambda *a: (_ for _ in ()).throw(OSError('gh is not logged in')))
    assert main(['setup', '--yes', '-C', str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert 'labels: FAILED: gh is not logged in' in out and 'hook: unchanged' in out  # the rest still ran


def test_setup_asks_per_part(tmp_path, monkeypatch, capsys):
    assert main(['new', '--yes', '-C', str(tmp_path)]) == 0
    (tmp_path / 'claude' / 'settings.json').unlink()
    capsys.readouterr()
    answers = iter(['no', 'no', 'no', 'yes'])  # emoji test, labels, rules, hook
    monkeypatch.setattr('builtins.input', lambda text: next(answers))
    assert main(['setup', '-C', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert 'hook: added' in out and 'rules:' not in out and 'labels:' not in out


def test_bare_tomville_offers_new_in_a_project_without_a_ville(tmp_path, monkeypatch):
    started = []

    class FakeApp:
        def __init__(self, **kw):
            started.append(kw['settings'])

        def run(self):
            pass

    monkeypatch.setattr('tomville.tui.app.TomvilleApp', FakeApp)
    monkeypatch.setattr('sys.stdin.isatty', lambda: True)
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    answers = iter(['yes', 'Offered', 'lead', 'claude', 'codex1', '', '', '', '', 'worktree', 'no', 'cat', 'dog', 'tasks-md', '60', 'yes', 'no', 'no'])
    monkeypatch.setattr('tomville.core.launch.installed', lambda: False)  # like CI: no herdr, so no start question
    monkeypatch.setattr('builtins.input', lambda text: next(answers))
    assert main(['-C', str(tmp_path)]) == 0
    assert ville.has_ville(tmp_path) and started[0].name == 'Offered'
    started.clear()
    assert main(['-C', str(tmp_path)]) == 0  # has a ville now: no questions (input would raise)
    assert started[0].name == 'Offered'


def test_bare_tomville_does_not_ask_without_a_terminal(tmp_path, monkeypatch):
    monkeypatch.setattr('tomville.tui.app.TomvilleApp', lambda **kw: type('A', (), {'run': lambda self: None})())
    assert main(['-C', str(tmp_path)]) == 0
    assert not ville.has_ville(tmp_path)


def test_telegram_question_defaults_to_no(tmp_path: Path) -> None:
    ask = scripted('V', 'lead', 'boss', 'w1', *[None] * 10, 'dog', 'sheep', 'tasks-md', '30', 'yes', None)
    a = ville.ask_answers(tmp_path, None, ask)
    assert ask.asked[-1].startswith('Connect a Telegram chat to this ville?') and a.telegram is False


def test_telegram_question_yes_and_other_shapes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ask = scripted('V', 'lead', 'boss', 'w1', *[None] * 10, 'dog', 'sheep', 'tasks-md', '30', 'yes', 'yes')
    assert ville.ask_answers(tmp_path, None, ask).telegram is True
    ask = scripted(None, 'pipeline', 'plan coder', None, None, 'tasks-md', '15', None)
    a = ville.ask_answers(tmp_path, None, ask)
    assert a.telegram is False and not any('Telegram' in q for q in ask.asked)
    assert "Sorry, we haven't done Telegram for the pipeline team yet" in capsys.readouterr().out


def test_new_runs_telegram_setup_only_on_yes(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr('tomville.cli.telegram_setup', lambda project, args: calls.append(project))
    assert main(['new', '--yes', '-C', str(tmp_path)]) == 0  # --yes keeps no
    assert calls == []
    answers = iter(['Mine', 'lead', 'claude', 'codex1', '', '', '', '', 'worktree', 'no', 'cat', 'dog', 'tasks-md', '60', 'yes', 'yes', 'no'])
    monkeypatch.setattr('builtins.input', lambda text: next(answers))
    other = tmp_path / 'other'
    other.mkdir()
    assert main(['new', '-C', str(other), '--claude-settings', str(tmp_path / 'c.json')]) == 0
    assert calls == [other.resolve()]


def test_rules_mention_telegram_only_when_it_is_on(tmp_path):
    off = settings_from_data({'name': 'V', 'team': {'lead': 'claude'}, 'board': {'source': 'tasks-md'}})
    on = settings_from_data({'name': 'V', 'team': {'lead': 'claude'}, 'board': {'source': 'tasks-md'}, 'telegram': {'enabled': True, 'bot': '@v_bot', 'id': 'k3f9k3f9k3f9'}})
    assert 'Telegram' not in ville.rules_text(off) and 'tmv reply' not in ville.rules_text(off)
    text = ville.rules_text(on)
    assert '`📱 Tom (Telegram):`' in text and 'tmv reply "text"' in text and 'Agents not in `[telegram] from` never use `tmv reply`' in text


def test_rules_skip_a_claude_md_that_imports_agents_md(tmp_path):
    (tmp_path / 'AGENTS.md').write_text('# Rules\n')
    (tmp_path / 'CLAUDE.md').write_text('@AGENTS.md\n\n## Notes\n\n- mine\n\n' + ville.rules_text(make_settings()))
    changed = ville.install_rules(tmp_path, make_settings())
    assert {p.name for p in changed} == {'AGENTS.md', 'CLAUDE.md'}
    assert (tmp_path / 'CLAUDE.md').read_text() == '@AGENTS.md\n\n## Notes\n\n- mine\n'
    assert (tmp_path / 'AGENTS.md').read_text().count(ville.RULES_START) == 1
    assert ville.install_rules(tmp_path, make_settings()) == []


@pytest.mark.parametrize('claude_md', ['@AGENTS.md\n', '@AGENTS.md'])
def test_rules_leave_a_claude_md_that_only_imports_agents_md(tmp_path: Path, claude_md: str) -> None:
    # #150: AGENTS.md is the one rulebook; CLAUDE.md is just the import line and stays exactly that.
    (tmp_path / 'CLAUDE.md').write_text(claude_md)
    changed = ville.install_rules(tmp_path, make_settings())
    assert [p.name for p in changed] == ['AGENTS.md']
    assert (tmp_path / 'CLAUDE.md').read_text() == claude_md
    assert ville.RULES_START in (tmp_path / 'AGENTS.md').read_text()
    assert ville.install_rules(tmp_path, make_settings()) == []


# --- the secretary works with any team (#139) --------------------------------------------------

def secretary_ville(lead_kind: str = 'claude', worker_kind: str = 'claude', email: str = 'owner@example.invalid',
                    source: str = 'github', from_: list[str] | None = None) -> OfficeSettings:
    agents = {'boss': {'kind': lead_kind, 'place': 'here'}, 'helper2': {'kind': worker_kind, 'place': 'pane'},
              'clerk': {'kind': 'claude', 'model': 'claude-haiku-5-5', 'place': 'tab', 'role': 'secretary',
                        **({'email': email} if email else {})}}
    telegram = {'enabled': True, 'bot': '@v_bot', 'id': 'k3f9k3f9k3f9', 'from': from_} if from_ is not None else {}
    return settings_from_data({'name': 'Acme', 'team': {'lead': 'boss'}, 'board': {'source': source, 'repo': 'o/r'},
                               'agents': agents, **({'telegram': telegram} if telegram else {})})


def prompts(conf: OfficeSettings, project: Path) -> dict[str, str]:
    from tomville.core import team
    return {name: team.first_prompt(spec, 'boss', conf.agents, project) for name, spec in conf.agents.items()}


def test_claude_only_project_gets_agents_md_and_an_import(tmp_path: Path) -> None:
    (tmp_path / 'CLAUDE.md').write_text('# Mine\n\n' + ville.rules_text(make_settings()))  # an old block from #141
    conf = secretary_ville()
    assert ville.install_rules(tmp_path, conf) == [tmp_path / 'AGENTS.md', tmp_path / 'CLAUDE.md']
    agents, claude = (tmp_path / 'AGENTS.md').read_text(), (tmp_path / 'CLAUDE.md').read_text()
    assert agents == ville.rules_text(conf) and '### Secretary' in agents and '`clerk` is the secretary' in agents
    assert claude == '@AGENTS.md\n\n# Mine\n' and ville.RULES_START not in claude
    assert ville.install_rules(tmp_path, conf) == []  # idempotent
    said = prompts(conf, tmp_path)
    assert said['clerk'].startswith(f'Read the Secretary part of the Tomville rules in AGENTS.md in {tmp_path}.')
    assert said['boss'].startswith(f'Read AGENTS.md in {tmp_path}.') and said['helper2'].startswith('Read AGENTS.md.')
    assert not any('CLAUDE.md' in text for text in said.values())


def test_neither_file_gives_only_agents_md(tmp_path: Path) -> None:
    assert ville.install_rules(tmp_path, secretary_ville()) == [tmp_path / 'AGENTS.md']
    assert not (tmp_path / 'CLAUDE.md').exists()


def test_both_files_keep_one_block_in_agents_md(tmp_path: Path) -> None:
    (tmp_path / 'AGENTS.md').write_text('# Rules\n\n- be kind\n')
    (tmp_path / 'CLAUDE.md').write_text('# Claude notes\n')
    conf = secretary_ville(worker_kind='codex')
    assert ville.install_rules(tmp_path, conf) == [tmp_path / 'AGENTS.md', tmp_path / 'CLAUDE.md']
    assert (tmp_path / 'AGENTS.md').read_text() == '# Rules\n\n- be kind\n\n' + ville.rules_text(conf)
    assert (tmp_path / 'CLAUDE.md').read_text() == '@AGENTS.md\n\n# Claude notes\n'
    assert ville.install_rules(tmp_path, conf) == []


def test_empty_claude_md_just_imports(tmp_path: Path) -> None:
    (tmp_path / 'CLAUDE.md').write_text(ville.rules_text(make_settings()))
    ville.install_rules(tmp_path, make_settings())
    assert (tmp_path / 'CLAUDE.md').read_text() == '@AGENTS.md\n'


def test_no_secretary_no_secretary_part() -> None:
    assert '### Secretary' not in ville.rules_text(make_settings())
    conf = settings_from_data({'name': 'V', 'team': {'lead': 'boss'}, 'agents': {'boss': {'kind': 'codex', 'place': 'here'}}})
    assert '### Secretary' not in ville.rules_text(conf)


def test_secretary_without_email_sends_none(tmp_path: Path) -> None:
    conf = secretary_ville(email='')
    text = ville.rules_text(conf)
    assert '**No email:** `[agents.clerk] email` is not set' in text and 'Email the user' not in text
    assert 'The lead tells `clerk`' not in text  # nothing to report: only issues
    on = ville.rules_text(secretary_ville(email='', from_=['clerk']))
    assert 'Review: #N, PR #P by <agent>. Tell the user on Telegram.' in on
    assert 'send no email (none is configured)' in prompts(conf, tmp_path)['clerk']


def test_secretary_on_a_tasks_md_board() -> None:
    text = ville.rules_text(secretary_ville(source='tasks-md'))
    assert 'a new row in `TASKS.md`' in text and 'gh ' not in text.split('### Secretary')[1]


def test_secretary_telegram_only_when_it_may_reply() -> None:
    assert 'tmv reply --diff P' in ville.rules_text(secretary_ville(from_=['clerk', 'lead']))
    assert '**Telegram:**' not in ville.rules_text(secretary_ville(from_=['lead']))
    assert '**Telegram:**' not in ville.rules_text(secretary_ville())
