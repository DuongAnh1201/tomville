"""Snapshot data shared by text and JSON status output."""
import asyncio
from dataclasses import asdict

from tomville.core.events import agent_list
from tomville.core.models import Agent, Card, Column, Status, WorkCategory


def demo_data():
    """A presentation-rich team used by ``tmv --demo``.

    Categories are deliberately explicit so demo mode exercises identity,
    activity, board, and office-routing paths without connecting to a live source.
    """
    agents = [
        Agent('claude', 'claude', Status.WORKING, 'demo:1'),
        Agent('codex1', 'codex', Status.BLOCKED, 'demo:2'),
        Agent('codex2', 'codex', Status.WORKING, 'demo:3'),
    ]
    cards = [
        Card('T1', 'Add login form', Column.DOING, 'codex1', work_category=WorkCategory.DEVELOPMENT),
        Card('T2', 'Review tests', Column.REVIEW, 'claude', work_category=WorkCategory.REVIEW),
        Card('T3', 'Write docs', Column.TODO, 'codex2', work_category=WorkCategory.RESEARCH),
        Card('T4', 'Add retry coverage', Column.TODO, 'codex2', work_category=WorkCategory.TESTING),
        Card('T5', 'Wire session refresh', Column.DOING, 'codex2', work_category=WorkCategory.DEVELOPMENT),
        Card('T6', 'Check keyboard navigation', Column.TODO, 'claude', work_category=WorkCategory.TESTING),
        Card('T7', 'Draft release checklist', Column.DONE, 'claude', work_category=WorkCategory.DOCUMENTATION),
        Card('T8', 'Prepare API migration notes', Column.TODO, 'codex2', work_category=WorkCategory.RESEARCH),
    ]
    return agents, cards


def snapshot(reader, project, settings, agent=None):
    errors = []
    if settings.demo:
        agents, cards = demo_data()
        reader.update_agents(agents)
        reader.cards = {c.id: c for c in cards}
    else:
        try:
            reader.update_agents(asyncio.run(agent_list()))
        except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError) as exc:
            errors.append(f'herdr: {exc}')
        reader.update_board()
        if reader.offline_since:
            errors.append('board unavailable')
    lead = settings.lead or next((a.name for a in reader.agents.values()), None)
    agents = [dict(asdict(a), role='stage' if settings.team == 'pipeline' else 'lead' if a.name == lead else 'worker') for a in reader.agents.values() if agent is None or a.name == agent]
    cards = [asdict(c) for c in reader.cards.values() if agent is None or c.agent == agent]
    return {'project': project.name, 'agents': agents, 'cards': cards, 'columns': {str(column): sum(c['column'] == column for c in cards) for column in Column}, 'offline_since': reader.offline_since.isoformat() if reader.offline_since else None, 'errors': errors}


def format_status(data, settings):
    lines = [f"{data['project']} · {len(data['agents'])} agents · {len(data['cards'])} tasks"]
    roster = data.get('roster', [])
    if not roster:
        for a in data['agents']:
            role = a['role']
            tasks = ' · '.join(f"{c['id']} {c['title']}" for c in data['cards'] if c['agent'] == a['name'] and c['column'] != 'done')
            lines.append(f"  {a['name']}  {role}  {a['status']}  {tasks}".rstrip() + (' ← needs approval' if a['status'] == 'blocked' else ''))
    for agent in roster:
        assignment = ', '.join(agent['assignments']) or 'no active task'
        location = ' · '.join(part for part in (agent.get('branch'), agent.get('worktree')) if part)
        lines.append(f"  {agent['name']}  {agent['availability']}  {agent['status']}  {assignment}" + (f" · {location}" if location else '') + (f" · {agent['detail']}" if agent.get('detail') else ''))
    lines.append(' · '.join(f'{key.title()} {value}' for key, value in data['columns'].items()))
    lines.extend(data['errors'])
    return '\n'.join(lines)
