"""Read-only environment checks with concrete fixes."""
from __future__ import annotations
from pathlib import Path

import asyncio
import json
import os
import shutil
import sys
import subprocess

from tomville.core.commands import run_command
from tomville.core.herdr_cli import TESTED_RANGE, tested_version
from tomville.core.events import EventReader, agent_list
from tomville.core.settings import OfficeSettings, config_path


def profile_checks(settings: OfficeSettings) -> list[dict[str, object]]:
    """One line per agent: its kind, where its CLI profile comes from, and which features are on or off."""
    from tomville.core import clis

    checks = []
    for name, spec in settings.agents.items():
        profile = clis.profile_for(spec.kind, settings.clis)
        source = clis.profile_source(spec.kind, settings.clis)
        on = [feature for hook, feature in clis.FEATURES.items() if hook in profile.events and (profile.verified or hook not in clis.VERIFIED_HOOKS)]
        off = [feature for hook, feature in clis.FEATURES.items() if hook not in profile.events or (not profile.verified and hook in clis.VERIFIED_HOOKS)]
        start = ' '.join(profile.start_args) or 'none'
        model = (f'{profile.model_flag} {spec.model}' if profile.model_flag else f'not passed ({spec.kind} takes no model flag): {spec.model}'
                 ) if spec.model else 'CLI default'
        detail = (f'kind {spec.kind}, profile {source}; start options: {start}; model: {model}; '
                  f'on: {", ".join(on) or "none"}; off: {", ".join(off) or "none"}')
        checks.append(dict(name=f'CLI {name}', ok=True, detail=detail, fix='', required=False))
    return checks



def category_check(settings: OfficeSettings) -> dict[str, object]:
    from tomville.core.categories import CategoryScheme

    scheme = CategoryScheme.load(settings)
    detail = ('on (' + scheme.source + '): ' + ', '.join(scheme.names())) if settings.work_categories else 'off'
    if scheme.skipped_stages:
        detail += '; skipped stages: ' + ', '.join(f'{stage} ({reason})' for stage, reason in scheme.skipped_stages.items())
    return dict(name='Work categories', ok=True, detail=detail, fix='', required=False)

def diagnose(project: Path, settings: OfficeSettings, config: Path | None = None) -> dict[str, object]:
    checks = []
    expected = set(settings.pets) | set(settings.stages) | set(settings.agents)
    if settings.lead:
        expected.add(settings.lead)
    def add(name: str, ok: bool, detail: str, fix: str = '', required: bool = False) -> None:
        checks.append(dict(name=name, ok=ok, detail=detail, fix=fix if not ok else '', required=required))
    add('Python', sys.version_info >= (3, 11), sys.version.split()[0], 'Install Python 3.11+', True)
    size = shutil.get_terminal_size()
    add('Terminal', True, f'{size.columns} × {size.lines} cells')
    herdr = shutil.which('herdr')
    add('herdr', bool(herdr), herdr or 'not on PATH', 'Install herdr and add it to PATH', True)
    if herdr:
        try:
            version = run_command(['herdr', '--version'], project)
            add('herdr version', tested_version(version), f'{version}; tested {TESTED_RANGE}', f'Use herdr {TESTED_RANGE}; check herdr --version')
        except (OSError, subprocess.SubprocessError) as exc:
            add('herdr version', False, str(exc), 'Check herdr --version')
    add('Inside herdr', os.environ.get('HERDR_ENV') == '1', 'HERDR_ENV=' + os.environ.get('HERDR_ENV', ''), 'Run tmv in a herdr pane', True)
    agents = []
    try:
        agents = asyncio.run(agent_list())
        add('Agent connection', True, f'{len(agents)} agents')
        expected = set(settings.pets) | set(settings.stages) | set(settings.agents)
        if settings.lead:
            expected.add(settings.lead)
        try:
            integrations = run_command(['herdr', 'integration', 'status'], project)
            for kind in sorted({a.kind for a in agents}):
                line = next((line for line in integrations.splitlines() if line.startswith(kind + ':')), '')
                add(f'Integration {kind}', ': current' in line, line or 'not found', f'herdr integration install {kind}')
        except (OSError, subprocess.SubprocessError) as exc:
            add('Integrations', False, str(exc), 'herdr integration status')
        for name in sorted(expected):
            add(f'Agent {name}', any(a.name == name for a in agents), name, f'herdr agent start {name} --kind <kind> --pane <pane>')
    except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError) as exc:
        add('Agent connection', False, str(exc), 'Start herdr and check HERDR_SOCKET_PATH', True)
    from tomville.core.team import detection, load_state
    try:
        state = load_state(project)
        for name, spec in settings.agents.items():
            live = next((a for a in agents if a.name == name), None)
            executable = shutil.which(spec.kind)
            script = False
            if executable:
                try:
                    with open(executable, 'rb') as stream:
                        script = b'node' in stream.read(256).split(b'\n', 1)[0]
                except OSError:
                    pass
            if live and live.status not in ('blocked', 'unknown') and executable and not script:
                continue
            pane = live.pane_id if live else state['agents'].get(name, {}).get('pane')
            report = detection(project, spec, pane, 'blocked at startup' if live and live.status == 'blocked' else 'agent status unknown' if live and live.status == 'unknown' else '')
            add(f'Detection {name}', False, report['detail'], report['fix'])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        add('Team record', False, str(exc), 'Check .tomville/team.json')
    if settings.source == 'github':
        try:
            run_command(['gh', 'auth', 'status'], project)
            add('GitHub login', True, 'gh authenticated')
        except (OSError, subprocess.SubprocessError) as exc:
            add('GitHub login', False, str(exc), 'gh auth login')
        try:
            args = ['gh', 'label', 'list', '--limit', '1000', '--json', 'name']
            if settings.repo:
                args += ['--repo', settings.repo]
            labels = {label['name'] for label in json.loads(run_command(args, project))}
            needed = {'status:todo', 'status:doing', 'status:review'} | {f'agent:{name}' for name in expected}
            missing = sorted(needed - labels)
            add('Board labels', not missing, ', '.join(missing) if missing else 'ready', 'tmv setup (create board labels)')
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            add('Board labels', False, str(exc), 'Check gh login and the board repository')
    reader = EventReader(project, settings)
    reader.update_board()
    add('Board', reader.offline_since is None, f'{len(reader.cards)} cards' if reader.offline_since is None else 'unavailable', 'Check board source, repository or TASKS.md')
    from tomville.core.telegram import health
    telegram_ok, detail = health(settings)
    add('Telegram', telegram_ok, detail, 'Check the bot log; restart tmv telegram run' if 'last successful poll' in detail else 'tmv telegram setup')
    add('GitHub watch', True, f'{"enabled" if settings.watch else "off (opt-in)"}; interval {settings.check_seconds:g} seconds ([board] check_seconds; tmv watch works manually)' if settings.source == 'github' else 'not active (board is not GitHub)')
    checks += profile_checks(settings)
    checks.append(category_check(settings))
    from tomville.core import ignore
    checks.append(ignore.check(project))
    from tomville.core.roles import pending_check
    roles_check = pending_check(project)
    if roles_check:
        checks.append(roles_check)
    from tomville.core.worktrees import external_check, merged_check
    checks.append(external_check(project))
    checks.append(merged_check(project, settings))
    add('Settings', True, str(config_path(config)))
    return {'checks': checks, 'problems': sum(not c['ok'] and c['required'] for c in checks), 'warnings': sum(not c['ok'] and not c['required'] for c in checks)}
