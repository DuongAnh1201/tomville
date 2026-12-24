"""Create and repair a ville: `tmv new` and `tmv setup`. No UI code here.

A ville is `.tomville/ville.toml` in the project, plus three things set up around
it: the GitHub board labels, the `tmv send` / `tmv task` rules in `AGENTS.md`
(`CLAUDE.md` imports it when present), and hooks for the configured agent CLIs
(as their `tomville/clis/<kind>.toml` profiles list them), including logging direct
`herdr agent prompt` calls.
Every step is safe to run again.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import tomli_w

from tomville.core import clis
from tomville.core.commands import run_command
from tomville.core.settings import AgentSpec, OfficeSettings, read_toml, settings_from_data
from tomville.core.sprites import available_pets

MIN_CHECK_SECONDS = 10  # as in ReaderSettings
VILLE = Path('.tomville') / 'ville.toml'
RULES_START, RULES_END = '<!-- tomville:start -->', '<!-- tomville:end -->'
HOOK_COMMAND = 'tmv hook claude-pre-tool-use'
HOOK_MARKER = 'tmv hook claude-pre-tool-use'
# Tomville's hooks, in the order they are written: (marker that finds our entry, command, timeout).
# Which of them a CLI gets, and under which event and matcher, comes from its clis/<kind>.toml.
TOMVILLE_HOOKS = {
    'prompt-log': (HOOK_MARKER, HOOK_COMMAND, 10),
    'ask-user-question': ('tmv hook ask-user-question', 'tmv hook ask-user-question', 660),
    'permission-request': ('tmv hook permission-request', 'tmv hook permission-request', 660),
    'permission-denied': ('tmv hook permission-denied', 'tmv hook permission-denied', 10),
    'stop': ('tmv hook stop', 'tmv hook stop', 10),
}
RULER = '|..|..|..|..|..|..|..|..|\n|🐱|🐶|🐑|🐸|🦊|🐼|🤖|👾|'
Ask = Callable[[str, str], str]  # (question, default) -> answer
KINDS = ('claude', 'codex', 'gemini', 'cursor', 'opencode', 'copilot', 'pi', 'amp', 'grok', 'qwen', 'kimi')  # a few `herdr agent start --kind` values
ANY_KIND = re.compile(r'[a-z][a-z0-9-]*')
PLACES = ('worktree', 'tab', 'pane')  # the lead is always `here`
SECRETARY_MODEL = 'claude-haiku-5-5'


def ville_path(project: Path) -> Path:
    return project / VILLE


def has_ville(project: Path) -> bool:
    return ville_path(project).exists()


@dataclass
class Answers:
    name: str
    shape: str = 'lead'
    lead: str = 'claude'
    workers: list[str] = field(default_factory=lambda: ['codex1', 'codex2'])  # pipeline: the stages
    pets: dict[str, str] = field(default_factory=dict)
    source: str = 'github'
    repo: str = ''
    check_seconds: float = 60
    watch: bool = False
    style: str = 'emoji'
    agent_specs: dict = field(default_factory=dict)  # lead shape: name -> [agents.NAME] table, in order
    secretary: str = ''  # name of the secretary in agent_specs, if any
    telegram: bool = False  # run `tmv telegram setup` after the ville is saved
    clis: dict[str, dict[str, object]] = field(default_factory=dict)  # kind -> [clis.KIND] answers

    @property
    def agents(self) -> list[str]:
        return ([self.lead] if self.shape == 'lead' else []) + self.workers

    def data(self) -> dict:
        team: dict = {'shape': self.shape}
        if self.shape == 'lead':
            team['lead'] = self.lead
        else:
            team['stages'] = self.workers
        board: dict = {'source': self.source, 'check_seconds': self.check_seconds, 'watch': self.watch}
        if self.repo and self.source == 'github':
            board['repo'] = self.repo
        data = {
            'name': self.name,
            'style': self.style,
            'team': team,
            'board': board,
            'pets': {a: {'sprite': self.pets.get(a) or default_pet(i)} for i, a in enumerate(self.agents + ([self.secretary] if self.secretary else []))},
        }
        if self.agent_specs:
            data['agents'] = self.agent_specs
        if self.clis:
            data['clis'] = self.clis
        return data


def default_pet(index: int) -> str:
    pets = available_pets()
    return pets[index % len(pets)]


def github_repo(project: Path) -> str:
    """`owner/repo` from the `origin` remote, or '' when there isn't one."""
    try:
        url = run_command(['git', 'remote', 'get-url', 'origin'], project)
    except (OSError, subprocess.SubprocessError):
        return ''
    match = re.search(r'github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$', url)
    return match.group(1) if match else ''


def names(text: str) -> list[str]:
    return [n for n in re.split(r'[,\s]+', text.strip()) if n]


def ask_answers(project: Path, name: str | None, ask: Ask) -> Answers:
    """The create-a-ville questions. `ask(question, default)` returns the answer."""
    a = Answers(name=ask('Name of the ville', name or project.name.replace('-', ' ').title() + ' ville'))
    a.shape = _choice(ask, 'Team shape (lead = boss + workers, pipeline = stages in a row)', 'lead', ('lead', 'pipeline'))
    if a.shape == 'lead':
        a.lead = ask('Boss agent', 'claude').strip() or 'claude'
        a.workers = names(ask('Worker agents (comma separated)', 'codex1,codex2')) or ['codex1']
        _ask_agents(project, a, ask)
    else:
        a.workers = names(ask('Pipeline stages in order (comma separated)', 'planner,coder,tester')) or ['planner']
    pets = available_pets()
    for i, agent in enumerate(a.agents + ([a.secretary] if a.secretary else [])):
        a.pets[agent] = _choice(ask, f'Pet for {agent} ({", ".join(pets)})', default_pet(i), tuple(pets))
    a.repo = github_repo(project)
    a.source = _choice(ask, 'Board (github = GitHub Issues, tasks-md = TASKS.md)', 'github' if a.repo else 'tasks-md', ('github', 'tasks-md'))
    if a.source == 'github':
        a.repo = ask('GitHub repository (owner/name, empty = this folder\'s)', a.repo).strip()
    a.check_seconds = _number(ask, 'Check the board every how many seconds', 60)
    if a.source == 'github':
        a.watch = _choice(ask, f'Should the lead check GitHub every {a.check_seconds:g} s for new issues, PRs, reviews and CI?', 'no', ('yes', 'no')) == 'yes'
    a.style = calibrate(ask)
    if a.shape == 'lead':
        a.telegram = ask('Connect a Telegram chat to this ville? (yes/no)', 'no').strip().lower().startswith('y')
    else:
        print(f"  Sorry, we haven't done Telegram for the {a.shape} team yet")
    return a


def _ask_agents(project: Path, a: Answers, ask: Ask) -> None:
    """Kind, model and place per agent, then the optional secretary (lead shape)."""
    kind = _kind(ask, a.lead, 'claude')
    a.agent_specs[a.lead] = {'kind': kind, 'model': _model(ask, a.lead), 'place': 'here'}
    _cli(ask, a, kind, a.agent_specs[a.lead]['model'])
    for worker in a.workers:
        kind = _kind(ask, worker, 'codex')
        model = _model(ask, worker)
        _cli(ask, a, kind, model)
        a.agent_specs[worker] = {
            'kind': kind,
            'model': model,
            'place': _choice(ask, f'Where does {worker} work (worktree = own git worktree, tab, pane)', 'worktree', PLACES),
        }
    if ask('Add a secretary to file issues and email you when work is finished? (yes/no)', 'yes').strip().lower().startswith('y'):
        name = 'secretary'
        while name in a.agent_specs:
            name += '2'
        kind = _kind(ask, name, 'claude')  # any kind, like a worker
        model = _model(ask, name, SECRETARY_MODEL if kind == 'claude' else '')
        _cli(ask, a, kind, model)
        email = ask('Email address for the secretary', git_email(project)).strip()
        a.secretary = name
        a.agent_specs[name] = {'kind': kind, 'model': model, 'place': 'tab', 'role': 'secretary', **({'email': email} if email else {})}


def _kind(ask: Ask, agent: str, default: str) -> str:
    while True:
        value = ask(f'Kind of agent for {agent} ({", ".join(KINDS)}, or any kind herdr knows)', default).strip().lower() or default
        if ANY_KIND.fullmatch(value):
            return value
        print('  a kind is a lowercase word such as claude or codex')


def _model(ask: Ask, agent: str, default: str = '') -> str:
    return ask(f'Model for {agent} (empty = the CLI\'s default)', default).strip()


def _cli(ask: Ask, a: Answers, kind: str, model: str) -> None:
    """Ask once per kind without a built-in CLI file; a built-in kind needs no answers in `tmv new`."""
    if kind not in clis.known_kinds() and kind not in a.clis:
        a.clis[kind] = cli_answers(ask, kind)
    if model and kind in a.clis and not a.clis[kind]['model_flag']:
        print(f'  {kind} takes no --model, so the model {model} is not passed to it')


def cli_answers(ask: Ask, kind: str) -> dict[str, object]:
    """The `[clis.KIND]` answers for any kind: extra start options, and the model flag for a kind without
    a built-in file or whose built-in file does not confirm it (`model_unconfirmed`, #171).

    Built-in start options are shown first and the answer is added after them. An empty answer leaves no
    `start_args` (the built-in ones stay); with nothing left the result is {}."""
    built_in = clis.load(kind) if kind in clis.known_kinds() else None
    if built_in:
        print(f"  built in: {shlex.join(built_in.start_args) or 'none'}; yours are added after them")
    while True:
        try:
            args = shlex.split(ask(f'Extra start options for {kind}? (empty = none)', '').strip())
            break
        except ValueError:
            print('  type the options as on a command line, with matching quotes')
    answers: dict[str, object] = {'start_args': args} if args or built_in is None else {}
    if built_in is None or built_in.model_unconfirmed:
        takes = ask(f'Does {kind} take a model with --model? (yes/no)', 'no').strip().lower().startswith('y')
        answers['model_flag'] = '--model' if takes else ''
    return clis.check_user(kind, answers) if answers else {}


def redo_cli(project: Path, kind: str, ask: Ask) -> Path:
    """`tmv setup`: ask a kind's CLI questions again and save them as `[clis.KIND]` in ville.toml."""
    answers = cli_answers(ask, kind)
    data = read_toml(ville_path(project))
    table = data.setdefault('clis', {})
    if answers:
        table[kind] = answers
    else:
        table.pop(kind, None)
    if not table:
        data.pop('clis')
    return write_ville(project, data)


def asked_kinds(settings: OfficeSettings) -> list[str]:
    """The ville's agent kinds without a built-in CLI file: the ones the CLI questions are for."""
    known = clis.known_kinds()
    return sorted({spec.kind for spec in settings.agents.values()} - set(known))


def git_email(project: Path) -> str:
    try:
        return run_command(['git', 'config', 'user.email'], project).strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def calibrate(ask: Ask, show: Callable[[str], None] = print) -> str:
    """The emoji test row: 'emoji' if the bars line up, else 'ascii'."""
    show(RULER)
    answer = ask('Do the bars line up (top row against the emoji row)? yes/no', 'yes').strip().lower()
    return 'emoji' if answer.startswith('y') else 'ascii'


def _choice(ask: Ask, question: str, default: str, choices: tuple[str, ...]) -> str:
    while True:
        value = ask(question, default).strip().lower() or default
        if value in choices:
            return value
        print(f'  choose one of: {", ".join(choices)}')


def _number(ask: Ask, question: str, default: float) -> float:
    while True:
        try:
            value = float(ask(question, f'{default:g}') or default)
        except ValueError:
            value = 0
        if value >= MIN_CHECK_SECONDS:
            return value
        print(f'  a number, at least {MIN_CHECK_SECONDS:g}')


def write_ville(project: Path, data: dict) -> Path:
    settings_from_data(data)  # never write a file that would not load
    path = ville_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(tomli_w.dumps(data), encoding='utf-8')
    tmp.replace(path)
    return path


def update_ville(project: Path, updates: dict) -> Path:
    """Change top-level keys of an existing ville (e.g. `style`, `theme`)."""
    data = read_toml(ville_path(project))
    data.update(updates)
    return write_ville(project, data)


def expected_agents(settings) -> set[str]:
    agents = set(settings.pets) | set(settings.stages) | set(getattr(settings, 'agents', None) or {})
    if settings.lead:
        agents.add(settings.lead)
    return agents


def ensure_labels(project: Path, settings) -> list[str]:
    """Create the board labels that are missing; returns the ones it created."""
    if settings.source != 'github':
        return []
    base = ['--repo', settings.repo] if settings.repo else []
    listing = json.loads(run_command(['gh', 'label', 'list', '--limit', '1000', '--json', 'name', *base], project))
    have = {label['name'] for label in listing}
    wanted = [(f'status:{c}', 'c5def5', f'Board: {c}') for c in ('todo', 'doing', 'review')]
    wanted += [(f'agent:{n}', 'f5a97f', f'Work for {n}') for n in sorted(expected_agents(settings))]
    created = []
    for label, color, description in wanted:
        if label not in have:
            run_command(['gh', 'label', 'create', label, '--color', color, '--description', description, *base], project)
            created.append(label)
    return created


def rules_text(settings: OfficeSettings) -> str:
    lines = [
        '## Tomville',
        '',
        'This project runs as a Tomville team office. The rules for agents:',
        '',
        '- To prompt another agent, run `tmv send AGENT "text"`; direct `herdr agent prompt` is refused. `tmv send` logs the message once after delivery.',
    ]
    if settings.source == 'github' and settings.watch:
        lines += [
            '- Lead only: with `[board] watch = true`, keep `tmv watch` running in the background. It polls every `[board] check_seconds` and exits on changes; handle them and restart it.',
            '- Lead only: team PR → check conflicts, review/test and merge when ready; outside/fork/unverified PR → review and report to Tom via Telegram/email, never merge without Tom’s approval; new issue → label and assign, or ask Tom.',
        ]
    if settings.source == 'github':
        lines += [
            '- Work items are GitHub issues. Use `tmv task new "title"`, `tmv task take N`, `tmv task move N review` and `tmv task list` instead of long `gh` commands.',
            '- Lead only: after `gh pr merge`, run `tmv worktree prune --dry-run` and tell Tom about leftovers; never answer `tmv worktree prune` for Tom unless `[worktrees] prune = "auto"`.',
        ]
    else:
        lines += ['- Work items are rows in `TASKS.md`; keep each row\'s status column up to date.']
    lines += ['- Workers: one worktree each, at .tomville/worktrees/<name>. Make a branch per issue inside it; never create worktrees anywhere else.']
    lines += ["- Never commit Tomville's local files (.tomville/ state, notes/timeline/); they are git-ignored. If git status shows one as untracked, fix .gitignore with tmv setup instead of committing it."]
    if settings.telegram['enabled']:
        lines += [
            '- Messages starting with `📱 Tom (Telegram):` come from Tom\'s phone. The lead answers with `tmv reply "text"`; keep replies short.',
            '- Agents not in `[telegram] from` never use `tmv reply`.',
        ]
    if settings.agents:
        lines += ['', '### Team', '', '| Name | Kind | Model | Role | Where |', '| --- | --- | --- | --- | --- |']
        for name, spec in settings.agents.items():
            role = 'lead' if name == settings.lead else spec.role or 'worker'
            where = f'.tomville/worktrees/{name}' if role != 'lead' and spec.place in ('pane', 'worktree') else "lead's folder"
            cells = [name, spec.kind, spec.model or 'CLI default', role, where]
            cells = [cell.replace('\\', '\\\\').replace('|', '\\|').replace('\n', ' ') for cell in cells]
            lines.append('| ' + ' | '.join(cells) + ' |')
    for spec in (getattr(settings, 'agents', None) or {}).values():
        if spec.role == 'secretary':
            lines += secretary_rules(settings, spec)
    return '\n'.join([RULES_START, *lines, RULES_END, ''])


def secretary_rules(settings: OfficeSettings, spec: AgentSpec) -> list[str]:
    """The secretary's job, with its configured name and email (works for any team: Claude, Codex or mixed)."""
    name, lead, github = spec.name, settings.lead or 'the lead', settings.source == 'github'
    tag = f'[{settings.name or "Tomville"}]'
    lines = [
        '',
        '### Secretary',
        '',
        f'`{name}` is the secretary. Only the lead (`{lead}`) sends it work, with `tmv send {name} "…"`. '
        f'`{name}` writes no code, reviews or merges nothing, commits nothing and prompts no other agent. It does only this:',
        '',
    ]
    if github:
        lines.append(f'- **File issues** when the lead asks: `gh issue create --title "<title>" --body-file <file> --label status:todo --label agent:<who>`. '
                     'The body says what to do and lists what it waits on (`Waits on #N`). No `agent:` label when the lead did not say who.')
    else:
        lines.append('- **Add tasks** when the lead asks: a new row in `TASKS.md` with status `todo` and the agent the lead named.')
    if spec.email:
        facts = ('Get the facts from `gh pr view P --json title,body,files,url`, `gh pr diff P` and `gh issue view N --comments`; '
                 'every email about a PR says what changed and lists each file with what changed in it, and copies the worker\'s summary comment in full. '
                 if github else '')
        lines += [
            f'- **Email the user** at each step the lead reports, only to **{spec.email}**, never to any other address, with your own email tool (for example a Gmail connector). '
            f'Subjects: `{tag} Review #N: <title>` (PR opened), `{tag} Merged #N: <title>`, `{tag} Blocked #N: <title>`, `{tag} Milestone <name> done`, `{tag} Doc changes: <path>`. '
            + facts + 'Write plain text with bold and italic only, never raw Markdown (no `#`, `**`, backticks, `|` tables). '
            'Without an email tool, do not find another way: report `BLOCKED`' + (' (Telegram still works).' if settings.telegram['enabled'] and name in settings.telegram['from'] else '.'),
        ]
    else:
        lines.append(f'- **No email:** `[agents.{name}] email` is not set, so `{name}` sends no email; it reports `BLOCKED` when asked to.')
    telegram = settings.telegram['enabled'] and name in settings.telegram['from']
    if telegram:
        lines.append('- **Telegram:** send the same content with `tmv reply "<b>subject</b> …"` (only `<b>` and `<i>`)'
                     + (', then `tmv reply --diff P` for a PR.' if github else '.'))
    lines.append('- Finish every request with one line: `DONE: …` or `BLOCKED: <what is wrong and what you need>`.')
    if spec.email or telegram:
        tell = 'Email the user.' if spec.email else 'Tell the user on Telegram.'
        lines.append(f'- The lead tells `{name}` at each step, naming who did the work: `tmv send {name} "Review: #N, PR #P by <agent>. {tell}"`, '
                     f'and the same with `Merged:`, `Blocked: #N by <agent>: <its BLOCKED line>`, `Milestone <name> done: #A, #B` '
                     'and `Doc changes: <the Doc lines from tmv watch>`.')
    return lines


def imports_agents(text: str) -> bool:
    return any(line.strip() == '@AGENTS.md' for line in text.splitlines())


def install_rules(project: Path, settings: OfficeSettings) -> list[Path]:
    """Make AGENTS.md hold the Tomville rules (created when missing): every agent reads it.

    A CLAUDE.md, if there is one, is kept but imports `@AGENTS.md` (Claude Code reads the
    rules through it) and loses its own Tomville block, so the rules live in one place.
    No CLAUDE.md is created. Returns the files it changed.
    """
    claude, agents = project / 'CLAUDE.md', project / 'AGENTS.md'
    pattern = re.compile(re.escape(RULES_START) + r'.*?' + re.escape(RULES_END) + r'\n?', re.DOTALL)
    changed = []
    block = rules_text(settings)
    text = agents.read_text(encoding='utf-8') if agents.exists() else ''
    if pattern.search(text):
        new = pattern.sub(lambda _: block, text)
    else:
        new = text + ('' if not text or text.endswith('\n\n') else '\n' if text.endswith('\n') else '\n\n') + block
    if new != text or not agents.exists():
        agents.write_text(new, encoding='utf-8')
        changed.append(agents)
    if claude.exists():
        text = claude.read_text(encoding='utf-8')
        new = re.sub(r'\n*' + pattern.pattern, '\n', text, flags=re.DOTALL) if pattern.search(text) else text
        if not imports_agents(new):
            new = '@AGENTS.md\n' + ('\n' + new.lstrip('\n') if new.strip() else '')
        if new != text:
            claude.write_text(new, encoding='utf-8')
            changed.append(claude)
    return changed


def hooks_path(kind: str) -> Path | None:
    """The hooks file Tomville writes for this kind, or None when it writes none."""
    return clis.load(kind).hooks_path()


def claude_settings_path() -> Path:
    path = hooks_path('claude')
    assert path is not None  # clis/claude.toml ships with Tomville
    return path


def install_hook(path: Path, kind: str = 'claude') -> str:
    """Install one CLI's hooks; retained for callers selecting a single profile."""
    return install_hooks(path, (kind,))


def install_hooks(path: Path, kinds: Sequence[str]) -> str:
    """Write the union of profiles sharing a file once, preserving unrelated hooks and trust."""
    profiles = [clis.load(kind) for kind in dict.fromkeys(kinds)]
    for profile in profiles:
        if profile.hooks_path() is None:
            raise ValueError(f'no hook installer for kind {profile.kind}')
    data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError(f'{path} does not look like {", ".join(kinds)} hook settings')
    before = json.dumps(data, sort_keys=True)
    definitions = list(dict.fromkeys(
        (profile.events[hook].event, profile.events[hook].matcher, marker,
         command + (f' --kind {profile.kind}' if hook == 'prompt-log' and profile.kind != 'claude' else ''), timeout)
        for profile in profiles for hook, (marker, command, timeout) in TOMVILLE_HOOKS.items() if hook in profile.events
        and (profile.verified or hook not in clis.VERIFIED_HOOKS)))
    owned = any(marker in before for _, _, marker, _, _ in definitions)
    # Remove stale answer/guard handlers after a profile loses verification. A verified
    # profile sharing this file may still need the same event/command.
    disabled = {(profile.events[hook].event, TOMVILLE_HOOKS[hook][0])
                for profile in profiles if not profile.verified
                for hook in clis.VERIFIED_HOOKS if hook in profile.events}
    enabled = {(event, marker) for event, _, marker, _, _ in definitions}
    for event, marker in disabled - enabled:
        entries = data.get('hooks', {}).get(event, [])
        kept = []
        for entry in entries:
            hooks = entry.get('hooks', [])
            clean = [hook for hook in hooks if marker not in hook.get('command', '')]
            if clean:
                kept.append(dict(entry, hooks=clean))
        if entries:
            data['hooks'][event] = kept
    for event, matcher, marker, command, timeout in definitions:
        entries = data.setdefault('hooks', {}).setdefault(event, [])
        hook = {'type': 'command', 'command': command, 'timeout': timeout}
        for entry in entries:
            for existing in entry.get('hooks', []):
                if marker in existing.get('command', '') and (len(profiles) == 1 or entry.get('matcher') == matcher):
                    existing.clear()
                    existing.update(hook)
                    if matcher is None:
                        entry.pop('matcher', None)
                    else:
                        entry['matcher'] = matcher
                    break
            else:
                continue
            break
        else:
            entries.append(dict(hooks=[hook], **({'matcher': matcher} if matcher is not None else {})))
    if json.dumps(data, sort_keys=True) == before:
        return 'unchanged'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(path)
    return 'updated' if owned else 'added'


def lead_kind(settings: OfficeSettings) -> str:
    spec = settings.agents.get(settings.lead)
    return spec.kind if spec else 'claude'  # legacy villes without agent specs used Claude hooks


def codex_hooks_path() -> Path:
    path = hooks_path('codex')
    assert path is not None  # clis/codex.toml ships with Tomville
    return path


def hook_agents(settings: OfficeSettings) -> list[tuple[str, str, bool]]:
    """(notice prefix, kind, is lead) for configured agents; keep the legacy lead-only fallback."""
    if not settings.agents:
        kind = lead_kind(settings)
        return [(f'lead {kind}', kind, True)]
    return [(f'lead {spec.kind}' if name == settings.lead else f'{spec.role or "worker"} {name} ({spec.kind})',
             spec.kind, name == settings.lead) for name, spec in settings.agents.items()]


def hook_notices(settings: OfficeSettings) -> list[str]:
    """Only report the hook features each agent uses; Telegram handling remains lead-only."""
    lines = []
    for label, kind, is_lead in hook_agents(settings):
        profile = clis.load(kind)
        used = {'prompt-log'}
        if is_lead and settings.telegram['enabled']:
            used.update(('permission-denied', 'stop'))
            if settings.telegram['approvals']:
                used.update(('permission-request', 'ask-user-question'))
        prefix = label + ': ' + ('' if profile.hooks_path() else 'no hooks; ')
        lines.extend(prefix + profile.missing.get(hook, f'{feature} unavailable')
                     for hook, feature in clis.FEATURES.items() if hook in used and hook not in profile.events)
        if not profile.verified:
            lines.extend(f'{label}: {clis.FEATURES[hook]} unavailable (hooks not verified; run tmv setup probe {kind})'
                         for hook in clis.VERIFIED_HOOKS if hook in used and hook in profile.events)
    agents_by_kind: dict[str, list[str]] = {}
    for name, spec in settings.agents.items():
        agents_by_kind.setdefault(spec.kind, []).append(name)
    if not agents_by_kind:
        kind = lead_kind(settings)
        agents_by_kind[kind] = [settings.lead or kind]
    for kind, names in agents_by_kind.items():
        lines.extend(f'{kind} ({", ".join(names)}): {note}' for note in clis.load(kind).notes.values())
    return lines


def install_team_hooks(settings: OfficeSettings, claude_settings: Path,
                       say: Callable[[str], None], project: Path | None = None) -> int:
    """Install every configured kind with a hooks file; a failed file does not skip the rest."""
    targets: dict[Path, tuple[Path, list[str]]] = {}
    for kind in dict.fromkeys(kind for _, kind, _ in hook_agents(settings)):
        target = hooks_path(kind)
        if target is None:
            continue
        if kind == 'claude':
            target = claude_settings  # --claude-settings overrides Claude's path even for workers.
        _, kinds = targets.setdefault(target.resolve(), (target, []))
        kinds.append(kind)
    failed = 0
    for target, kinds in targets.values():
        try:
            from tomville.core import probe
            if probe.cleanup(target, project):
                say(f'hook: removed leftover record-only probe hooks in {target}')
            say(f'hook: {install_hooks(target, kinds)} in {target}')
            if project is not None:
                from tomville.core.team_delete import register_hooks
                register_hooks(project, target)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failed += 1
            say(f'hook: FAILED: {exc}')
    return failed


STEPS = ('labels', 'rules', 'hook')


def run_steps(project: Path, settings: OfficeSettings, steps: Sequence[str], claude_settings: Path,
              say: Callable[[str], None] = print) -> int:
    """Run setup steps, one line each; returns how many failed. A failure doesn't stop the rest."""
    failed = 0
    for notice in hook_notices(settings):
        say(notice)
    for step in steps:
        try:
            if step == 'labels':
                created = ensure_labels(project, settings)
                say('labels: ' + (f'created {", ".join(created)}' if created else 'ready' if settings.source == 'github' else 'not needed (TASKS.md board)'))
            elif step == 'gitignore':
                from tomville.core import ignore
                say('gitignore: ' + ('added the Tomville block to .gitignore (local files: .tomville/ state, notes/timeline/)'
                                     if ignore.install(project) else 'already there'))
            elif step == 'rules':
                changed = install_rules(project, settings)
                say('rules: ' + (f'written to {", ".join(p.name for p in changed)}' if changed else 'already there'))
            elif step == 'hook':
                from tomville.core import probe
                probe.cleanup_pending(project, say)
                failed += install_team_hooks(settings, claude_settings, say, project)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failed += 1
            say(f'{step}: FAILED: {exc}')
    return failed
