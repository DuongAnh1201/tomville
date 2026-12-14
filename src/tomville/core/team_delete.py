"""Remove one project's ville, after human confirmation and a private backup."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import tarfile
import tempfile

from tomville.core import agent_removal, clis, ignore, leads, team, ville
from tomville.core.commands import run_command
from tomville.core.locks import file_lock
from tomville.core.settings import OfficeSettings


@dataclass
class Plan:
    settings: OfficeSettings
    agents: list[agent_removal.Plan]
    edits: dict[Path, str | None]
    token: Path | None
    hooks: list[Path]
    state: dict[str, object]


def safety_key(plan: Plan) -> tuple[object, ...]:
    """Compare deletion inputs, excluding herdr's changing display/event metadata."""
    agents: list[tuple[object, ...]] = []
    for agent in plan.agents:
        record = (agent.state['agents'].get(agent.name)
                  or agent_removal.record_for(agent.state, agent.name, plan.settings.lead))
        live = agent.live or {}
        session = live.get('agent_session')
        kind = live.get('agent') or (session.get('agent') if isinstance(session, dict) else None)
        agents.append((agent.name, agent.jobs,
                       (record.get('pane'), record.get('terminal'), record.get('kind')),
                       (live.get('pane_id'), live.get('terminal_id'), kind, live.get('agent_status')),
                       agent.worktree, agent.tip))
    return plan.settings, agents, plan.edits, plan.token, plan.hooks


def users_path() -> Path:
    return Path.home() / '.config/tomville/hook-users.json'


def hook_users() -> dict[str, list[str]]:
    path = users_path()
    data = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(data, dict) or any(not isinstance(k, str) or not isinstance(v, list)
                                         or any(not isinstance(p, str) for p in v) for k, v in data.items()):
        raise ValueError('invalid hook user registry; shared hooks kept')
    return data


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.tomville-delete-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
            stream.write(text)
        if path.exists():
            os.chmod(name, path.stat().st_mode & 0o777)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def register_hooks(project: Path, path: Path) -> None:
    """Remember dormant villes too: the lead-pane registry alone cannot do that."""
    with file_lock(users_path().with_suffix('.lock')):
        data = hook_users()
        owners = data.setdefault(str(path.resolve()), [])
        folder = str(project.resolve())
        if folder not in owners:
            owners.append(folder)
            atomic_text(users_path(), json.dumps(data, indent=2) + '\n')


def rule_edit(path: Path) -> str | None:
    text = path.read_bytes().decode('utf-8')
    if text.count(ville.RULES_START) != text.count(ville.RULES_END):
        raise ValueError(f'{path}: incomplete Tomville block; fix it before deletion')
    pattern = re.compile(re.escape(ville.RULES_START) + r'.*?' + re.escape(ville.RULES_END) + r'\r?\n?', re.S)
    text = pattern.sub('', text)
    return None if text.strip() in ('', '@AGENTS.md') else text


def ignore_edit(path: Path) -> str:
    text = path.read_bytes().decode('utf-8') if path.exists() else ''
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    found = ignore._find(lines)
    if found:
        start, end = found
        # Keep unrelated lines someone put in this block, and always keep the timeline ignored.
        kept = [line for line in lines[start + 1:end] if '.tomville/' not in line]
        if not any(line.strip() == '/notes/timeline/' for line in kept):
            kept.append('/notes/timeline/' + newline)
        lines[start:end + 1] = [ignore.START + newline, *kept, ignore.END + newline]
    else:
        if text and not text.endswith('\n'):
            lines.append(newline)
        lines.append('/notes/timeline/' + newline)
    return ''.join(lines)


def protect_notes(project: Path, paths: list[Path]) -> None:
    """Refuse aliases: neither cleanup nor a backup may modify or consume the notes tree."""
    notes = project / 'notes'
    if notes.is_symlink():
        raise ValueError('notes/ is a symlink; move it outside the deletion targets before deleting the ville')
    resolved = [p.resolve() for p in paths]
    for path in paths:
        if path.is_symlink() or path.resolve().is_relative_to(notes.resolve()):
            raise ValueError(f'unsafe deletion target {path}: symlink or notes path')
    if notes.exists():
        for path in notes.rglob('*'):
            if path.is_symlink() and any(path.resolve().is_relative_to(target) or target.is_relative_to(path.resolve()) for target in resolved):
                raise ValueError(f'{path} links to a deletion target; notes must remain unchanged')


def inspect(project: Path, config: Path | None = None) -> Plan:
    settings = agent_removal.configuration(project, config)
    if not ville.has_ville(project):
        raise ValueError('no ville in this project')
    if settings.demo:
        raise ValueError('team delete cannot change a demo ville')
    state = team.load_state(project)
    if (not isinstance(state, dict) or not isinstance(state.get('agents'), dict)
            or any(not isinstance(record, dict) for record in state['agents'].values())):
        raise ValueError('invalid team record')
    if set(state['agents']) - set(settings.agents):
        raise ValueError('team record contains unconfigured agents; inspect their panes before deleting the ville')
    live, panes, stopped = agent_removal.herdr_snapshot(project)
    caller = os.environ.get('HERDR_PANE_ID')
    records = [*state.get('agents', {}).values(), {'pane': state.get('lead_pane')}]
    if caller and (any(r.get('pane') == caller for r in records)
                   or any(a.get('pane_id') == caller for a in live)
                   or any(p.get('pane_id') == caller and (p.get('agent') or p.get('agent_session')) for p in panes)):
        raise ValueError('team delete is human only; run it outside every agent pane, including the lead')
    if stopped and os.environ.get('HERDR_ENV') == '1':
        raise ValueError('cannot verify the caller inside herdr; use a normal terminal')
    agents = [agent_removal.inspect(project, settings, name, deleting_team=True) for name in settings.agents]
    jobs = [f'{plan.name}: {job}' for plan in agents for job in plan.jobs]
    if jobs:
        raise ValueError('team delete refused; jobs or incomplete checks:\n' + '\n'.join('- ' + job for job in jobs))
    for plan in agents:
        if plan.live and not (plan.state['agents'].get(plan.name) or agent_removal.record_for(state, plan.name, settings.lead)).get('pane'):
            raise ValueError(f'{plan.name}: running without a recorded pane; stop it yourself before team delete')
    worktrees = project / '.tomville/worktrees'
    known = {p.worktree.resolve() for p in agents if p.worktree}
    if worktrees.exists():
        if worktrees.is_symlink() or any(p.resolve() not in known for p in worktrees.iterdir()):
            raise ValueError('unrecorded paths in .tomville/worktrees/; inspect and remove them yourself first')
    edits = {project / name: rule_edit(project / name) for name in ('AGENTS.md', 'CLAUDE.md') if (project / name).exists()}
    edits[project / '.gitignore'] = ignore_edit(project / '.gitignore')
    token = None
    if settings.telegram.get('id'):
        from tomville.core.telegram import config_path
        token = config_path(settings.telegram['id'])
    hooks = list(dict.fromkeys(path for kind in ('claude', 'codex', *(spec.kind for spec in settings.agents.values()))
                               if (path := clis.load(kind).hooks_path()) is not None))
    hooks = list(dict.fromkeys([*hooks, *(Path(path) for path, owners in hook_users().items()
                                          if str(project.resolve()) in owners)]))
    targets = [project / '.tomville', *edits, leads.registry_path(), users_path(), *hooks,
               *(p.worktree for p in agents if p.worktree)]
    if token:
        targets.append(token)
    protect_notes(project, targets)
    # Parse shared records before the first mutation, rather than discovering malformed state after deletion.
    leads.read()
    hook_users()
    return Plan(settings, agents, edits, token, hooks, state)


def backup(project: Path, name: str) -> Path:
    folder = Path.home() / '.config/tomville/backups'
    if folder.is_symlink() or folder.resolve().is_relative_to(project.resolve()):
        raise ValueError('backup folder must be outside the project and not a symlink')
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    safe = re.sub(r'[^A-Za-z0-9_.-]', '_', name) or 'ville'
    path = folder / f'{safe}-{datetime.now():%Y%m%d-%H%M}.tar.gz'
    # Exclusive creation: an existing backup is never overwritten.
    suffix = 0
    while path.exists():
        suffix += 1
        path = folder / f'{safe}-{datetime.now():%Y%m%d-%H%M}-{suffix}.tar.gz'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream, tarfile.open(fileobj=stream, mode='w:gz', dereference=False) as archive:
            archive.add(project / '.tomville', arcname='.tomville')
        with path.open('rb') as stream:
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def stop(project: Path, plan: Plan, say: Callable[[str], None]) -> None:
    live, panes, stopped = agent_removal.herdr_snapshot(project)
    if stopped:
        say('stop: herdr server is already stopped')
        return
    targets, _ = team.full_targets(plan.settings, plan.state, live, None)
    for name, key, record, owned in targets:
        # Re-read before each action; never route by a global agent name.
        live, panes, _ = agent_removal.herdr_snapshot(project)
        pane = record.get('pane')
        current = next((p for p in panes if p.get('pane_id') == pane), None)
        if not current:
            say(f'stop {name}: not running')
            continue
        if not record.get('terminal') or current.get('terminal_id') != record['terminal']:
            raise ValueError(f'{name}: pane terminal changed; kept')
        agent = next((a for a in live if a.get('pane_id') == pane), None)
        if key is None:
            if agent or current.get('agent') or current.get('agent_session'):
                raise ValueError(f'{name}: app pane now contains an agent; kept')
            team.herdr(project, 'tab', 'close', record['tab'])
        else:
            if agent:
                if not agent_removal.matches(agent, record, name) or agent.get('agent_status') not in ('idle', 'done'):
                    raise ValueError(f'{name}: agent identity or status changed; kept')
                profile = clis.load(agent.get('agent') or record.get('kind'))
                if profile.quit_command:
                    team.herdr(project, 'agent', 'prompt', pane, profile.quit_command)
                else:
                    team.herdr(project, 'agent', 'send-keys', pane, 'ctrl+c')
                team.wait_shell(project, pane, plan.settings.start_timeout)
            elif current.get('agent') or current.get('agent_session'):
                raise ValueError(f'{name}: unidentified agent; kept')
            if owned:
                team.herdr(project, 'pane', 'close', pane)
        say(f'stop {name}: stopped' + (' (pre-existing pane kept)' if not owned else ''))
    say('stop: team and app tabs stopped; herdr kept so this terminal can finish deletion')


def clean_hooks(project: Path, paths: list[Path], confirm: Callable[[str], bool], say: Callable[[str], None]) -> None:
    # Read the pane registry before unregistering this project. Dormant setup users are recorded separately.
    registered = {str(Path(root).resolve()) for root in leads.read().values() if ville.has_ville(Path(root))}
    with file_lock(users_path().with_suffix('.lock')):
        data = hook_users()
        for path in paths:
            owners = set(data.get(str(path.resolve()), [])) | registered
            others = {root for root in owners if Path(root).resolve() != project.resolve() and ville.has_ville(Path(root))}
            if others:
                say(f'hooks: kept {path}; used by ' + ', '.join(sorted(others)))
            elif path.exists() and confirm(f'If this was the last ville (including older unregistered villes), remove only Tomville hooks from {path}?'):
                remove_hooks(path)
                say(f'hooks: removed Tomville entries from {path}; other hooks and trust kept')
            else:
                say(f'hooks: kept {path}')
            key = str(path.resolve())
            if key in data:
                data[key] = [root for root in data[key] if Path(root).resolve() != project.resolve()]
        if users_path().exists():
            atomic_text(users_path(), json.dumps(data, indent=2) + '\n')


def tomville_command(command: object) -> bool:
    if not isinstance(command, str):
        return False
    if command in {definition[1] for definition in ville.TOMVILLE_HOOKS.values()}:
        return True
    if re.fullmatch(r'tmv hook claude-pre-tool-use --kind [a-z][a-z0-9-]*', command):
        return True
    from tomville.core import probe
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    return (tokens[:3] == ['tmv', 'hook', 'probe-record']
            and any(tokens[i:i + 2] == ['--probe-marker', probe.MARKER] for i in range(3, len(tokens))))


def remove_hooks(path: Path) -> None:
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError(f'{path}: invalid hooks file')
    for event, entries in data.get('hooks', {}).items():
        kept = []
        for entry in entries:
            hooks = [hook for hook in entry.get('hooks', []) if not (
                hook.get('type') == 'command' and tomville_command(hook.get('command')))]
            if hooks or not entry.get('hooks'):
                kept.append(dict(entry, hooks=hooks) if 'hooks' in entry else entry)
        data['hooks'][event] = kept
    atomic_text(path, json.dumps(data, indent=2) + '\n')


def delete(project: Path, *, terminal: bool, ask_name: Callable[[str], str],
           confirm_hooks: Callable[[str], bool], config: Path | None = None,
           delete_labels: bool = False, say: Callable[[str], None] = print) -> int:
    if not terminal:
        raise ValueError('team delete is human only: stdin and stdout must both be terminals; --yes cannot skip this')
    plan = inspect(project, config)
    name = plan.settings.name or project.name
    say(f'Delete ville {name}:')
    targets, _ = team.full_targets(plan.settings, plan.state, [p.live for p in plan.agents if p.live], None)
    for label, _, record, owned in targets:
        say(f'  stop {label}: recorded pane {record.get("pane") or "none"}; ' + ('close owned pane/tab' if owned else 'keep pre-existing pane'))
    for agent in plan.agents:
        if agent.worktree:
            say(f'  delete worktree {agent.worktree}; branch kept')
            for root, dirs, files in os.walk(agent.worktree, followlinks=False):
                for leaf in sorted(files + [d for d in dirs if (Path(root) / d).is_symlink()]):
                    say(f'    delete {Path(root) / leaf}')
    say(f'  delete {project / ".tomville"} (state, note edit history, drafts, probe recordings) after backup')
    for path in plan.edits:
        say(f'  edit {path}: remove generated Tomville rules/state ignores; keep manual text and timeline ignore')
    say(f'  delete token {plan.token}' if plan.token else '  token: none')
    say(f'  unregister this ville in {leads.registry_path()}')
    for path in plan.hooks:
        say(f'  hooks {path}: keep if shared; ask separately before removing Tomville entries if last ville')
    say(f'  backup first: {Path.home() / ".config/tomville/backups"} (private .tar.gz)')
    say('  keep notes/ (including timeline), project code, git history, all branches, user settings and GitHub issues')
    say('  labels: delete agent:* only' if delete_labels else '  labels: keep all')
    if ask_name(f'Type the ville name ({name}) to delete it: ') != name:
        say('team delete: cancelled; nothing changed')
        return 0
    # Repeat every check after human input; no --yes or force path exists.
    fresh = inspect(project, config)
    if safety_key(fresh) != safety_key(plan):
        raise ValueError('ville/team changed during confirmation; nothing changed, run team delete again')
    try:
        archive = backup(project, name)
    except (*team.ERRORS, KeyboardInterrupt) as exc:
        say(f'backup FAILED: {exc}; nothing stopped or deleted')
        raise
    say(f'backup: {archive}')
    steps = ['stop team and apps', 'remove worktrees', 'delete .tomville', 'remove rules blocks',
             'update gitignore', 'delete token and lead registry entry', 'shared hooks', 'agent labels']
    step = 0
    try:
        stop(project, plan, say)
        step = 1
        for agent in plan.agents:
            if agent.worktree:
                tip = run_command(['git', '-C', str(agent.worktree), 'rev-parse', 'HEAD'], project, timeout=5)
                if tip != agent.tip:
                    raise ValueError(f'{agent.name}: worktree changed; kept')
                run_command(['git', 'worktree', 'remove', str(agent.worktree)], project, timeout=10)
                say(f'worktree: removed {agent.worktree}; branch kept')
        step = 2
        shutil.rmtree(project / '.tomville')
        say('.tomville: deleted (notes/ kept)')
        step = 3
        for path, text in plan.edits.items():
            if path.name == '.gitignore':
                continue
            if text is None:
                path.unlink()
            else:
                atomic_text(path, text)
            say(f'rules: removed Tomville block from {path.name}; manual text kept')
        step = 4
        atomic_text(project / '.gitignore', plan.edits[project / '.gitignore'] or '')
        say('gitignore: state entries removed; /notes/timeline/ still ignored')
        step = 5
        if plan.token:
            plan.token.unlink(missing_ok=True)
        leads.unregister(project)
        say('local config: this ville token and lead registry entry removed; user settings kept')
        step = 6
        clean_hooks(project, plan.hooks, confirm_hooks, say)
        step = 7
        if delete_labels:
            repo = plan.agents[0].repo if plan.agents else plan.settings.repo
            labels = json.loads(run_command(['gh', 'label', 'list', '--repo', repo, '--limit', '1000', '--json', 'name'], project, timeout=10))
            if len(labels) >= 1000:
                raise ValueError('label list limit reached; cannot prove completeness')
            for label in labels:
                if label['name'].startswith('agent:'):
                    run_command(['gh', 'label', 'delete', label['name'], '--repo', repo, '--yes'], project, timeout=10)
                    say(f'label: deleted {label["name"]}')
    except (*team.ERRORS, EOFError, KeyboardInterrupt) as exc:
        say(f'team delete FAILED at {steps[step]}: {exc}')
        say('remaining: ' + ', '.join(steps[step:]) + f'; backup: {archive}; notes/ kept')
        return 1
    say(f'Kept: notes/ and timeline, project code, git history, branches, user settings, issues, '
        f'{"status labels" if delete_labels else "all labels"}; backup: {archive}. Run tmv new for a fresh ville.')
    return 0
