"""Reassign roles in a lead team: `tmv role NAME lead|worker|secretary` (#238).

Moving the lead role is for Tom only: it needs a terminal and is refused from any
agent's pane. Workers and the secretary can be changed by Tom or by the lead. Every
check runs before anything is written; then ville.toml, the generated AGENTS.md
block, the lead registry and the team record change, the agents concerned are told,
and they are offered a restart, because a running agent keeps its start-up
instructions until it starts again. No UI code here.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path

from tomville.core import agents, clis, leads, messages, team, ville
from tomville.core.settings import OfficeSettings, load_settings, read_toml, settings_from_data

ROLES = ('lead', 'worker', 'secretary')
BUSY = ('working', 'blocked')
Live = dict[str, object]


@dataclass
class RoleOptions:
    yes: bool = False
    email: str | None = None
    no_restart: bool = False


def live_agents(project: Path) -> list[Live]:
    """herdr's agent list; raises when herdr can't be read (never guess "nobody is busy")."""
    rows = team.herdr(project, 'agent', 'list', timeout=5)['agents']
    if not isinstance(rows, list):
        raise ValueError('herdr returned no agent list')
    return [row for row in rows if isinstance(row, dict)]


def live_or_stopped(project: Path) -> list[Live]:
    """herdr's agent list, or none at all when its server clearly isn't running (after `tmv down`, #242).
    Any other herdr error still raises."""
    try:
        return live_agents(project)
    except team.ERRORS:
        if team.server_stopped(project):
            return []
        raise


def inside(path: object, root: Path) -> bool:
    if not isinstance(path, str) or not path:
        return False
    try:
        Path(path).resolve().relative_to(root)
    except (OSError, ValueError):
        return False
    return True


def ville_agents(project: Path, settings: OfficeSettings, live: list[Live]) -> dict[str, Live]:
    """This ville's running agents: its recorded panes, plus agents of the same name working in this project."""
    owned = agents.running(project, settings)
    root = project.resolve()
    for agent in live:
        name = agent.get('name')
        if isinstance(name, str) and name in settings.agents and name not in owned and inside(agent.get('cwd'), root):
            owned[name] = agent
    return owned


def recorded_panes(project: Path) -> set[str]:
    try:
        state = team.load_state(project)
    except (OSError, ValueError):
        return set()
    records = state.get('agents', {}) if isinstance(state, dict) else {}
    panes = {record.get('pane') for record in records.values() if isinstance(record, dict)} if isinstance(records, dict) else set()
    panes.add(state.get('lead_pane') if isinstance(state, dict) else None)
    return {pane for pane in panes if isinstance(pane, str) and pane}


def agent_pane(project: Path, pane: str, live: list[Live]) -> bool:
    """True when `pane` holds an agent (any CLI) or one of this ville's recorded agents."""
    return pane in recorded_panes(project) or any(
        agent.get('pane_id') == pane and (agent.get('agent') or agent.get('agent_session') or agent.get('name')) for agent in live)


def pending(project: Path) -> list[str]:
    """Agents still running with the instructions they had before a role change."""
    try:
        change = team.load_state(project).get('role_change')
    except (OSError, ValueError, AttributeError):
        return []
    names = change.get('restart') if isinstance(change, dict) else None
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def pending_text(names: list[str]) -> str:
    return f"role change pending: restart {' and '.join(names)} (tmv up)"


def pending_check(project: Path) -> dict[str, object] | None:
    """The `tmv doctor` warning while a role change waits for restarts."""
    names = pending(project)
    if not names:
        return None
    return dict(name='Roles', ok=False, detail=pending_text(names),
                fix='tmv role offers the restart inside herdr; or stop them and run tmv up', required=False)


def change(project: Path, settings: OfficeSettings, name: str, role: str, options: RoleOptions, *,
           terminal: bool, ask: ville.Ask, confirm: Callable[[str], bool],
           config: Path | None = None, say: Callable[[str], None] = print) -> int:
    """Check, then save and refresh everything that names the role; returns 1 when a step failed."""
    if role not in ROLES:
        raise ValueError(f'role must be one of {", ".join(ROLES)}')
    if not ville.has_ville(project):
        raise ValueError('no ville in this project; run tmv new first')
    if settings.demo:
        raise ValueError('tmv role cannot change a demo team')
    if settings.team != 'lead':
        raise ValueError('tmv role supports lead teams only; pipeline setup is tracked in #212')
    if name not in settings.agents:
        raise ValueError(f'{name} is not in this ville ({", ".join(settings.agents) or "no agents"})')
    lead = settings.lead or ''
    pane = os.environ.get('HERDR_PANE_ID') or None
    if role == 'lead':
        if name == lead:
            raise ValueError(f'{name} is already the lead')
        if not terminal:
            raise ValueError('only Tom can move the lead role: run tmv role in a terminal')
        try:
            live = live_or_stopped(project)
        except team.ERRORS as exc:
            raise ValueError(f"herdr can't be read, so nothing changed: {exc}") from exc
        if pane and agent_pane(project, pane, live):
            raise ValueError("only Tom can move the lead role: run tmv role from your own shell, not an agent's pane")
    else:
        if name == lead:
            raise ValueError(f'{name} is the lead; give the lead role to another agent first: tmv role OTHER lead')
        try:
            live = live_or_stopped(project)
        except team.ERRORS as exc:
            if pane:
                raise ValueError(f"herdr can't be read, so the caller can't be checked: {exc}") from exc
            live = []
    running = ville_agents(project, settings, live)
    by_lead = bool(pane) and running.get(lead, {}).get('pane_id') == pane
    if role != 'lead' and pane and not by_lead and agent_pane(project, pane, live):
        raise ValueError(f'only Tom or the lead ({lead}) can change roles')
    who = lead if by_lead else 'Tom'
    secretary = next((n for n, spec in settings.agents.items() if spec.role == 'secretary'), None)
    data = deepcopy(read_toml(ville.ville_path(project)))
    specs = data.setdefault('agents', {})
    restart: list[str]
    if role == 'lead':
        for agent in (lead, name):
            status = running.get(agent, {}).get('agent_status')
            if status in BUSY:
                raise ValueError(f'{agent} is {status} in herdr; wait until it is idle, so no task is cut off halfway')
        data.setdefault('team', {})['lead'] = name
        if lead in specs:
            specs[lead]['place'] = 'worktree'  # the old lead's checkout: .tomville/worktrees/OLD
        specs[name]['place'] = 'here'  # the lead works in the project folder
        if specs[name].pop('role', None) == 'secretary':
            specs[name].pop('email', None)
            data['telegram'] = telegram_from(data, settings, name, None)
        notice = f"Tom made {name} the lead; {lead} is now a worker. You'll be restarted with your new instructions."
        restart = [lead, name]
        question = f'Make {name} the lead instead of {lead}? [y/N] '
    elif role == 'secretary':
        if name == secretary:
            raise ValueError(f'{name} is already the secretary')
        email = options.email or (settings.agents[secretary].email if secretary else '')
        if not email:
            default = ville.git_email(project)
            email = default if options.yes else ask('Email address for the secretary', default).strip()
        specs[name]['role'] = 'secretary'
        if email:
            specs[name]['email'] = email
        if secretary:
            specs[secretary].pop('role', None)
            specs[secretary].pop('email', None)
        data['telegram'] = telegram_from(data, settings, secretary, name)
        restart = [n for n in (secretary, name) if n]
        notice = (f'{who} made {name} the secretary' + (f'; {secretary} is now a worker' if secretary else '')
                  + ". You'll be restarted with your new instructions.")
        question = ''
    else:
        if name != secretary:
            raise ValueError(f'{name} is already a worker')
        specs[name].pop('role', None)
        specs[name].pop('email', None)
        data['telegram'] = telegram_from(data, settings, name, None)
        restart = [name]
        notice = f"{who} made {name} a worker; the team has no secretary now. You'll be restarted with your new instructions."
        question = ''
    if 'telegram' in data and not data['telegram']:
        data.pop('telegram')
    settings_from_data(data)  # every check precedes every write
    if question and not options.yes and not confirm(question):
        say('role: cancelled, nothing changed')
        return 0
    path = ville.write_ville(project, data)
    say(f"ville: {name} is now {'a worker' if role == 'worker' else 'the ' + role} in {path}" + (f'; {lead} is a worker' if role == 'lead' else
                                                       f'; {secretary} is a worker' if role == 'secretary' and secretary else ''))
    updated = load_settings(project, config=config)
    to_restart = [n for n in restart if n in running]
    state = team.load_state(project)
    if role == 'lead':
        for key in ('lead_pane', 'lead_terminal', 'lead_kind', 'lead_session_id', 'lead_spec'):
            state.pop(key, None)  # set again for the new lead when it starts (team.up)
        leads.unregister(project)
        say(f'lead registry: cleared {lead}; {name} is registered when it starts')
    if to_restart:
        names = list(dict.fromkeys([*pending(project), *to_restart]))
        state['role_change'] = dict(restart=names)
    team.save_state(project, state)
    failed = ville.run_steps(project, updated, ['rules', 'hook'] if role == 'lead' else ['rules'],
                             ville.claude_settings_path(), say)
    for agent in to_restart:
        target = running[agent].get('pane_id')
        try:
            messages.send(project, agent, notice, target=target if isinstance(target, str) else None,
                          sender=who if who != 'Tom' else None, process_timeout=10)
            say(f'notice: told {agent}')
        except team.ERRORS as exc:
            say(f'notice: FAILED to tell {agent}: {exc}')
            failed += 1
    if not to_restart:
        say('restart: not needed (no running agent concerned)')
        return int(bool(failed))
    offer = f"Restart {' and '.join(to_restart)} now? [Y/n] "
    if (os.environ.get('HERDR_ENV') == '1' and not options.no_restart
            and (options.yes or (terminal and confirm(offer)))):
        failed += restart_agents(project, updated, to_restart, running, say)
    else:
        say('restart: ' + pending_text(pending(project)))
    return int(bool(failed))


def telegram_from(data: dict[str, object], settings: OfficeSettings, old: str | None, new: str | None) -> dict[str, object]:
    """The [telegram] table with the secretary's name swapped in `from` ("lead" keeps meaning the lead)."""
    table = dict(data.get('telegram') or {})
    allowed = list(settings.telegram['from'])
    if old in allowed:
        allowed = [new if n == old else n for n in allowed if new is not None or n != old]
    elif new is not None and old is None and 'secretary' in allowed and 'secretary' not in settings.agents:
        allowed = [new if n == 'secretary' else n for n in allowed]  # the default list names the default secretary
    allowed = list(dict.fromkeys(n for n in allowed if n))
    if allowed != list(settings.telegram['from']):
        table['from'] = allowed
    return table


def stop(project: Path, settings: OfficeSettings, name: str, agent: Live) -> str:
    """Quit `name` in its pane and close the pane, checking it is still the same agent first."""
    pane, terminal = agent.get('pane_id'), agent.get('terminal_id')
    if not isinstance(pane, str) or pane == os.environ.get('HERDR_PANE_ID'):
        raise OSError('its pane is the caller or unknown; kept')
    now = next((a for a in live_agents(project) if a.get('pane_id') == pane), None)
    if now is None or (terminal and now.get('terminal_id') != terminal) or team.agent_name(now) not in (name, agent.get('agent')):
        raise OSError('its pane changed since the check; kept')
    kind = now.get('agent') or (now.get('agent_session') or {}).get('agent')
    profile = clis.load(kind if isinstance(kind, str) else None)
    if profile.quit_command:
        team.herdr(project, 'agent', 'prompt', pane, profile.quit_command)
    else:
        team.herdr(project, 'agent', 'send-keys', pane, 'ctrl+c')
    team.wait_shell(project, pane, settings.start_timeout)
    team.herdr(project, 'pane', 'close', pane)
    state = team.load_state(project)
    state.get('agents', {}).pop(name, None)
    team.save_state(project, state)
    return pane


def restart_agents(project: Path, settings: OfficeSettings, names: list[str], running: dict[str, Live],
                   say: Callable[[str], None]) -> int:
    """Stop each agent, then start it again in its new place (the lead first); team.up clears the pending note."""
    failed = 0
    stopped = []
    for name in names:
        try:
            say(f'restart: stopped {name} in {stop(project, settings, name, running[name])}')
            stopped.append(name)
        except team.ERRORS as exc:
            say(f'restart: FAILED to stop {name}: {exc}')
            failed += 1
    for name in sorted(stopped, key=lambda n: n != settings.lead):
        try:
            rows = team.up(project, settings, open_office=False, only=name)
        except team.ERRORS as exc:
            say(f'restart: FAILED to start {name}: {exc}')
            failed += 1
            continue
        for row in rows:
            if row.get('agent') == name:
                say(f"restart: {name} · {row.get('pane') or '—'} · {row['result']}")
                failed += str(row['result']).startswith('FAILED')
    return failed
