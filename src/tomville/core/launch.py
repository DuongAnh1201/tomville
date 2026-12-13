"""Bring herdr and the team back from a normal terminal (#243), the other half of `tmv down` (#242).

Plain `tmv` outside herdr, in a lead-team ville: start the herdr server if needed, find
or create this ville's workspace, run `tmv up` in one of its shell panes (so the start
logic stays in `team.up`), then hand the terminal to herdr. Settings are never written;
only the runtime team record remembers the workspace id. No UI code here.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tomville.core import agents, team
from tomville.core.commands import run_command
from tomville.core.herdr_cli import argv
from tomville.core.settings import OfficeSettings

LAST_DOWN = team.LAST_DOWN  # written by tmv down (#242)
SERVER_WAIT = 15.0  # seconds for a fresh headless server to answer
HINT = 'start the team with `tmv up` inside herdr, or run `tmv` in a terminal'
MISSING = "herdr isn't installed, so the team can't start; install it (README: Install) and run `tmv` again"


@dataclass
class Plan:
    """What plain `tmv` would do: start the server, and/or open the team in a workspace."""

    server: bool  # the herdr server is running
    team: bool  # this ville's team runs in its recorded panes

    @property
    def question(self) -> str:
        if not self.server:
            return "herdr isn't running. Start herdr and the team?"
        return "The team isn't running in herdr. Open the team in herdr?"


def installed() -> bool:
    """herdr is on PATH. Without it there is nothing to start, so nothing to ask."""
    return shutil.which('herdr') is not None


def server_running(project: Path) -> bool:
    """`herdr status server` answers: exit status 0 (it fails when no server can be reached)."""
    try:
        run_command(['herdr', 'status', 'server', '--json'], project, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def plan(project: Path, settings: OfficeSettings) -> Plan:
    if not server_running(project):
        return Plan(server=False, team=False)
    return Plan(server=True, team=bool(agents.running(project, settings)))


def last_down(project: Path) -> str | None:
    """The line about the last `tmv down` (#242 writes .tomville/last-down.json), or None."""
    try:
        data = json.loads((project / LAST_DOWN).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    parts = []
    stamp = data.get('time')
    if isinstance(stamp, str):
        try:
            parts.append(datetime.fromisoformat(stamp).strftime('%Y-%m-%d %H:%M'))
        except ValueError:
            parts.append(stamp)
    stopped = data.get('stopped', data.get('agents_stopped'))
    count = len(stopped) if isinstance(stopped, list) else stopped if isinstance(stopped, int) else None
    if count is not None:
        parts.append(f"{count} agent{'' if count == 1 else 's'} stopped")
    herdr = data.get('herdr', data.get('herdr_closed'))
    if herdr in ('closed', True):
        parts.append('herdr closed')
    elif herdr in ('kept', 'open', False):
        parts.append('herdr kept open')
    return 'Last shutdown: ' + ', '.join(parts) if parts else None


def start_server(project: Path, *, wait: float = SERVER_WAIT,
                 spawn: Callable[[list[str]], object] | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
    """Start a headless `herdr server` in its own session and wait until it answers."""
    command = argv('server')
    if spawn is None:
        subprocess.Popen(command, cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        spawn(command)
    deadline = time.monotonic() + wait
    while not server_running(project):
        if time.monotonic() >= deadline:
            raise OSError(f'herdr server did not answer within {wait:g} s; try `herdr server` yourself')
        sleep(0.2)


def same_folder(path: object, project: Path) -> bool:
    if not isinstance(path, str) or not path:
        return False
    try:
        return Path(path).resolve() == project.resolve()
    except OSError:
        return False


def find_workspace(project: Path, state: dict[str, object]) -> str | None:
    """This ville's workspace: the recorded id if herdr still has it, else one with a pane in the project folder.

    Never by agent names: they are global across projects (#234).
    """
    workspaces = team.herdr(project, 'workspace', 'list', timeout=5).get('workspaces', [])
    ids = [w.get('workspace_id') for w in workspaces if isinstance(w, dict)]
    recorded = state.get('workspace')
    if isinstance(recorded, str) and recorded in ids:
        return recorded
    panes = team.herdr(project, 'pane', 'list', timeout=5).get('panes', [])
    return next((p['workspace_id'] for p in panes if isinstance(p, dict) and p.get('workspace_id') in ids
                 and same_folder(p.get('cwd'), project)), None)


def shell_pane(project: Path, workspace: str) -> str:
    """A pane of `workspace` in the project folder with no agent in it, else a new tab there."""
    panes = team.herdr(project, 'pane', 'list', timeout=5).get('panes', [])
    for pane in panes:
        if (isinstance(pane, dict) and pane.get('workspace_id') == workspace and same_folder(pane.get('cwd'), project)
                and not pane.get('agent') and not pane.get('agent_session')):
            return str(pane['pane_id'])
    created = team.herdr(project, 'tab', 'create', '--workspace', workspace, '--cwd', str(project),
                         '--label', 'tmv', '--no-focus')
    return str(created['root_pane']['pane_id'])


def tmv_command() -> list[str]:
    """This very tmv, so the pane runs the same install even when it isn't on herdr's PATH."""
    found = shutil.which(sys.argv[0]) if sys.argv and sys.argv[0] else None
    return [str(Path(found).resolve())] if found and Path(found).name in ('tmv', 'tomville') else ['tmv']


def open_team(project: Path, settings: OfficeSettings, current: Plan, name: str,
              say: Callable[[str], None] = print, *, spawn: Callable[[list[str]], object] | None = None,
              sleep: Callable[[float], None] = time.sleep) -> str:
    """Start the server if needed, find or create the workspace, run `tmv up` in it; returns the workspace id."""
    if not current.server:
        say('herdr: starting the server…')
        start_server(project, spawn=spawn, sleep=sleep)
    state = team.load_state(project)
    workspace = find_workspace(project, state)
    if workspace is None:
        created = team.herdr(project, 'workspace', 'create', '--cwd', str(project), '--label', name, '--no-focus')
        workspace = str(created['workspace']['workspace_id'])
        pane = str(created['root_pane']['pane_id'])
        say(f'herdr: created workspace {workspace} ({name})')
    else:
        pane = shell_pane(project, workspace)
        say(f'herdr: reusing workspace {workspace}')
    state = team.load_state(project)
    state['workspace'] = workspace
    team.save_state(project, state)
    team.wait_shell(project, pane, settings.start_timeout)
    team.herdr(project, 'pane', 'run', pane, shlex.join([*tmv_command(), '-C', str(project), 'up']))
    say(f'herdr: running tmv up in {pane}')
    team.herdr(project, 'workspace', 'focus', workspace)
    return workspace


def attach(exec_: Callable[[str, list[str]], object] | None = None) -> None:
    """Replace this process with the herdr client, attached to the running server."""
    command = argv()
    (exec_ or os.execvp)(command[0], command)
