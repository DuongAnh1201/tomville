"""Temporary record-only hooks. No CLI is verified or answered by a probe."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import shlex
from typing import TextIO

from tomville.core import clis, team
from tomville.core.settings import OfficeSettings

DIRECTORY = Path('.tomville/probe')
MARKER = 'tomville-probe-record-only'
TRUST = ('Codex users: review and trust the temporary record-only commands in /hooks; '
         'enable hooks if needed, then restart the target session. The restored original '
         'entries have their original hashes. No config.toml or trust state is changed by Tomville.')


def folder(project: Path, kind: str) -> Path:
    if not clis.KIND.fullmatch(kind) or kind == clis.DEFAULT:
        raise ValueError('invalid probe kind; use a built-in CLI kind')
    return project / DIRECTORY / kind


def write_private(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + '.tmp-' + secrets.token_hex(6))
    try:
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def is_probe(hook: dict[str, object]) -> bool:
    command = hook.get('command')
    return isinstance(command, str) and MARKER in command


def cleanup(target: Path, project: Path | None = None) -> bool:
    """Recover our backup when available; otherwise strip all marked record-only commands."""
    if not target.exists():
        return False
    data = json.loads(target.read_text())
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError(f'{target} does not look like hook settings')
    found = False
    for event, entries in data.get('hooks', {}).items():
        kept = []
        for entry in entries:
            hooks = entry.get('hooks', [])
            clean = [hook for hook in hooks if not is_probe(hook)]
            if clean != hooks:
                found = True
                if clean:
                    kept.append(dict(entry, hooks=clean))
            else:
                kept.append(entry)
        data['hooks'][event] = kept
    if not found:
        return False
    if project is not None:
        for state_file in (project / DIRECTORY).glob('*/state.json'):
            state = json.loads(state_file.read_text())
            if state.get('active') and state.get('target') == str(target.resolve()):
                restore(state_file.parent)
                return True
    write_private(target, (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode())
    return True



def cleanup_pending(project: Path, say: Callable[[str], None]) -> None:
    """Recover probe files even when their kind is no longer configured in the team."""
    for state_file in (project / DIRECTORY).glob('*/state.json'):
        state = json.loads(state_file.read_text())
        if state.get('active'):
            target = Path(state['target'])
            if cleanup(target, project):
                say(f'Removed leftover record-only probe hooks in {target}.')

def restore(directory: Path) -> None:
    """Use the exact pre-probe bytes, restoring original command hashes too."""
    state_file = directory / 'state.json'
    state = json.loads(state_file.read_text())
    target = Path(state['target'])
    if state['existed']:
        write_private(target, (directory / 'hooks.backup.json').read_bytes())
    else:
        target.unlink(missing_ok=True)
    state['active'] = False
    write_private(state_file, json.dumps(state).encode())


def install(project: Path, profile: clis.CliProfile, target: Path) -> tuple[Path, str]:
    """Back up before replacing only Tomville's handlers; leave user/herdr hooks alone."""
    from tomville.core.ville import TOMVILLE_HOOKS

    directory = folder(project, profile.kind)
    run = secrets.token_hex(12)
    existed = target.exists()
    original = target.read_bytes() if existed else b'{}\n'
    data = json.loads(original)
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError(f'{target} does not look like hook settings')
    data = deepcopy(data)
    markers = [definition[0] for definition in TOMVILLE_HOOKS.values()]
    for event, entries in data.get('hooks', {}).items():
        kept = []
        for entry in entries:
            hooks = entry.get('hooks', [])
            clean = [h for h in hooks if not any(m in h.get('command', '') for m in markers)]
            if clean:
                kept.append(dict(entry, hooks=clean))
        data['hooks'][event] = kept
    for feature, event in profile.events.items():
        command = shlex.join(['tmv', 'hook', 'probe-record', '--probe-project', str(project.resolve()),
                              '--kind', profile.kind, '--run', run, '--feature', feature,
                              '--probe-marker', MARKER])
        entry = {'hooks': [{'type': 'command', 'command': command, 'timeout': 10}]}
        if event.matcher is not None:
            entry['matcher'] = event.matcher
        data.setdefault('hooks', {}).setdefault(event.event, []).append(entry)
    # Both files land before any temporary handler can run. Keep the backup for audit/recovery.
    write_private(directory / 'hooks.backup.json', original)
    state = {'active': True, 'run': run, 'target': str(target.resolve()), 'existed': existed}
    write_private(directory / 'state.json', json.dumps(state).encode())
    try:
        write_private(target, (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode())
    except BaseException:
        restore(directory)
        raise
    return directory, run


def record(project: Path, kind: str, run: str, feature: str, stream: TextIO) -> int:
    """Always silent and record-only, including on malformed payloads or stale commands."""
    try:
        directory = folder(project, kind)
        state = json.loads((directory / 'state.json').read_text())
        if not state.get('active') or state.get('run') != run or feature not in clis.load(kind).events:
            return 0
        raw = stream.read(1048577)
        envelope = {'feature': feature, 'pane': os.environ.get('HERDR_PANE_ID'),
                    'payload': raw, 'run': run}
        name = f'record-{run}-{secrets.token_hex(12)}.json'
        write_private(directory / name, json.dumps(envelope, ensure_ascii=False).encode())
    except (OSError, ValueError, TypeError):
        pass
    return 0


def check_record(profile: clis.CliProfile, recording: dict[str, object], project: Path,
                 expected_pane: str) -> list[str]:
    """Decode the declared dialect and return every failed check, not an approval decision."""
    problems = []
    if profile.answer_format != 'claude-json':
        return [f'unknown answer format: {profile.answer_format}']
    try:
        payload = json.loads(recording['payload'])
    except (ValueError, TypeError, KeyError):
        return ['payload does not decode as claude-json']
    if not isinstance(payload, dict):
        return ['payload does not decode as a claude-json object']
    feature = recording.get('feature')
    event = profile.events.get(feature)
    if event is None or payload.get('hook_event_name') != event.event:
        problems.append('payload event does not match the profile')
    if not isinstance(payload.get('session_id'), str) or not payload['session_id'].strip():
        problems.append('missing session_id')
    if not expected_pane or recording.get('pane') != expected_pane:
        problems.append(f'pane mismatch: hook {recording.get("pane")!r}, agent {expected_pane!r}')
    cwd = payload.get('cwd')
    if (not isinstance(cwd, str) or not Path(cwd).is_absolute()
            or not Path(cwd).resolve().is_relative_to(project.resolve())):
        problems.append('cwd is outside the project or missing')
    if feature == 'permission-request' and (not isinstance(payload.get('tool_name'), str)
                                             or not payload.get('tool_name') or 'tool_input' not in payload):
        problems.append('permission payload needs tool_name and tool_input')
    if payload.get('agent_id'):
        problems.append('payload belongs to a subagent')
    return problems


def report(directory: Path, run: str, profile: clis.CliProfile, project: Path,
           expected_pane: str) -> dict[str, object]:
    checks = []
    saw_permission = False
    for path in sorted(directory.glob(f'record-{run}-*.json')):
        try:
            recording = json.loads(path.read_text())
            failures = check_record(profile, recording, project, expected_pane)
            saw_permission |= recording.get('feature') == 'permission-request'
        except (OSError, ValueError, TypeError, KeyError) as exc:
            failures = [f'unreadable recording: {type(exc).__name__}']
        checks.append({'file': path.name, 'ok': not failures, 'failures': failures})
    if not saw_permission:
        checks.append({'file': None, 'ok': False, 'failures': ['no PermissionRequest recording; hooks may not have run']})
    result = {'kind': profile.kind, 'run': run, 'ok': all(c['ok'] for c in checks), 'checks': checks,
              'note': 'Profile verification unchanged. ' + TRUST}
    write_private(directory / 'report.json', (json.dumps(result, indent=2) + '\n').encode())
    return result


def require_lead(project: Path, settings: OfficeSettings) -> None:
    pane = os.environ.get('HERDR_PANE_ID')
    state = team.load_state(project)
    if (os.environ.get('HERDR_ENV') != '1' or not pane or settings.team != 'lead'
            or pane != state.get('lead_pane')):
        raise ValueError('hook probe is lead-only, inside the recorded herdr lead pane; run tmv up first')


def run(project: Path, settings: OfficeSettings, kind: str, ask: Callable[[str], str],
        say: Callable[[str], None] = print, target: Path | None = None) -> bool:
    """Interactive lead workflow. herdr reads occur only after explicit confirmation."""
    folder(project, kind)
    require_lead(project, settings)
    profile = clis.load(kind)
    if not profile.hooks_file or not profile.events or 'permission-request' not in profile.events:
        raise ValueError(f'{kind}: no built-in permission hook contract to probe')
    target = target or profile.hooks_path()
    assert target is not None
    if ask(f'Temporarily replace Tomville handlers in {target} with record-only hooks? [y/N] ').lower() not in ('y', 'yes'):
        say('Probe cancelled; no hooks changed.')
        return False
    cleanup_pending(project, say)
    if cleanup(target, project):
        say(f'Removed leftover record-only probe hooks in {target}.')
    directory, token = install(project, profile, target)
    try:
        say(f'Record-only hooks installed; backup: {directory / "hooks.backup.json"}. No answers are emitted.')
        say(TRUST)
        say('Start or restart the target agent in this project (tmv up uses Codex --no-daemon). '
            'Ask for one harmless command that needs permission; answer it in that pane. '
            'Do not approve a real operation just for this check. Other user hooks remain installed.')
        name = ask('After answering in the pane, enter the target herdr agent name: ').strip()
        agents = team.herdr(project, 'agent', 'list').get('agents', [])
        matches = [a for a in agents if team.agent_name(a) == name and
                   (a.get('agent') or a.get('agent_session', {}).get('agent')) == kind]
        if len(matches) != 1 or not isinstance(matches[0].get('pane_id'), str):
            raise ValueError(f'cannot identify one live {kind} agent named {name!r}')
        result = report(directory, token, profile, project, matches[0]['pane_id'])
        for check in result['checks']:
            say(('PASS' if check['ok'] else 'FAIL') + ': ' + str(check['file'] or 'permission hook')
                + (': ' + '; '.join(check['failures']) if check['failures'] else ''))
        say(f'{"PASS" if result["ok"] else "FAIL"}: {kind}; report: {directory / "report.json"}')
        return bool(result['ok'])
    finally:
        restore(directory)
        say('Original hooks restored exactly. Profile verification unchanged. ' + TRUST)
