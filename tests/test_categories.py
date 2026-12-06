"""Data schemes and optional adapters; fixtures only, no live agents or network."""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

import pytest

from tomville.cli import main
from tomville.core import categories as cat, timeline
from tomville.core.board.github import GitHubBoard
from tomville.core.board.tasks_md import TasksMarkdownBoard
from tomville.core.doctor import category_check
from tomville.core.events import EventReader, parse_agents
from tomville.core.models import AgentAppeared, CardChanged, Event, ReportedEvent, TimelineEvent, TimelineType
from tomville.core.settings import AgentSpec, OfficeSettings, load_settings, settings_from_data

FIXTURES = Path(__file__).parent / 'fixtures'
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
NAMES = ['planning', 'development', 'research', 'review', 'testing', 'documentation', 'deployment', 'coordination']


def test_lead_pipeline_and_overrides() -> None:
    scheme = cat.CategoryScheme.load(OfficeSettings())
    assert scheme.names() == NAMES
    assert scheme.get('unknown').name == 'unknown' and 'unknown' not in scheme.names()
    assert scheme.guess('REVIEWING changes') == 'review'
    assert scheme.guess('preview') == 'unknown'
    settings = OfficeSettings(categories={'design': {'label': 'Design', 'words': ['figma', 'mockup']},
                                           'review': {'words': ['review', 'qa']}})
    custom = cat.CategoryScheme.load(settings)
    assert custom.names() == NAMES + ['design']
    assert custom.get('review').label == 'Review' and custom.get('review').labels == ('review',)
    assert custom.guess('FIGMA mockup') == 'design' and custom.guess('QA') == 'review'
    pipeline = cat.CategoryScheme.load(OfficeSettings(team='pipeline', stages=('plan', 'build', 'verify')))
    assert pipeline.names() == ['plan', 'build', 'verify']
    assert pipeline.get('build') == cat.Category('build', 'build', ('build',), ('build',))


@pytest.mark.parametrize('table, key', [
    ({'review': {'surprise': True}}, 'review.surprise'),
    ({'unknown': {}}, 'reserved'), ({'idle': {}}, 'reserved'), ({'blocked': {}}, 'reserved'),
    ({'Bad_Name': {}}, '[a-z]'), ({'review': {'label': ''}}, 'review.label'),
    ({'review': {'words': 'review'}}, 'review.words'), ({'review': {'words': [' ']}}, 'review.words'),
    ({'review': {'labels': [1]}}, 'review.labels'),
])
def test_invalid_schemes_validate_even_off(table: dict[str, object], key: str) -> None:
    with pytest.raises(ValueError) as error:
        OfficeSettings(categories=table)
    assert 'ville.toml/config' in str(error.value) and key in str(error.value)


def test_bad_agent_default_lists_active_choices() -> None:
    with pytest.raises(ValueError, match='agents.ana.work_category "desing".*choose from planning,') as error:
        OfficeSettings(agents={'ana': AgentSpec(name='ana', kind='codex', work_category='desing')},
                       categories={'design': {'words': ['figma']}})
    assert str(error.value).endswith('design')


def test_precedence_inference_and_no_guess_from_names() -> None:
    scheme = cat.CategoryScheme.load(OfficeSettings(categories={'design': {'words': ['figma']}}))
    event = ReportedEvent('agent', TimelineType.MESSAGE_SENT, 'research figma', agent='testing', task_id='T1')
    record = timeline.normalize(event, {}, now=NOW)
    explicit = cat.categorize(record, event, scheme, {'T1': 'review'}, {'testing': 'design'})
    assert (explicit.category, explicit.inferred) == ('review', False)
    default = cat.categorize(record, event, scheme, {}, {'testing': 'design'})
    assert (default.category, default.inferred) == ('design', False)
    guessed = cat.categorize(record, event, scheme, {}, {})
    assert (guessed.category, guessed.inferred) == ('research', True)  # scheme order wins
    fallback = cat.categorize(record, event, scheme, {'T1': 'not-in-scheme'}, {})
    assert (fallback.category, fallback.inferred) == ('research', True)
    default = cat.categorize(record, event, scheme, {'T1': 'not-in-scheme'}, {'testing': 'review'})
    assert (default.category, default.inferred) == ('review', False)
    from tomville.core.models import Agent, Status
    appeared = AgentAppeared(Agent('review', 'codex', Status.IDLE, 'pane'))
    result = cat.categorize(timeline.normalize(appeared, {}, now=NOW), appeared, scheme, {}, {})
    assert (result.category, result.inferred) == ('unknown', True)


def test_plain_and_categorized_logs_mix(tmp_path: Path) -> None:
    store = timeline.TimelineStore(tmp_path)
    wrapped = cat.CategorizedTimeline(store)
    record = timeline.normalize(ReportedEvent('agent', TimelineType.MESSAGE_SENT, 'test'), {}, now=NOW)
    store.append(record)
    plain = store.path.read_bytes()
    wrapped.append(cat.CategorizedEvent(record, 'testing', False))
    lines = store.path.read_bytes().splitlines()
    expected = json.loads(plain)
    expected.update(work_category='testing', work_category_inferred=False)
    assert json.loads(lines[1]) == expected
    assert store.read() == [record, record]
    assert wrapped.read() == [cat.CategorizedEvent(record, 'unknown', True), cat.CategorizedEvent(record, 'testing', False)]
    with store.path.open('a') as output:
        output.write(json.dumps(dict(expected, future_field=3)) + '\ninvalid\n')
    assert len(store.read()) == len(wrapped.read()) == 3


def test_boards_side_tables_and_category_only_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / 'TASKS.md'
    path.write_text('| id | title | status | agent | category |\n|---|---|---|---|---|\n| T1 | item | todo | - | review |\n')
    board = TasksMarkdownBoard(path)
    reader = EventReader(tmp_path, board=board)
    reader.update_board()
    assert board.categories == {'T1': 'review'}
    path.write_text(path.read_text().replace('| review |', '| design |'))
    assert reader.update_board() == [] and board.categories == {'T1': 'design'}
    assert cat.categorized_cards(list(reader.cards.values()), cat.CategoryScheme.load(OfficeSettings()), board.categories)[0].category == 'unknown'
    issues = json.loads((FIXTURES / 'github_issues.json').read_text())
    issue = next(i for i in issues if 'pull_request' not in i)
    issue['labels'].append({'name': 'category:review'})
    responses = iter(['HTTP/2.0 200 OK\nETag: fixture\n\n' + json.dumps(issues), 'HTTP/2.0 304 Not Modified\n\n'])

    def run(args: list[str]) -> str:
        return next(responses)

    github = GitHubBoard(tmp_path, 'owner/repo')
    monkeypatch.setattr(github, '_run', run)
    cards = github.fetch()
    assert github.categories == {f'#{issue["number"]}': 'review'}
    assert github.fetch() == cards and github.categories == {f'#{issue["number"]}': 'review'}


def test_setting_sources_config_command_and_doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / 'user.toml'
    monkeypatch.setenv('TOMVILLE_CONFIG', str(config))
    assert main(['config', 'set', 'work_categories', 'true']) == 0
    assert load_settings(tmp_path).work_categories
    monkeypatch.setenv('TOMVILLE_WORK_CATEGORIES', 'false')
    assert not load_settings(tmp_path).work_categories
    assert load_settings(tmp_path, work_categories=True).work_categories
    assert category_check(OfficeSettings())['detail'] == 'off'
    assert category_check(OfficeSettings(work_categories=True, categories={'design': {}}))['detail'] == 'on (lead + ville.toml): ' + ', '.join(NAMES + ['design'])
    with pytest.raises(ValueError, match='boolean'):
        settings_from_data({'work_categories': 'yes'})


@pytest.mark.parametrize('enabled', [False, True])
def test_app_fixture_check_on_and_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    from tomville.tui import app as ui
    agents = parse_agents(json.loads((FIXTURES / 'herdr_named_agents.json').read_text()))
    settings = OfficeSettings(source='tasks-md', work_categories=enabled,
                              categories={'design': {'words': ['figma']}},
                              agents={'codex1': AgentSpec(name='codex1', kind='codex', work_category='design')})
    tasks = tmp_path / 'TASKS.md'
    tasks.write_text('| id | title | status | agent | category |\n|---|---|---|---|---|\n| T1 | item | doing | codex1 | review |\n')
    normalize = timeline.normalize

    def fixed_id() -> uuid.UUID:
        return uuid.UUID(int=1)

    def fixed(event: Event, known: dict[str, object], source: str = 'github') -> TimelineEvent:
        return normalize(event, known, source, now=NOW)

    monkeypatch.setattr(timeline.uuid, 'uuid4', fixed_id)
    monkeypatch.setattr(ui, 'normalize', fixed)

    async def check() -> None:
        app = ui.TomvilleApp(project=tmp_path, settings=settings, live=False)
        async with app.run_test(size=(140, 40)):
            app.reader.update_agents(agents)
            app.reader.update_board()
            events = [CardChanged(app.reader.cards['T1'], None), AgentAppeared(agents[1]),
                      ReportedEvent('fixture', TimelineType.MESSAGE_SENT, 'figma mockup')]
            for event in events:
                app.handle_event(event)
            store = timeline.TimelineStore(tmp_path)
            if enabled:
                items = cat.CategorizedTimeline(store).read()
                assert [(i.category, i.inferred) for i in items] == [('review', False), ('design', False), ('design', True)]
                assert len(store.read()) == 3
            else:
                expected = timeline.TimelineStore(tmp_path / 'baseline')
                for event in events:
                    expected.append(fixed(event, app.reader.agents, settings.source))
                assert store.path.read_bytes() == expected.path.read_bytes()
                assert all('work_category' not in json.loads(line) for line in store.path.read_text().splitlines())

    asyncio.run(check())


def test_models_identical_to_main() -> None:
    root = Path(__file__).parents[1]
    # The shared contract changes only through the lead. Last change: herdr's state_change_seq on
    # Agent and AgentStatusChanged (#202, approved by Tom); categories never touch it (#181).
    expected = "1506a334e8452ac61bd984aa51632090a0a2df05d00b84acd3ba113847e41b15"
    assert hashlib.sha256((root / 'src/tomville/core/models.py').read_bytes()).hexdigest() == expected


@pytest.mark.parametrize('enabled', [False, True])
def test_doctor_command_category_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                      capsys: pytest.CaptureFixture[str], enabled: bool) -> None:
    from tomville.core import doctor, events
    from tomville.core import ville
    monkeypatch.setenv('TOMVILLE_CONFIG', str(tmp_path / 'user.toml'))
    monkeypatch.setenv('HERDR_ENV', '1')
    ville.write_ville(tmp_path, {'board': {'source': 'tasks-md'}, 'work_categories': enabled,
                                'categories': {'design': {'words': ['figma']}}})

    async def listing() -> list[object]:
        return []

    def command(args: list[str], project: Path) -> str:
        if args == ['herdr', '--version']:
            return 'herdr 0.9.5'
        return '[]'

    def executable(name: str) -> str:
        return '/bin/herdr'

    def no_board(reader: EventReader) -> list[Event]:
        return []

    monkeypatch.setattr(doctor, 'agent_list', listing)
    monkeypatch.setattr(doctor, 'run_command', command)
    monkeypatch.setattr(doctor.shutil, 'which', executable)
    monkeypatch.setattr(events.EventReader, 'update_board', no_board)
    assert main(['doctor', '-C', str(tmp_path)]) == 0
    text = capsys.readouterr().out
    detail = 'on (lead + ville.toml): ' + ', '.join(NAMES + ['design']) if enabled else 'off'
    assert 'Work categories: ' + detail in text


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('stages, expected, skipped', [
    (['spec', 'code_review'], ['spec', 'code_review'], {}),
    (['Build', 'test'], ['test'], {'Build': 'invalid category name'}),
    (['spec', 'idle'], ['spec'], {'idle': 'reserved category name'}),
])
def test_legacy_pipeline_stages_never_break_loading(
        enabled: bool, stages: list[str], expected: list[str], skipped: dict[str, str]) -> None:
    settings = settings_from_data({'team': {'shape': 'pipeline', 'stages': stages}, 'work_categories': enabled})
    scheme = cat.CategoryScheme.load(settings)
    assert scheme.names() == expected
    assert scheme.skipped_stages.keys() == skipped.keys()
    line = category_check(settings)['detail']
    for stage, reason in skipped.items():
        assert reason in scheme.skipped_stages[stage]
        assert f'{stage} ({reason}' in line
    if not skipped:
        assert 'skipped stages' not in line


def test_underscore_categories_are_valid_and_explicit_overrides_stay_strict() -> None:
    settings = settings_from_data({'categories': {'code_review': {'words': ['qa']}},
                                   'agents': {'ana': {'kind': 'codex', 'work_category': 'code_review'}}})
    assert cat.CategoryScheme.load(settings).guess('QA') == 'code_review'
    for name in ('Build', 'idle'):
        with pytest.raises(ValueError):
            settings_from_data({'team': {'shape': 'pipeline', 'stages': [name]}, 'categories': {name: {}}})
        with pytest.raises(ValueError, match='work_category'):
            settings_from_data({'team': {'shape': 'pipeline', 'stages': [name]},
                                'agents': {'ana': {'kind': 'codex', 'work_category': name}}})


@pytest.mark.parametrize('status', ['working', 'blocked', 'done', 'idle', 'unknown'])
def test_status_events_never_supply_guess_text(status: str) -> None:
    from tomville.core.models import Agent, AgentStatusChanged, Status
    scheme = cat.CategoryScheme.load(OfficeSettings(categories={'review': {'words': [status]}}))
    agent = Agent('review', 'codex', Status(status), 'pane')
    for event in (AgentAppeared(agent), AgentStatusChanged('review', Status.UNKNOWN, Status(status))):
        assert cat.event_text(event) == ''
        record = timeline.normalize(event, {}, now=NOW)
        result = cat.categorize(record, event, scheme, {}, {})
        assert (result.category, result.inferred) == ('unknown', True)
        default = cat.categorize(record, event, scheme, {}, {'review': 'review'})
        assert (default.category, default.inferred) == ('review', False)
    assert 'working' not in cat.CategoryScheme.load(OfficeSettings()).get('development').words
