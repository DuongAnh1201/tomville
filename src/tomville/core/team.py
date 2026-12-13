"""Sequential, restartable team startup and diagnostics. No UI dependencies."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import json
import os
import platform
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

from tomville.core.commands import run_command
from tomville.core import clis, leads
from tomville.core.herdr_cli import argv, usage_hint
from tomville.core.settings import DEFAULT_START_TIMEOUT, AgentSpec, OfficeSettings

STATE = Path('.tomville/team.json')
LAST_DOWN = Path('.tomville/last-down.json')  # read by plain `tmv` outside herdr (#243)
BUSY = ('working', 'blocked')
ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def herdr(project, *args, timeout=30):
    raw = run_command(argv(*args), project, timeout=timeout)
    if not raw:
        return {}
    data = json.loads(raw)
    if data.get('error'):
        raise OSError('herdr ' + ' '.join(args[:2]) + ': ' + json.dumps(data['error']))
    return data['result']


# What herdr itself says when no server runs (its error code and messages). "not running or
# cannot be reached" is deliberately absent: that could be a broken socket with agents still alive.
NOT_RUNNING = re.compile(r'server_not_running|no herdr server is running|status:\s*not running', re.I)


def server_stopped(project: Path) -> bool:
    """`herdr status server` clearly says no server is running, so no agent can run or be busy.

    False for every other answer or error (herdr missing, a timeout, a broken socket): callers
    keep refusing then, as they never guess that nobody is busy (#242).
    """
    try:
        raw = run_command(argv('status', 'server', '--json'), project, timeout=5)
    except FileNotFoundError:
        return False
    except OSError as exc:
        return bool(NOT_RUNNING.search(str(exc)))
    except subprocess.SubprocessError:
        return False
    try:
        data = json.loads(raw)
    except ValueError:
        return bool(NOT_RUNNING.search(raw))
    if not isinstance(data, dict):
        return False
    error = data.get('error')
    if isinstance(error, dict):
        return error.get('code') == 'server_not_running'
    result = data.get('result', data)
    if not isinstance(result, dict):
        return False
    status = result.get('status')
    return result.get('running') is False or (isinstance(status, str) and status.replace('_', ' ').lower() == 'not running')


def load_state(project):
    path = project / STATE
    return json.loads(path.read_text()) if path.exists() else {'agents': {}, 'office': None}


def save_state(project, state):
    path = project / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=2) + '\n')
    temp.replace(path)


def agent_name(agent):
    return agent.get('name') or agent.get('agent') or agent.get('agent_session', {}).get('agent')


def wait_shell(project, pane, timeout):
    deadline = time.monotonic() + timeout
    while True:
        info = herdr(project, 'pane', 'process-info', '--pane', pane)['process_info']
        foreground = info.get('foreground_processes', [])
        if foreground and all(p['pid'] == info.get('shell_pid') for p in foreground):
            return
        if time.monotonic() >= deadline:
            raise OSError(f'shell not ready in {pane}')
        time.sleep(.2)


def launcher_plan(kind):
    """Resolve an npm Codex native binary, never guess another CLI's env."""
    if not re.fullmatch(r'[a-z][a-z0-9-]*', kind):
        raise ValueError('invalid agent kind')
    launcher = shutil.which(kind)
    if not launcher:
        raise OSError(f'{kind} is not on PATH; install its CLI first')
    source = Path(launcher).resolve()
    with source.open('rb') as stream:
        text = stream.read(16384).decode('utf-8', 'replace')
    if kind != 'codex' or 'node' not in text.split('\n', 1)[0]:
        raise ValueError(f'{kind}: no supported script launcher found; run herdr agent explain')
    package = source.parent.parent
    machine = platform.machine()
    arch = {'aarch64': 'aarch64', 'arm64': 'aarch64', 'x86_64': 'x86_64', 'amd64': 'x86_64'}.get(machine)
    candidates = list(package.glob(f'node_modules/@openai/codex-*/vendor/{arch}-*/bin/codex')) if arch else []
    candidates += list(package.glob(f'vendor/{arch}-*/bin/codex')) if arch else []
    candidates = [p for p in candidates if os.access(p, os.X_OK)]
    if len(candidates) != 1:
        raise ValueError(f'{kind}: cannot resolve one native binary; run herdr agent explain')
    binary = candidates[0]
    bindir = binary.parent.parent / 'path'
    script = '#!/bin/sh\n# Tomville native Codex launcher (bypasses the npm node process).\n'
    script += f'export CODEX_MANAGED_PACKAGE_ROOT={shlex.quote(str(package))}\nexport CODEX_MANAGED_BY_NPM=1\n'
    if bindir.is_dir():
        script += f'export PATH={shlex.quote(str(bindir))}:"$PATH"\n'
    script += f'exec {shlex.quote(str(binary))} "$@"\n'
    return Path.home() / '.local/bin' / kind, script


def install_launcher(kind, confirm):
    if not re.fullmatch(r'[a-z][a-z0-9-]*', kind):
        raise ValueError('invalid agent kind')
    existing = Path.home() / '.local/bin' / kind
    if existing.is_file() and not existing.is_symlink():
        with existing.open('rb') as stream:
            if b'# Tomville native Codex launcher' in stream.read(256):
                return f'Already installed: {existing}'
    path, script = launcher_plan(kind)
    if not confirm(f'Write {path} (outside this project)?'):
        return f'Cancelled: {path}'
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        backup = path.with_name(path.name + '.bak')
        if backup.exists():
            raise ValueError(f'backup already exists: {backup}; keep or move it first')
        path.rename(backup)
    path.write_text(script)
    path.chmod(0o755)
    return f'Wrote {path}; put ~/.local/bin first on PATH and run tmv up in a fresh pane'


def detection(project: Path, spec: AgentSpec, pane: str | None = None, error: str = '') -> dict[str, str]:
    """Facts plus actionable advice; also used by doctor, without mutations."""
    facts = [str(error)] if error else []
    if pane:
        facts.append(f'pane {pane}')
        for args in [('pane', 'process-info', '--pane', pane),
                     ('pane', 'read', pane, '--source', 'recent-unwrapped', '--lines', '12')]:
            try:
                output = run_command(['herdr', *args], project)
                if args[:2] == ('pane', 'read') and not output.strip():
                    output = run_command(['herdr', 'pane', 'read', pane, '--source', 'visible', '--lines', '20'], project)
                facts.append(output)
            except ERRORS as exc:
                facts.append(str(exc))
    executable = shutil.which(spec.kind)
    text = '\n'.join(facts)
    mismatch = usage_hint(error)
    if mismatch:
        fix = mismatch
    elif not executable or 'command not found' in text or 'not found in PATH' in text:
        fix = (f'Install {spec.kind} and add it to PATH, or set `[agents.{spec.name}] kind` to a CLI you have; '
               'retry tmv up in a fresh pane')
    elif any(word in text.lower() for word in ('trust', 'login', 'sign in', 'agent_not_ready', 'blocked')):
        fix = 'Answer the startup question in that pane, then retry tmv up; Tomville will not answer it'
    else:
        try:
            with Path(executable).resolve().open('rb') as stream:
                first = stream.read(256).decode('utf-8', 'replace').split('\n')[0]
        except OSError:
            first = ''
        if 'node' in first or 'MainThread' in text or '"name":"node"' in text.replace(' ', ''):
            fix = f'tmv setup launcher {spec.kind} (script launcher hides the native process)'
        elif any(word in text.lower() for word in ('hash:', 'hashed', 'no such file')):
            fix = 'Shell remembers an old path; retry tmv up in a fresh pane'
        else:
            fix = f'herdr agent explain {pane or spec.name}'
    return {'detail': '\n'.join(facts) or f'{spec.name}: not running', 'fix': fix}


def first_prompt(spec: AgentSpec, lead: str, specs: dict[str, AgentSpec], project: Path) -> str:
    rules = 'AGENTS.md'  # every agent's rules file; a CLAUDE.md imports it (ville.install_rules)
    if spec.role == 'secretary':
        email = f'email only {spec.email}' if spec.email else 'send no email (none is configured)'
        return (f'Read the Secretary part of the Tomville rules in {rules} in {project}. Only {lead} sends you work. '
                f'File issues when asked; {email}. Wait for the lead’s nudge.')
    if spec.name == lead:
        roster = ', '.join(f'{a.name} ({a.role or "worker"})' for a in specs.values() if a.name != lead)
        return f'Read {rules} in {project}. You lead this team: {roster}. Use tmv task for issues and tmv send for handoffs. Wait for the user’s goal.'
    if spec.place in ('worktree', 'pane'):  # these workers start in their own checkout (#196)
        where = (f'Your worktree is {worktree_path(Path("."), spec.name).as_posix()}, yours for good. '
                 'For each issue, make a branch inside it (git switch -c <branch> origin/main); never run git worktree add.')
    else:  # here or tab: the project folder itself
        where = ('You work in the project folder. For each issue, make a branch there (git switch -c <branch> origin/main); '
                 'never run git worktree add.')
    return f'Read {rules}. Your lead is {lead}. {where} Use tmv task and tmv send. Wait for the lead’s nudge.'


def worktree_path(project: Path, name: str) -> Path:
    """The project-local checkout shared by worker placement and diagnostics."""
    return project / '.tomville' / 'worktrees' / name


def branch_worktree(project: Path, branch: str) -> Path | None:
    """Find an already checked-out branch without moving its checkout."""
    listing = run_command(['git', 'worktree', 'list', '--porcelain'], project)
    for block in listing.split('\n\n'):
        if f'branch refs/heads/{branch}' in block.splitlines():
            return next(Path(line[9:]) for line in block.splitlines() if line.startswith('worktree '))
    return None


def make_place(project: Path, spec: AgentSpec, lead_pane: str | None,
               previous_pane: str | None = None) -> dict[str, str | None]:
    if spec.place == 'worktree':
        existing = branch_worktree(project, spec.worktree_branch)
        path = worktree_path(project, spec.name)
        if not existing:
            path.parent.mkdir(parents=True, exist_ok=True)
        args = (['worktree', 'open', '--path', str(existing)] if existing else
                ['worktree', 'create', '--branch', spec.worktree_branch, '--path', str(path)])
        result = herdr(project, *args, '--cwd', str(project), '--label', spec.name, '--no-focus')
    elif spec.place == 'pane':
        if not lead_pane:
            raise ValueError('cannot split a pane before the lead is available')
        path = branch_worktree(project, spec.worktree_branch) or worktree_path(project, spec.name)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            branch = spec.worktree_branch
            exists = run_command(['git', 'branch', '--list', branch], project)
            checkout = [branch] if exists else ['-b', branch]
            run_command(['git', 'worktree', 'add', str(path), *checkout], project)
        result = herdr(project, 'pane', 'split', previous_pane or lead_pane, '--direction', 'down' if previous_pane else 'right', '--cwd', str(path), '--no-focus')
    else:  # a lead configured `here` starts in a tab when invoked in a shell
        result = herdr(project, 'tab', 'create', '--cwd', str(project), '--label', spec.name, '--no-focus')
    pane = result.get('root_pane') or result.get('pane')
    if not pane:
        # worktree create/open returns workspace_created nested under open_result
        opened = result.get('open_result', {})
        pane = opened.get('root_pane') or opened.get('pane')
    if not pane:
        raise ValueError(f'herdr did not return a pane: {result}')
    return {'pane': pane['pane_id'], 'terminal': pane.get('terminal_id'), 'place': spec.place, 'kind': spec.kind}


def pin_lead_session(project: Path, state: dict[str, object], agent: dict[str, object], *, fresh: bool = False) -> None:
    """Keep the lead's first session ID for this pane/terminal, not later SessionStart reports.

    A shared Codex daemon can overwrite herdr's session metadata. Reusing the same
    pane must not repin that poisoned value; a fresh launch or replacement pane can.
    """
    same_pane = state.get('lead_pane') == agent.get('pane_id')
    terminal = agent.get('terminal_id')
    same_terminal = not terminal or state.get('lead_terminal') == terminal
    pinned = state.get('lead_session_id')
    if not fresh and same_pane and same_terminal and isinstance(pinned, str) and pinned:
        return
    session = agent.get('agent_session')
    value = session.get('value') if isinstance(session, dict) and session.get('kind') == 'id' else None
    state.pop('lead_session_id', None)
    if not isinstance(value, str) or not value:
        return
    kind = agent.get('agent') or (session.get('agent') if isinstance(session, dict) else None)
    profile = clis.load(kind if isinstance(kind, str) else None)
    if profile.isolation_flag and not fresh:
        # Never establish the first pin from a legacy shared-daemon session. A
        # manually started lead must also demonstrate the isolated CLI flag.
        try:
            info = herdr(project, 'pane', 'process-info', '--pane', agent['pane_id'], timeout=5)
            process_info = info.get('process_info')
            foreground = process_info.get('foreground_processes', []) if isinstance(process_info, dict) else []
            isolated = any(isinstance(process, dict) and process.get('name') == profile.process_name
                           and isinstance(process.get('argv'), list)
                           and profile.isolation_flag in process['argv'] for process in foreground)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            isolated = False
        if not isolated:
            return
    state['lead_session_id'] = value


def agent_cli_args(spec: AgentSpec, user: Mapping[str, Mapping[str, object]] | None = None) -> list[str]:
    """What `herdr agent start` passes to the CLI after `--`: its profile, with the ville's
    `[clis.KIND]` answers over it. A kind that takes no model flag gets no model."""
    profile = clis.profile_for(spec.kind, user)
    args = list(profile.start_args)
    if spec.model and profile.model_flag:
        args += [profile.model_flag, spec.model]
    return args


def up(project: Path, settings: OfficeSettings, *, open_office: bool = True, only: str | None = None) -> list[dict[str, object]]:
    if os.environ.get('HERDR_ENV') != '1':
        raise ValueError('run tmv up inside herdr')
    if settings.team != 'lead' or not settings.agents:
        raise ValueError('tmv up needs a lead ville with [agents.*]; run tmv new')
    if only is not None and only not in settings.agents:
        raise ValueError(f'unknown configured agent: {only}')
    state = load_state(project)
    agents = herdr(project, 'agent', 'list')['agents']
    caller = next((a for a in agents if a['pane_id'] == os.environ.get('HERDR_PANE_ID')), None)
    if only is not None:
        caller = None  # Adding one agent must not adopt its caller as a new lead.
    if caller and caller.get('name') in settings.agents and caller['name'] != settings.lead:
        caller = None  # Another configured agent never takes the lead role this way; Tom uses tmv role (#238).
    lead = (caller.get('name') or settings.lead) if caller else settings.lead
    lead_pane = caller['pane_id'] if caller else None
    if only is not None:
        lead_pane = next((a['pane_id'] for a in agents if agent_name(a) == lead), None)
    lead_spec = state.get('lead_spec', settings.lead)
    if caller:
        if not caller.get('name'):
            herdr(project, 'agent', 'rename', lead_pane, lead)
        pin_lead_session(project, state, caller)
        state['lead_terminal'] = caller.get('terminal_id')
        state['lead_kind'] = caller.get('agent') or (caller.get('agent_session') or {}).get('agent')
        state['lead_spec'] = lead_spec
        state['lead_pane'] = lead_pane
        save_state(project, state)
        leads.register(project, lead_pane)
    if lead != settings.lead:
        from tomville.core.ville import update_ville, ville_path
        from tomville.core.settings import read_toml
        data = read_toml(ville_path(project)).get('team', {})
        update_ville(project, {'team': dict(data, lead=lead)})
    rows = []
    previous_pane = None
    for name, spec in settings.agents.items():
        if only is not None and name != only:
            continue
        pane = None
        try:
            agents = herdr(project, 'agent', 'list')['agents']
            live = next((a for a in agents if agent_name(a) == name), None)
            if caller and name == lead_spec:
                rows.append(dict(agent=name, place='here', pane=lead_pane, result=f'lead: {lead}'))
                continue
            if not caller and name == lead_spec and lead != name:
                live = next((a for a in agents if agent_name(a) == lead), live)
            if live:
                if spec.place == 'pane' and name != lead_spec:
                    previous_pane = live['pane_id']
                if not live.get('agent'):
                    pane = live['pane_id']
                    raise OSError('agent not detected')
                if name in (lead, lead_spec):
                    lead_pane = live['pane_id']
                    pin_lead_session(project, state, live)
                    state.update(lead_pane=lead_pane, lead_terminal=live.get('terminal_id'), lead_kind=live.get('agent'))
                    save_state(project, state)
                    leads.register(project, lead_pane)
                if live.get('agent_status') == 'blocked':
                    owned = state['agents'].get(name)
                    if owned and owned['pane'] == live['pane_id'] and not owned.get('prompt_sent'):
                        pane = live['pane_id']
                        raise OSError('blocked at startup')
                    rows.append(dict(agent=name, place=spec.place, pane=live['pane_id'], result='already running (waiting for an answer)'))
                    continue
                owned = state['agents'].get(name)
                if owned and owned['pane'] == live['pane_id'] and not owned.get('prompt_sent'):
                    run_command(['tmv', '-C', str(project), 'send', name, first_prompt(spec, lead, settings.agents, project)], project)
                    owned['prompt_sent'] = True
                    save_state(project, state)
                rows.append(dict(agent=name, place=spec.place, pane=live['pane_id'], result='already running'))
                continue
            owned = state['agents'].get(name)
            if owned:
                panes = herdr(project, 'pane', 'list')['panes']
                found = next((p for p in panes if p['pane_id'] == owned['pane'] and p.get('terminal_id') == owned['terminal']), None)
                if found:
                    if spec.place == 'pane':
                        previous_pane = owned['pane']
                    raise OSError('previous startup is still in this pane; inspect it before retrying')
            if name == lead_spec and not caller:
                lead = name
            owned = make_place(project, spec, lead_pane, previous_pane)
            pane = owned['pane']
            if spec.place == 'pane':
                previous_pane = pane
            state['agents'][name] = owned
            save_state(project, state)  # retain partial starts even if detection fails
            wait_shell(project, pane, settings.start_timeout)
            args = ['agent', 'start', name, '--kind', spec.kind, '--pane', pane, '--timeout', str(max(3001, int(settings.start_timeout * 1000)))]
            cli_args = agent_cli_args(spec, settings.clis)
            if cli_args:
                args += ['--', *cli_args]
            herdr(project, *args, timeout=max(3.001, settings.start_timeout) + 10)
            agents = herdr(project, 'agent', 'list')['agents']
            detected = next((a for a in agents if agent_name(a) == name and a['pane_id'] == pane), None)
            if not detected or not detected.get('agent') or detected.get('agent_status') in ('blocked', 'unknown'):
                raise OSError('agent not detected or blocked at startup')
            if name == lead:
                lead_pane = pane
                pin_lead_session(project, state, detected, fresh=True)
                state.update(lead_pane=pane, lead_terminal=detected.get('terminal_id'), lead_kind=detected.get('agent'))
                save_state(project, state)
                leads.register(project, pane)
            run_command(['tmv', '-C', str(project), 'send', name, first_prompt(spec, lead, settings.agents, project)], project)
            owned['prompt_sent'] = True
            restarted(state, name)
            save_state(project, state)
            rows.append(dict(agent=name, place=spec.place, pane=pane, result='started'))
        except ERRORS as exc:
            pane = pane or state['agents'].get(name, {}).get('pane')
            diagnostic = detection(project, spec, pane, str(exc))
            rows.append(dict(agent=name, place=spec.place, pane=pane, result='FAILED', **diagnostic))
    if open_office:
        rows.append(open_app_tab(project, settings, state, 'office', ['tmv', '-C', str(project)]))
    if settings.telegram['enabled']:
        rows.append(open_app_tab(project, settings, state, 'telegram', ['tmv', '-C', str(project), 'telegram', 'run']))
    return rows


def restarted(state: dict[str, object], name: str) -> None:
    """`name` started with fresh instructions: drop it from a pending role change (#238)."""
    change = state.get('role_change')
    names = change.get('restart') if isinstance(change, dict) else None
    if isinstance(names, list) and name in names:
        names.remove(name)
        if not names:
            state.pop('role_change')


def open_app_tab(project, settings, state, label, command):
    try:
        tabs = herdr(project, 'tab', 'list')['tabs']
        panes = herdr(project, 'pane', 'list')['panes']
        record = state.get(label)
        external = next((p for p in panes if p.get('cwd') == str(project) and any(t['tab_id'] == p.get('tab_id') and t.get('label') == label for t in tabs)), None)
        if not record and external:
            return dict(agent=label, place='tab', pane=external['pane_id'], result='already open')
        if not record or not any(p['pane_id'] == record['pane'] and p.get('terminal_id') == record['terminal'] for p in panes):
            result = herdr(project, 'tab', 'create', '--cwd', str(project), '--label', label, '--no-focus')
            pane = result['root_pane']
            record = state[label] = {'tab': result['tab']['tab_id'], 'pane': pane['pane_id'], 'terminal': pane.get('terminal_id')}
            save_state(project, state)
        if not record.get('launched'):
            wait_shell(project, record['pane'], settings.start_timeout)
            herdr(project, 'pane', 'run', record['pane'], shlex.join(command))
            record['launched'] = True
            save_state(project, state)
        return dict(agent=label, place='tab', pane=record['pane'], result='open')
    except ERRORS as exc:
        return dict(agent=label, place='tab', pane=None, result='FAILED', detail=str(exc))


class Refused(ValueError):
    """tmv down stopped nothing; `rows` is the preview that explains why."""

    def __init__(self, message: str, rows: list[dict[str, object]] | None = None) -> None:
        super().__init__(message)
        self.rows = rows or []


def status_text(status: str) -> str:
    return status + (' (busy)' if status == 'working' else ' (waiting for an answer)' if status == 'blocked' else '')


def owned_agents(settings: OfficeSettings, state: Mapping[str, object],
                 live: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    """This ville's running agents by configured name: a recorded pane, terminal and kind.

    herdr names are global across projects, so a name alone never makes an agent this ville's (#234, #242).
    """
    records = state.get('agents', {})
    if not isinstance(records, dict):
        return {}
    lead_spec = state.get('lead_spec', settings.lead)
    owned: dict[str, dict[str, object]] = {}
    for name in settings.agents:
        record = records.get(name, {})
        names = {name}
        if name in (settings.lead, lead_spec) and state.get('lead_pane'):
            record = dict(pane=state['lead_pane'], terminal=state.get('lead_terminal'), kind=state.get('lead_kind'))
            names.add(settings.lead)
        if not isinstance(record, dict) or not record.get('pane'):
            continue
        for agent in live:
            if not isinstance(agent, dict) or agent.get('pane_id') != record['pane']:
                continue
            if record.get('terminal') and agent.get('terminal_id') != record['terminal']:
                continue
            if agent.get('name') and agent['name'] not in names:
                continue
            kind = agent.get('agent') or (agent.get('agent_session') or {}).get('agent')
            if record.get('kind') and kind != record['kind']:
                continue
            owned[name] = agent
            break
    return owned


def at_prompt(project: Path, pane: str) -> bool:
    """A shell waiting at its prompt: closing it loses nothing."""
    try:
        info = herdr(project, 'pane', 'process-info', '--pane', pane, timeout=5)['process_info']
        foreground = info.get('foreground_processes', [])
        return bool(foreground) and all(p.get('pid') == info.get('shell_pid') for p in foreground)
    except ERRORS:
        return False


def inside(project: Path, cwd: object) -> bool:
    return isinstance(cwd, str) and bool(cwd) and Path(cwd).is_relative_to(project)


def herdr_others(project: Path, panes: list[dict[str, object]], live: list[dict[str, object]], *,
                 ours: set[str], shells: set[str], caller: str | None) -> list[str]:
    """What keeps herdr open, by workspace: every pane that isn't this ville's.

    This ville's: the caller, the panes being stopped (`ours`), and shells at their prompt that
    are in the project (worktrees included) or that held one of its agents (`shells`).
    """
    try:
        listed = herdr(project, 'workspace', 'list', timeout=5).get('workspaces', [])
        labels = {w['workspace_id']: w.get('label') or w['workspace_id'] for w in listed if isinstance(w, dict)}
    except ERRORS:
        labels = {}
    agents = {a.get('pane_id'): a for a in live if isinstance(a, dict)}
    found: dict[str, list[str]] = {}
    for pane in panes:
        pane_id = pane.get('pane_id')
        if pane_id == caller or pane_id in ours:
            continue
        agent = agents.get(pane_id)
        held = agent or pane.get('agent') or pane.get('agent_session')
        if not held and (pane_id in shells or inside(project, pane.get('cwd'))) and at_prompt(project, str(pane_id)):
            continue
        if held:
            what = (agent_name(agent) if agent else None) or str(pane.get('agent') or 'an') + ' agent'
        else:
            what = f"pane in {pane.get('cwd') or pane_id}"
        workspace = str(pane.get('workspace_id') or '?')
        found.setdefault(labels.get(workspace, workspace), []).append(str(what))
    return [f"{label} ({', '.join(items)})" for label, items in found.items()]


def write_last_down(project: Path, record: dict[str, object]) -> None:
    """The summary the next plain `tmv` prints (#243): the pane running tmv down closes with herdr."""
    path = project / LAST_DOWN
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(record, indent=2) + '\n')
    temp.replace(path)


def stop_herdr(project: Path) -> None:
    """The last step of a full `tmv down`: everything left in herdr is this ville's."""
    try:
        run_command(argv('server', 'stop'), project, timeout=30)
    except ERRORS:
        try:
            record = json.loads((project / LAST_DOWN).read_text())
            write_last_down(project, dict(record, herdr='kept'))
        except ERRORS:
            pass
        raise


def full_targets(settings: OfficeSettings, state: dict[str, object], live: list[dict[str, object]],
                 caller: str | None) -> tuple[list[tuple[str, str | None, dict[str, object], bool]], list[dict[str, object]]]:
    """Workers, then the secretary, then the lead; only agents in this ville's recorded panes stop."""
    lead_spec = state.get('lead_spec', settings.lead)
    mine = owned_agents(settings, state, live)
    specs = sorted(settings.agents.values(), key=lambda spec: 2 if spec.name == lead_spec else 1 if spec.role == 'secretary' else 0)
    targets: list[tuple[str, str | None, dict[str, object], bool]] = []
    preview: list[dict[str, object]] = []
    for spec in specs:
        target = settings.lead if spec.name == lead_spec else spec.name
        record = state['agents'].get(spec.name) or {}
        agent = mine.get(spec.name)
        if agent:
            created = record.get('pane') == agent['pane_id']
            if not created:  # the adopted lead: its pane was there before tmv up and stays
                kind = agent.get('agent') or (agent.get('agent_session') or {}).get('agent')
                record = {'pane': agent['pane_id'], 'terminal': agent.get('terminal_id'), 'place': spec.place, 'kind': kind}
            status = str(agent.get('agent_status') or 'unknown')
            result = 'kept: lead/caller' if agent['pane_id'] == caller else status_text(status)
            targets.append((target, spec.name, record, created))
        else:
            namesake = any(agent_name(a) == target for a in live)
            result = "not this ville's; kept" if namesake else 'not running'
            targets.append((target, spec.name, record, True))
        preview.append(dict(agent=target, pane=record.get('pane'), result=result))
    for label in ('office', 'telegram'):
        if state.get(label):
            targets.append((label, None, state[label], True))
            preview.append(dict(agent=label, pane=state[label].get('pane'), result='open'))
    return targets, preview


def busy_agents(settings: OfficeSettings, state: dict[str, object], live: list[dict[str, object]],
                caller: str | None, only: str | None = None) -> list[str]:
    lead_spec = state.get('lead_spec', settings.lead)
    return [settings.lead if name == lead_spec else name for name, agent in owned_agents(settings, state, live).items()
            if (only is None or name == only) and agent.get('pane_id') != caller and agent.get('agent_status') in BUSY]


def refusal(names: list[str]) -> str:
    one = len(names) == 1
    return (f"{', '.join(names)} {'is' if one else 'are'} working or waiting for an answer; nothing was stopped"
            f" (use --force to stop {'it' if one else 'them'} anyway)")


def down(project: Path, name: str | None = None, *, settings: OfficeSettings | None = None, agents: bool = False,
         confirm: Callable[[list[dict[str, object]]], bool] | None = None, force: bool = False) -> list[dict[str, object]]:
    """Office only by default here; the CLI's default is the full shutdown (agents=True, #242).

    Full: this ville's agents (recorded panes only), the office and Telegram tabs, then herdr itself
    when nothing else runs in it. Busy agents refuse the whole shutdown unless `force`.
    """
    if os.environ.get('HERDR_ENV') != '1':
        raise ValueError('run tmv down inside herdr')
    state = load_state(project)
    panes = herdr(project, 'pane', 'list')['panes']
    live_agents = herdr(project, 'agent', 'list')['agents'] if agents or name else []
    caller = os.environ.get('HERDR_PANE_ID')
    targets: list[tuple[str, str | None, dict[str, object], bool]] = []
    preview: list[dict[str, object]] = []
    if agents:
        if settings is None or settings.team != 'lead':
            raise ValueError('tmv down needs lead-team settings')
        targets, preview = full_targets(settings, state, live_agents, caller)
        ours = {str(r['pane']) for _, _, r, _ in targets if r.get('pane')}
        others = herdr_others(project, panes, live_agents, ours=ours, shells=set(), caller=caller)
        preview.append(dict(agent='herdr', pane=None, result='stays open: ' + '; '.join(others) if others else 'closes'))
        busy = busy_agents(settings, state, live_agents, caller)
        if busy and not force:
            raise Refused(refusal(busy), preview)
        if confirm is None or not confirm(preview):
            return [dict(row, result='kept: lead/caller' if row['result'] == 'kept: lead/caller' else 'cancelled') for row in preview]
    elif name:
        key = state.get('lead_spec', settings.lead) if settings and name == settings.lead else name
        record = state['agents'].get(key)
        if not record:
            if any(agent_name(a) == name for a in live_agents):
                raise Refused(f"{name} wasn't started by Tomville; stop it in its pane")
            return [dict(agent=name, place=None, pane=None, result='not running')]
        agent = next((a for a in live_agents if a.get('pane_id') == record.get('pane')), None)
        status = str(agent.get('agent_status') or 'unknown') if agent else 'not running'
        preview = [dict(agent=name, pane=record.get('pane'), result=status_text(status))]
        if status in BUSY and not force:
            raise Refused(refusal([name]), preview)
        if confirm is not None and not confirm(preview):
            return [dict(row, result='cancelled') for row in preview]
        targets.append((name, key, record, True))
    elif state.get('office'):
        targets.append(('office', None, state['office'], True))
    # Confirmation may take time: verify identities and statuses again before sending input.
    if agents or name:
        panes = herdr(project, 'pane', 'list')['panes']
        live_agents = herdr(project, 'agent', 'list')['agents']
        if not force:
            if agents and settings is not None:
                busy = busy_agents(settings, state, live_agents, caller)
            else:
                pane = targets[0][2].get('pane')
                busy = [name] if any(a.get('pane_id') == pane and a.get('agent_status') in BUSY for a in live_agents) else []
            if busy:
                raise Refused(refusal(busy) + '; it started while you were answering')
    rows = []
    for target, key, record, owned in targets:
        pane = record.get('pane')
        row = dict(agent=target, place=record.get('place', 'tab' if key is None else None), pane=pane)
        try:
            if pane and (pane == caller or (not agents and pane == state.get('lead_pane'))):
                rows.append(dict(row, result='kept: lead/caller'))
                continue
            live = next((p for p in panes if p['pane_id'] == pane), None)
            if live:
                if not record.get('terminal') or live.get('terminal_id') != record['terminal']:
                    raise OSError('pane terminal identity changed or is unavailable; kept')
                agent = next((a for a in live_agents if a['pane_id'] == pane), None)
                if key is None:
                    if live.get('agent') or live.get('agent_session'):
                        raise OSError(f'{target} now holds an agent; kept')
                    herdr(project, 'tab', 'close', record['tab'])
                else:
                    occupant = agent_name(agent) if agent else None
                    if occupant and occupant != target:
                        raise OSError(f'pane now belongs to {occupant}; kept')
                    if agent is None and (live.get('agent') or live.get('agent_session')):
                        raise OSError('pane agent identity is unavailable; kept for inspection')
                    if agent:
                        kind = agent.get('agent') or record.get('kind')
                        profile = clis.load(kind if isinstance(kind, str) else None)
                        if profile.quit_command:
                            herdr(project, 'agent', 'prompt', pane, profile.quit_command)
                        else:
                            herdr(project, 'agent', 'send-keys', pane, 'ctrl+c')
                        print(f'waiting for {target} to quit…', file=sys.stderr, flush=True)
                        wait_shell(project, pane, settings.start_timeout if settings else DEFAULT_START_TIMEOUT)
                    elif not owned:
                        raise OSError('agent identity is unavailable; kept for inspection')
                    if owned:
                        herdr(project, 'pane', 'close', pane)
                result = 'stopped' if owned else 'stopped (pane kept)'
            elif agents and key and any(agent_name(a) == target for a in live_agents):
                result = "not this ville's; kept"
            else:
                result = 'not running'
            if key is None:
                state[target] = None
            elif key in state['agents']:
                del state['agents'][key]
            save_state(project, state)
            rows.append(dict(row, result=result))
        except ERRORS as exc:
            rows.append(dict(row, result=f'FAILED: {exc}'))
    if agents:
        leads.unregister(project)
        rows.append(finish_full(project, rows, live_agents, caller))
    return rows


def finish_full(project: Path, rows: list[dict[str, object]], live: list[dict[str, object]],
                caller: str | None) -> dict[str, object]:
    """Decide on herdr after the team stopped, and keep the summary before herdr closes."""
    try:
        panes = herdr(project, 'pane', 'list')['panes']
        live = herdr(project, 'agent', 'list')['agents']
        shells = {str(r['pane']) for r in rows if r.get('pane') and r['result'] == 'stopped (pane kept)'}
        others = herdr_others(project, panes, live, ours=set(), shells=shells, caller=caller)
    except ERRORS as exc:
        others = [f'herdr did not answer: {exc}']
    stopped = [str(r['agent']) for r in rows if r['agent'] not in ('office', 'telegram') and str(r['result']).startswith('stopped')]
    kept = [f"{r['agent']}: {r['result']}" for r in rows if not str(r['result']).startswith(('stopped', 'not running'))]
    record: dict[str, object] = {'time': datetime.now().astimezone().isoformat(timespec='seconds'), 'stopped': stopped,
                                 'herdr': 'kept' if others else 'closed'}
    if kept:
        record['kept'] = kept
    if others:
        record['reason'] = 'other workspaces/panes are running: ' + '; '.join(others)
    write_last_down(project, record)
    result = 'kept: other workspaces/panes are running: ' + '; '.join(others) if others else 'closing'
    return dict(agent='herdr', place='server', pane=None, result=result)
