"""Sequential, restartable team startup and diagnostics. No UI dependencies."""
from __future__ import annotations

from collections.abc import Mapping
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
ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def herdr(project, *args, timeout=30):
    raw = run_command(argv(*args), project, timeout=timeout)
    if not raw:
        return {}
    data = json.loads(raw)
    if data.get('error'):
        raise OSError('herdr ' + ' '.join(args[:2]) + ': ' + json.dumps(data['error']))
    return data['result']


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


def down(project, name=None, *, settings=None, agents=False, confirm=None):
    """Default to office-only. Full shutdown requires explicit confirmation."""
    if os.environ.get('HERDR_ENV') != '1':
        raise ValueError('run tmv down inside herdr')
    state = load_state(project)
    panes = herdr(project, 'pane', 'list')['panes']
    live_agents = herdr(project, 'agent', 'list')['agents'] if agents or name else []
    caller = os.environ.get('HERDR_PANE_ID')
    targets = []
    if agents:
        if settings is None or settings.team != 'lead':
            raise ValueError('tmv down --agents requires lead-team settings')
        specs = list(settings.agents.values())
        specs.sort(key=lambda spec: 2 if spec.name == state.get('lead_spec', settings.lead) else 1 if spec.role == 'secretary' else 0)
        for spec in specs:
            target = settings.lead if spec.name == state.get('lead_spec', settings.lead) else spec.name
            owned = state['agents'].get(spec.name)
            if owned and not any(p['pane_id'] == owned['pane'] for p in panes):
                owned = None
            live = next((a for a in live_agents if agent_name(a) == target), None)
            record = owned or ({'pane': live['pane_id'], 'terminal': live.get('terminal_id'), 'place': spec.place, 'kind': spec.kind} if live else {})
            targets.append((target, spec.name, record, bool(owned)))
    elif name:
        record = state['agents'].get(name)
        targets.append((name, name, record or {}, bool(record)))
    if not name and state.get('office'):
        targets.append(('office', None, state['office'], True))
    if agents and state.get('telegram'):
        targets.append(('telegram', None, state['telegram'], True))
    if agents:
        preview = []
        for target, key, record, owned in targets:
            live = next((a for a in live_agents if a['pane_id'] == record.get('pane')), None)
            status = live.get('agent_status', 'unknown') if live else 'not running'
            flag = ' (busy)' if status == 'working' else ' (waiting for an answer)' if status == 'blocked' else ''
            result = 'kept: lead/caller' if caller and record.get('pane') == caller else status + flag
            preview.append(dict(agent=target, pane=record.get('pane'), result=result))
        if confirm is None or not confirm(preview):
            return [dict(row, result='kept: lead/caller' if row['result'] == 'kept: lead/caller' else 'cancelled') for row in preview]
    # Confirmation may take time: verify identities again before sending input.
    if agents:
        panes = herdr(project, 'pane', 'list')['panes']
        live_agents = herdr(project, 'agent', 'list')['agents']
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
    return rows
