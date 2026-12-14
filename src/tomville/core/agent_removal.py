"""Checked removal of one configured agent; no UI and no force path."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess

from tomville.core import agents, clis, messages, team, ville
from tomville.core.commands import run_command
from tomville.core.board.base import BoardUnavailable
from tomville.core.board.tasks_md import TasksMarkdownBoard
from tomville.core.settings import OfficeSettings, config_path, merge_settings, read_toml, settings_from_data


@dataclass
class Plan:
    name: str
    data: dict[str, object]
    state: dict[str, object]
    live: dict[str, object] | None
    owned: bool
    worktree: Path | None
    tip: str | None
    repo: str
    jobs: list[str]
    herdr_stopped: bool = False  # herdr's server clearly isn't running: nothing to stop


def configuration(project: Path, config: Path | None = None) -> OfficeSettings:
    """Mutation policy comes from persisted settings, never UI/environment role overrides."""
    data = read_toml(ville.ville_path(project))
    merged = merge_settings(read_toml(config_path(config)), deepcopy(data))
    merged['telegram'] = data.get('telegram', {})
    return settings_from_data(merged)


def matches(agent: dict[str, object], record: dict[str, object], name: str) -> bool:
    session = agent.get('agent_session')
    kind = agent.get('agent') or (session.get('agent') if isinstance(session, dict) else None)
    return (bool(record.get('pane')) and agent.get('pane_id') == record['pane']
            and (not record.get('terminal') or agent.get('terminal_id') == record['terminal'])
            and (not record.get('kind') or kind == record['kind'])
            and (not agent.get('name') or agent['name'] == name))


def record_for(state: dict[str, object], name: str, lead: str | None) -> dict[str, object]:
    record = state.get('agents', {}).get(name, {})
    if name in (lead, state.get('lead_spec')) and state.get('lead_pane'):
        return dict(pane=state['lead_pane'], terminal=state.get('lead_terminal'), kind=state.get('lead_kind'))
    return record


def gh(project: Path, repo: str, *args: str) -> object:
    return json.loads(run_command(['gh', *args, '--repo', repo], project, timeout=10))


def herdr_snapshot(project: Path) -> tuple[list[dict[str, object]], list[dict[str, object]], bool]:
    """herdr's agent and pane lists, and whether its server is down. When `herdr status server`
    clearly says no server runs (after `tmv down`, #242), nothing can be running or busy: both
    lists are empty. Any other herdr error still raises, and removal refuses."""
    try:
        return (team.herdr(project, 'agent', 'list', timeout=5)['agents'],
                team.herdr(project, 'pane', 'list', timeout=5)['panes'], False)
    except (OSError, subprocess.SubprocessError):
        if team.server_stopped(project):
            return [], [], True
        raise


def inspect(project: Path, settings: OfficeSettings, name: str, *, deleting_team: bool = False) -> Plan:
    """All reads and validation happen here; inability to complete a check refuses removal."""
    if not ville.has_ville(project):
        raise ValueError('no ville in this project; run tmv new first')
    if not deleting_team and (settings.team != 'lead' or name in settings.stages):
        raise ValueError('cannot remove a pipeline stage; pipeline setup is tracked in #212')
    if settings.demo:
        raise ValueError('remove cannot change a demo team')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
        raise ValueError('invalid agent name: use letters, digits, - and _')
    if name == settings.lead and not deleting_team:
        raise ValueError(f'{name} is the lead; give the lead role to another agent first')
    if name not in settings.agents:
        raise ValueError(f"{name} isn't in the ville")
    if not deleting_team and name not in read_toml(ville.ville_path(project)).get('agents', {}):
        raise ValueError(f'{name} is inherited from user settings; remove that definition there first')
    try:
        state = team.load_state(project)
        if not isinstance(state, dict) or not isinstance(state.get('agents'), dict) or any(not isinstance(record, dict) for record in state['agents'].values()):
            raise ValueError('invalid team record')
        snapshot, panes, stopped = herdr_snapshot(project)
        if not isinstance(snapshot, list) or not isinstance(panes, list):
            raise ValueError('invalid herdr snapshot')
        caller_pane = os.environ.get('HERDR_PANE_ID')
        caller = next((a for a in snapshot if a['pane_id'] == caller_pane), None)
        lead_records = ([record_for(state, settings.lead, settings.lead), state['agents'].get(settings.lead, {})]
                        if settings.lead else [])
        authority_error = 'only the lead pane or a human may remove an agent; workers and the secretary cannot'
        if deleting_team and caller_pane:
            recorded = [*state['agents'].values(), *lead_records]
            pane = next((p for p in panes if p['pane_id'] == caller_pane), None)
            if (caller is not None or any(r.get('pane') == caller_pane for r in recorded)
                    or (pane and (pane.get('agent') or pane.get('agent_session')))):
                raise ValueError('team delete is human only; run it from a normal terminal, outside every agent pane')
        if caller is not None:
            if not any(matches(caller, record, settings.lead) for record in lead_records):
                raise ValueError(authority_error)
        elif caller_pane:
            recorded_worker = any(who != settings.lead and record.get('pane') == caller_pane
                                  for who, record in state['agents'].items())
            pane = next((p for p in panes if p['pane_id'] == caller_pane), None)
            unidentified_agent = pane and (pane.get('agent') or pane.get('agent_session'))
            if recorded_worker or (unidentified_agent and not any(matches(pane, record, settings.lead) for record in lead_records)):
                raise ValueError(authority_error)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError) as exc:
        raise ValueError(f'cannot check herdr/team ownership; nothing changed: {exc}') from exc
    spec = settings.agents[name]
    record = state['agents'].get(name) or record_for(state, name, settings.lead)
    if name not in state['agents'] and name != settings.lead:
        # A handoff may leave lead_spec pointing at the old lead's configured name.
        occupant = next((a for a in snapshot if a['pane_id'] == record.get('pane')), None)
        if occupant is not None and not matches(occupant, record, name):
            record = {}
    jobs: list[str] = []
    live = None
    owned = name in state['agents']
    worktree = team.worktree_path(project, name)
    tip = None
    branches = {spec.worktree_branch}
    commits: set[str] = set()
    try:
        listing = run_command(['git', 'worktree', 'list', '--porcelain', '-z'], project, timeout=5)
        if worktree.exists():
            records = [dict(field.partition(' ')[::2] for field in block.split('\0') if field)
                       for block in listing.split('\0\0') if block]
            entry = next((r for r in records if 'worktree' in r and Path(r['worktree']).resolve() == worktree.resolve()), None)
            if entry is None or Path(records[0]['worktree']).resolve() == worktree.resolve():
                jobs.append('managed path is not a separate registered worktree')
            if Path.cwd().resolve().is_relative_to(worktree.resolve()):
                jobs.append('worktree is the current folder; run remove from the project folder')
            if run_command(['git', '--no-optional-locks', '-C', str(worktree), 'status', '--porcelain'], project, timeout=5):
                jobs.append(f'uncommitted changes in {worktree}')
            tip = run_command(['git', '-C', str(worktree), 'rev-parse', 'HEAD'], project, timeout=5)
            branch = run_command(['git', '-C', str(worktree), 'branch', '--show-current'], project, timeout=5)
            if branch:
                branches.add(branch)
            history = run_command(['git', '-C', str(worktree), 'reflog', 'show', 'HEAD', '--format=%H%x00%gs'], project, timeout=5)
            for line in history.splitlines():
                oid, _, message = line.partition('\0')
                commits.add(oid)
                match = re.fullmatch(r'checkout: moving from (\S+) to (\S+)', message)
                if match:
                    branches.update(match.groups())
            commits.add(tip)
        refs = run_command(['git', 'for-each-ref', '--format=%(refname)%00%(objectname)', 'refs/heads'], project, timeout=5)
        for line in refs.splitlines():
            ref, _, oid = line.partition('\0')
            if ref.removeprefix('refs/heads/') in branches:
                commits.add(oid)
        if commits:
            # A published tip proves all its ancestors are stored on GitHub too.
            tips = run_command(['git', 'merge-base', '--independent', *sorted(commits)], project, timeout=5)
            commits = set(tips.splitlines())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        commits.clear()
        jobs.append(f'cannot check worktree jobs: {exc}')
    repo = settings.repo
    try:
        if not repo:
            info = json.loads(run_command(['gh', 'repo', 'view', '--json', 'nameWithOwner'], project, timeout=10))
            repo = info['nameWithOwner']
        if not isinstance(repo, str) or not re.fullmatch(r'[^/\s]+/[^/\s]+', repo):
            raise ValueError('cannot identify GitHub repository')
        issues = gh(project, repo, 'issue', 'list', '--state', 'open', '--label', f'agent:{name}', '--limit', '1000', '--json', 'number,title,labels' if deleting_team else 'number,title')
        prs = gh(project, repo, 'pr', 'list', '--state', 'open', '--limit', '1000', '--json', 'number,title,headRefName,labels')
        if not isinstance(issues, list) or not isinstance(prs, list):
            raise ValueError('invalid GitHub job list')
        for issue in issues:
            if deleting_team and not any(label['name'] in ('status:doing', 'status:review') for label in issue['labels']):
                continue
            jobs.append(f"open issue #{issue['number']}: {issue['title']}")
        for pr in prs:
            if pr['headRefName'] in branches or any(label['name'] == f'agent:{name}' for label in pr['labels']):
                jobs.append(f"open PR #{pr['number']} ({pr['headRefName']}): {pr['title']}")
        if len(issues) >= 1000 or len(prs) >= 1000:
            jobs.append('GitHub job list limit reached; cannot prove the list is complete')
        for oid in sorted(commits):
            try:
                commit = json.loads(run_command(['gh', 'api', f'repos/{repo}/commits/{oid}'], project, timeout=10))
                if not isinstance(commit, dict) or commit.get('sha') != oid:
                    raise ValueError('commit identity mismatch')
            except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
                jobs.append(f'worktree/branch commit {oid} is not verified on GitHub (unpublished or unavailable): {exc}')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        jobs.append(f'cannot check GitHub jobs: {exc}')
    if settings.source != 'github':
        try:
            board = TasksMarkdownBoard(project / ('TASKS.md' if settings.source == 'tasks-md' else settings.source))
            jobs.extend(f'open task {card.id}: {card.title}' for card in board.fetch()
                        if card.agent == name and card.column not in (('todo', 'done') if deleting_team else ('done',)))
        except BoardUnavailable as exc:
            jobs.append(f'cannot check local task jobs: {exc}')
    # GitHub checks may take time: decide activity from a fresh herdr snapshot.
    try:
        snapshot, panes, stopped = herdr_snapshot(project)
        live = next((a for a in snapshot if matches(a, record, name)), None)
        recorded_live = next((a for a in snapshot if a['pane_id'] == record.get('pane')), None)
        if recorded_live is not None and live is None:
            jobs.append('cannot verify the recorded agent pane identity')
        # A manually started agent can have no team record; cwd must prove its ville.
        if live is None and not record.get('pane'):
            candidates = [a for a in snapshot if team.agent_name(a) == name and a.get('cwd')
                          and Path(a['cwd']).resolve().is_relative_to(project.resolve())]
            if len(candidates) > 1:
                jobs.append('cannot identify a unique agent pane for this ville')
            elif candidates:
                live = candidates[0]
        if live is not None:
            status = live.get('agent_status', 'unknown')
            if status in ('working', 'blocked'):
                jobs.append(f'herdr reports {status}')
            elif status not in ('idle', 'done'):
                jobs.append(f'herdr status {status}: cannot establish no jobs')
        owned = name in state['agents']
        if owned and not record.get('pane'):
            jobs.append('cannot verify an incomplete owned pane record')
        if owned:
            pane = next((p for p in panes if p['pane_id'] == record.get('pane')), None)
            if live and pane is None:
                jobs.append('agent pane missing from herdr pane snapshot')
            if pane and (not record.get('terminal') or pane.get('terminal_id') != record['terminal']):
                jobs.append('cannot verify the recorded pane terminal')
            if pane and live is None and (pane.get('agent') or pane.get('agent_session')):
                jobs.append('pane has an unidentified agent')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        jobs.append(f'cannot check current herdr jobs: {exc}')
    data = deepcopy(read_toml(ville.ville_path(project)))
    data.get('agents', {}).pop(name, None)
    data.get('pets', {}).pop(name, None)
    if 'telegram' in data and 'from' in data['telegram']:
        data['telegram']['from'] = [who for who in data['telegram']['from'] if who != name]
    if not deleting_team:
        settings_from_data(data)
    return Plan(name, data, state, live, owned, worktree if worktree.exists() else None, tip, repo, jobs, stopped)


def refuse_jobs(plan: Plan) -> None:
    if plan.jobs:
        raise ValueError(f'cannot remove {plan.name}; jobs or incomplete checks:\n' + '\n'.join(f'- {job}' for job in plan.jobs))


def remove(project: Path, settings: OfficeSettings, name: str, *, yes: bool = False, delete_label: bool = False,
           confirm: Callable[[str], bool] | None = None, config: Path | None = None,
           say: Callable[[str], None] = print) -> int:
    if settings.demo:
        raise ValueError('remove cannot change a demo team')
    settings = configuration(project, config)
    plan = inspect(project, settings, name)
    refuse_jobs(plan)
    stop = 'stop its owned agent/pane' if plan.owned else 'keep the pre-existing agent/pane'
    checkout = f'remove worktree {plan.worktree}' if plan.worktree else 'no worktree removal'
    say(f'Remove {name}: {stop}; {checkout}; update settings and rules; keep branches, hooks and notes.')
    say('label: will delete' if delete_label else 'label: kept for issue history')
    if not yes and (confirm is None or not confirm(name)):
        say('remove: cancelled')
        return 0
    # A human may take time to answer: repeat every check before the first mutation.
    settings = configuration(project, config)
    plan = inspect(project, settings, name)
    refuse_jobs(plan)
    if plan.owned:
        record = plan.state['agents'][name]
        pane = record.get('pane')
        if plan.live:
            kind = plan.live.get('agent') or record.get('kind') or settings.agents[name].kind
            profile = clis.load(kind if isinstance(kind, str) else settings.agents[name].kind)
            if profile.quit_command:
                team.herdr(project, 'agent', 'prompt', pane, profile.quit_command)
            else:
                team.herdr(project, 'agent', 'send-keys', pane, 'ctrl+c')
            team.wait_shell(project, pane, settings.start_timeout)
        panes = herdr_snapshot(project)[1]
        current = next((p for p in panes if p['pane_id'] == pane), None)
        if current:
            if not record.get('terminal') or current.get('terminal_id') != record['terminal']:
                raise ValueError('pane terminal changed; removal stopped before settings/worktree changes')
            team.herdr(project, 'pane', 'close', pane)
        say('agent: stopped' if plan.live else 'agent: not running (herdr is not running)' if plan.herdr_stopped
            else 'agent: not running (owned pane cleaned up)')
    else:
        say('agent: not owned; any pre-existing process/pane is kept')
    if plan.worktree:
        tip = run_command(['git', '-C', str(plan.worktree), 'rev-parse', 'HEAD'], project, timeout=5)
        if tip != plan.tip:
            raise ValueError('worktree tip changed; worktree and settings kept')
        run_command(['git', 'worktree', 'remove', str(plan.worktree)], project, timeout=10)
        say(f'worktree: removed {plan.worktree} (branches kept)')
    else:
        say('worktree: none')
    ville.write_ville(project, plan.data)
    say(f'ville: removed {name}')
    state = team.load_state(project)
    removed = state.get('agents', {}).pop(name, {})
    if state.get('lead_spec') == name:
        state['lead_spec'] = settings.lead
    removed_pane = removed.get('pane') or (plan.live.get('pane_id') if plan.live else None)
    if removed_pane and state.get('lead_pane') == removed_pane:
        for key in ('lead_pane', 'lead_terminal', 'lead_kind', 'lead_session_id'):
            state.pop(key, None)
    team.save_state(project, state)
    say('record: removed agent entry')
    updated = configuration(project, config)
    changed = ville.install_rules(project, updated)
    say('rules: ' + (', '.join(path.name for path in changed) if changed else 'already current'))
    failed = 0
    if delete_label:
        try:
            run_command(['gh', 'label', 'delete', f'agent:{name}', '--yes', '--repo', plan.repo], project, timeout=10)
            say(f'label: deleted agent:{name}')
        except (OSError, subprocess.SubprocessError) as exc:
            say(f'label: FAILED: {exc}')
            failed += 1
    lead = agents.running(project, updated).get(updated.lead) if os.environ.get('HERDR_ENV') == '1' else None
    if lead and lead['pane_id'] != os.environ.get('HERDR_PANE_ID'):
        try:
            messages.send(project, updated.lead, f'{name} left the team.', target=lead['pane_id'], process_timeout=10)
            say(f'lead: notified {updated.lead}')
        except team.ERRORS as exc:
            say(f'lead: FAILED: {exc}')
            failed += 1
    else:
        say('lead: not notified (caller is lead, outside herdr, or no verified running lead)')
    return int(bool(failed))
