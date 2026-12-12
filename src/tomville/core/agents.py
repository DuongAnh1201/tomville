"""Add and inspect configured agents; startup and messaging remain explicit steps."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path
import re
from collections.abc import Callable

from tomville.core import messages, team, ville
from tomville.core.colors import agent_color_map, normalize_agent_color
from tomville.core.settings import OfficeSettings, load_settings, read_toml, settings_from_data
from tomville.core.sprites import available_pets


@dataclass
class AddOptions:
    name: str | None = None
    kind: str | None = None
    model: str | None = None
    place: str | None = None
    role: str | None = None
    pet: str | None = None
    color: str | None = None
    yes: bool = False
    no_start: bool = False


def running(project: Path, settings: OfficeSettings) -> dict[str, dict[str, object]]:
    """Only agents in this ville's recorded panes; global names are not ownership."""
    try:
        state = team.load_state(project)
        if not isinstance(state, dict) or not isinstance(state.get('agents', {}), dict):
            return {}
        live = team.herdr(project, 'agent', 'list', timeout=5)['agents']
        owned: dict[str, dict[str, object]] = {}
        records = state.get('agents', {})
        for name in settings.agents:
            record = records.get(name, {})
            if name == settings.lead and state.get('lead_pane'):
                record = dict(pane=state['lead_pane'], terminal=state.get('lead_terminal'), kind=state.get('lead_kind'))
            if not isinstance(record, dict) or not record.get('pane'):
                continue
            for agent in live:
                if not isinstance(agent, dict) or agent.get('pane_id') != record['pane']:
                    continue
                if record.get('terminal') and agent.get('terminal_id') != record['terminal']:
                    continue
                if agent.get('name') and agent['name'] != name:
                    continue
                kind = agent.get('agent') or (agent.get('agent_session') or {}).get('agent')
                if record.get('kind') and kind != record['kind']:
                    continue
                owned[name] = agent
                break
        return owned
    except team.ERRORS:
        return {}  # Missing, unreadable or stale ownership never falls back to names.


def list_agents(project: Path, settings: OfficeSettings) -> list[dict[str, str]]:
    if not ville.has_ville(project):
        raise ValueError('no ville in this project; run tmv new first')
    statuses = {name: str(agent.get('agent_status') or 'unknown') for name, agent in running(project, settings).items()}
    return [dict(name=name, kind=spec.kind, model=spec.model or 'CLI default',
                 role='lead' if name == settings.lead else spec.role or 'worker',
                 place=spec.place, status=statuses.get(name, 'unknown')) for name, spec in settings.agents.items()]


def add(project: Path, settings: OfficeSettings, options: AddOptions, ask: ville.Ask, *,
        interactive: bool = False, confirm_start: Callable[[str], bool] | None = None,
        config: Path | None = None, say: Callable[[str], None] = print) -> int:
    """Validate, save, refresh setup, then optionally start and notify the running lead."""
    if not ville.has_ville(project):
        raise ValueError('no ville in this project; run tmv new first')
    if settings.team != 'lead':
        raise ValueError('agent add supports lead teams only; pipeline setup is tracked in #212')
    if settings.demo:
        raise ValueError('agent add cannot change a demo team')
    occupied = set(settings.agents) | set(settings.stages) | {settings.lead}
    default_name = 'worker'
    while default_name in occupied:
        default_name += '2'

    def question(text: str, default: str) -> str:
        return default if options.yes else ask(text, default)

    name = options.name if options.name is not None else question('Name of the new agent', default_name).strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
        raise ValueError('agent name must contain only letters, digits, - and _')
    if name in occupied:
        raise ValueError(f'agent name {name} is already in the team (agent, lead or stage)')
    if options.role == 'secretary' and any(spec.role == 'secretary' for spec in settings.agents.values()):
        raise ValueError('the team already has a secretary')
    kind = options.kind if options.kind is not None else ville._kind(question, name, 'claude' if options.role == 'secretary' else 'codex')
    if not ville.ANY_KIND.fullmatch(kind):
        raise ValueError('kind must be a lowercase word such as claude or codex')
    model = options.model if options.model is not None else ville._model(question, name, ville.SECRETARY_MODEL if options.role == 'secretary' and kind == 'claude' else '')
    place = options.place or ville._choice(question, f'Where does {name} work (worktree, pane)', 'worktree', ('worktree', 'pane'))
    if place not in ('worktree', 'pane'):
        raise ValueError('agent add place must be worktree or pane')
    role = options.role or ville._choice(question, f'Role for {name} (worker, secretary)', 'worker', ('worker', 'secretary'))
    if role not in ('worker', 'secretary'):
        raise ValueError('role must be worker or secretary')
    if role == 'secretary' and any(spec.role == 'secretary' for spec in settings.agents.values()):
        raise ValueError('the team already has a secretary')
    email = question('Email address for the secretary', ville.git_email(project)).strip() if role == 'secretary' else ''
    pets = tuple(available_pets())
    pet = options.pet if options.pet is not None else ville._choice(question, f'Pet for {name} ({", ".join(pets)})', ville.default_pet(len(settings.agents)), pets)
    if pet not in pets:
        raise ValueError(f'pet must be one of {", ".join(pets)}')
    default_color = agent_color_map([*settings.agents, name], settings.pet_colors)[name]
    color = normalize_agent_color(options.color if options.color is not None else question(f'Colour for {name} (#RRGGBB)', default_color))
    answers = ville.Answers(name=settings.name, clis=deepcopy(settings.clis))
    ville._cli(question, answers, kind, model)
    data = deepcopy(read_toml(ville.ville_path(project)))
    data.setdefault('agents', {})[name] = dict(kind=kind, model=model, place=place, **({'role': role} if role == 'secretary' else {}), **({'email': email} if email else {}))
    data.setdefault('pets', {})[name] = dict(data.get('pets', {}).get(name, {}), sprite=pet, color=color)
    if kind in answers.clis and kind not in settings.clis:
        data.setdefault('clis', {})[kind] = answers.clis[kind]
    settings_from_data(data)  # All validation precedes every file, label and hook write.
    path = ville.write_ville(project, data)
    say(f'ville: added {name} in {path}')
    updated = load_settings(project, config=config)
    steps = ['labels', 'rules']
    if kind not in {spec.kind for spec in settings.agents.values()}:
        steps.append('hook')
    failed = ville.run_steps(project, updated, steps, ville.claude_settings_path(), say)
    if interactive and os.environ.get('HERDR_ENV') == '1' and not options.no_start:
        if options.yes or (confirm_start is not None and confirm_start(name)):
            rows = team.up(project, updated, open_office=False, only=name)
            for row in rows:
                say(f"start: {row['agent']} · {row['result']}")
                failed += str(row['result']).startswith('FAILED')
    lead = running(project, updated).get(updated.lead) if os.environ.get('HERDR_ENV') == '1' else None
    if lead is None:
        say('lead: not notified (no running lead for this ville)')
    elif lead['pane_id'] == os.environ.get('HERDR_PANE_ID'):
        say("lead: not notified (caller is this ville's lead)")
    else:
        text = f'New agent {name} ({kind}, {role}) joined the team; see the Team table in AGENTS.md.'
        try:
            messages.send(project, updated.lead, text, target=lead['pane_id'], process_timeout=10)
            say(f'lead: notified {updated.lead}')
        except team.ERRORS as exc:
            say(f'lead: FAILED to notify {updated.lead}: {exc}')
            failed += 1
    return int(bool(failed))
