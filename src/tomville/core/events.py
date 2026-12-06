"""Live data ingestion. Core emits the shared events and never imports the UI."""
import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from tomville.core.board.base import BoardUnavailable
from tomville.core.board.github import GitHubBoard
from tomville.core.board.tasks_md import TasksMarkdownBoard
from tomville.core.models import (
    Agent, AgentAppeared, AgentLeft, AgentStatusChanged, BoardOffline,
    BoardOnline, CardChanged, CardRemoved, DocChanged, Event, MessageSent, Status,
)
from tomville.core import docs
from tomville.core.messages import LogFollower, log_path, repo_root
from tomville.core.settings import ReaderSettings
from tomville.core.herdr_cli import argv


def older(sequence: int | None, than: int | None) -> bool:
    """True when both of herdr's `state_change_seq` numbers are known and the first is older."""
    return sequence is not None and than is not None and sequence < than


def parse_agents(payload):
    agents = []
    for row in payload['result']['agents']:
        row = dict(row)
        row['agent'] = row.get('agent') or (row.get('agent_session') or {}).get('agent')
        agents.append(Agent.from_herdr(row))
    return agents


async def agent_list():
    process = await asyncio.create_subprocess_exec(*argv('agent', 'list'), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 5)
        if process.returncode:
            raise OSError(stderr.decode())
        return parse_agents(json.loads(stdout))
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class EventReader:
    def __init__(self, project, settings=None, board=None):
        self.settings = settings or ReaderSettings()
        self.board = board or (GitHubBoard(project, self.settings.repo) if self.settings.source == 'github' else TasksMarkdownBoard(project / ('TASKS.md' if self.settings.source == 'tasks-md' else self.settings.source)))
        self.agents = {}
        self.cards = {}
        self.offline_since = None
        self.messages = LogFollower(log_path(project))
        self.doc_root = repo_root(project)
        self.doc_offset = 0
        self.board_wake = asyncio.Event()
        # Optional: called as snapshot(agents, cards) once each source has read its
        # first state. That first state is not emitted as events (no "appeared" or
        # "changed" for everything that already existed).
        self.snapshot = None
        self._started = set()

    def _emit(self, source, events, emit):
        """Emit events; the first pass of a source goes to `snapshot` instead."""
        if self.snapshot is None or source in self._started:
            for event in events:
                emit(event)
            return
        self._started.add(source)
        kinds = (AgentAppeared, AgentLeft, AgentStatusChanged) if source == 'agents' else (CardChanged, CardRemoved)
        for event in events:
            if not isinstance(event, kinds):
                emit(event)
        self.snapshot(list(self.agents.values()), list(self.cards.values()))

    def _unique_names(self, agents):
        """One name per pane. herdr shows a new pane before `agent start` names it,
        so it briefly carries its kind as a name (`claude`), which can be another
        agent's name. The pane that had the name keeps it; the newcomer gets
        `claude@<pane>` until its real name arrives."""
        owners = {}
        for agent in sorted(agents, key=lambda a: self.agents.get(a.pane_id, a).name != a.name):
            if agent.name in owners:
                agent = replace(agent, name=f'{agent.name}@{agent.pane_id}')
            owners[agent.name] = agent
        return list(owners.values())

    def update_agents(self, agents: list[Agent]) -> list[Event]:
        current = {a.pane_id: a for a in self._unique_names(agents)}
        events = []
        for pane, agent in list(current.items()):
            old = self.agents.get(pane)
            if old is None:
                events.append(AgentAppeared(agent))
            elif old.name != agent.name or old.kind != agent.kind:
                events.extend([AgentLeft(old.name, old.pane_id), AgentAppeared(agent)])
            elif older(agent.state_change_seq, old.state_change_seq):
                # A snapshot taken before a live event we already applied: keep the newer status.
                current[pane] = replace(agent, status=old.status, state_change_seq=old.state_change_seq)
            elif old.status != agent.status:
                events.append(AgentStatusChanged(agent.name, old.status, agent.status, agent.state_change_seq))
        events.extend(AgentLeft(a.name, a.pane_id) for pane, a in self.agents.items() if pane not in current)
        self.agents = current
        return events

    def status_event(self, data: dict[str, object]) -> AgentStatusChanged | None:
        """Apply one live `pane.agent_status_changed`; the change to show, if any.

        An event that is not newer than what we know (herdr's `state_change_seq`, when both
        are known) is dropped: it was overtaken by a later snapshot and would leave a stale
        status, such as a pet stuck on `blocked`.
        """
        pane = data.get('pane_id')
        agent = self.agents.get(pane) if isinstance(pane, str) else None
        if agent is None:
            return None
        sequence = data.get('state_change_seq')
        sequence = sequence if isinstance(sequence, int) and not isinstance(sequence, bool) else None
        if sequence is not None and agent.state_change_seq is not None and sequence <= agent.state_change_seq:
            return None
        new = Status.from_herdr(data.get('agent_status'))
        # Without herdr's number the order is unknown, so the next snapshot is trusted again.
        self.agents[pane] = replace(agent, status=new, state_change_seq=sequence)
        return AgentStatusChanged(agent.name, agent.status, new, sequence) if new != agent.status else None

    def update_board(self):
        try:
            cards = {c.id: c for c in self.board.fetch()}
        except BoardUnavailable:
            if self.offline_since is None:
                self.offline_since = datetime.now(timezone.utc)
                return [BoardOffline(self.offline_since)]
            return []
        events = [BoardOnline()] if self.offline_since else []
        self.offline_since = None
        events.extend(CardChanged(c, self.cards[c.id].column if c.id in self.cards else None) for c in cards.values() if c != self.cards.get(c.id))
        events.extend(CardRemoved(key) for key in self.cards.keys() - cards.keys())
        self.cards = cards
        return events

    async def _agents(self, emit: Callable[[Event], None]) -> None:
        async def refresh():
            events = []
            try:
                events = self.update_agents(await agent_list())
            finally:
                self._emit('agents', events, emit)

        while True:
            writer = None
            try:
                # Open before the snapshot so events during startup remain buffered.
                path = os.environ.get('HERDR_SOCKET_PATH', str(Path.home() / '.config/herdr/herdr.sock'))
                # In Python 3.11 wait_for can swallow cancellation when its
                # inner task completes concurrently. Keep timeouts in this task
                # so shutting down cannot leave the reader loop alive.
                async with asyncio.timeout(3):
                    reader, writer = await asyncio.open_unix_connection(path)
                await refresh()
                subscriptions = [{'type': name} for name in ('pane.agent_detected', 'pane.closed')]
                subscriptions += [{'type': 'pane.agent_status_changed', 'pane_id': pane} for pane in self.agents]
                writer.write((json.dumps({'id': 'tomville', 'method': 'events.subscribe', 'params': {'subscriptions': subscriptions}}) + '\n').encode())
                await writer.drain()
                async with asyncio.timeout(3):
                    reply = json.loads(await reader.readline())
                if 'error' in reply:
                    raise OSError(str(reply['error']))
                # Reconcile again after subscription to cover the initial snapshot gap.
                await refresh()
                while line := await reader.readline():
                    envelope = json.loads(line)
                    data = envelope.get('data', {})
                    event = envelope.get('event', '')
                    pane = data.get('pane_id')
                    if event in ('pane.agent_status_changed', 'pane_agent_status_changed') and pane in self.agents:
                        if change := self.status_event(data):
                            emit(change)
                    else:
                        previous = set(self.agents)
                        await refresh()
                        # New panes need a new per-pane subscription.
                        if set(self.agents) != previous:
                            break
                else:
                    raise OSError('herdr event stream closed')
            except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError):
                try:
                    await refresh()
                except (OSError, ValueError, KeyError, TypeError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(self.settings.poll_seconds)
            finally:
                if writer:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except OSError:
                        pass

    async def _board(self, emit):
        while True:
            self.board_wake.clear()
            self._emit('board', await asyncio.to_thread(self.update_board), emit)
            interval = self.settings.poll_seconds if self.board.name == 'tasks-md' else self.settings.check_seconds
            try:
                await asyncio.wait_for(self.board_wake.wait(), interval)
            except asyncio.TimeoutError:
                pass

    async def _messages(self, emit):
        # Only messages sent while the office is open; old ones are history.
        self.messages.skip_existing()
        while True:
            try:
                for message in self.messages.read_new():
                    emit(MessageSent(message))
            except OSError:
                pass
            await asyncio.sleep(self.settings.poll_seconds)

    async def _docs(self, emit):
        # Doc changes made while the office is open; the log's history is not replayed.
        self.doc_offset = docs.log_size(self.doc_root)
        while True:
            try:
                entries, self.doc_offset = docs.read_log_since(self.doc_root, self.doc_offset)
                for entry in entries:
                    emit(DocChanged(str(entry['who']), str(entry['path']), str(entry['op']), entry.get('section')))
            except OSError:
                pass
            await asyncio.sleep(self.settings.poll_seconds)

    async def run(self, emit):
        tasks = [asyncio.create_task(self._agents(emit)), asyncio.create_task(self._board(emit)), asyncio.create_task(self._messages(emit)), asyncio.create_task(self._docs(emit))]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
