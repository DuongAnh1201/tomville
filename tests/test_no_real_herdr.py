"""Tests run with no herdr (#245): the conftest guards keep every test away from a real herdr."""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import HERDR_VARIABLES, RealHerdrCall
from tomville.core import events, messages, tasks


def test_herdr_pane_variables_are_cleared() -> None:
    # Inside a herdr pane these are set; tests must behave as outside one unless they set them.
    assert not [name for name in HERDR_VARIABLES if name in os.environ]


def test_pane_lookups_do_not_ask_herdr() -> None:
    assert messages.sender_name() is None
    assert tasks.agent_from_pane() is None


def test_a_test_can_still_set_a_pane(monkeypatch: pytest.MonkeyPatch) -> None:
    async def agents() -> list[SimpleNamespace]:
        return [SimpleNamespace(name='codex1', pane_id='w1-p1')]

    monkeypatch.setenv('HERDR_PANE_ID', 'w1-p1')
    monkeypatch.setattr(tasks, 'agent_list', agents)
    assert tasks.agent_from_pane() == 'codex1'


@pytest.mark.parametrize('command', [
    ['herdr', 'agent', 'list'], ['/usr/local/bin/herdr', '--version'],
    'herdr agent list', 'env herdr agent list', 'cd /; herdr agent list', 'true&&herdr agent list'])
def test_starting_herdr_fails_the_test(command: list[str] | str) -> None:
    with pytest.raises(RealHerdrCall):
        subprocess.run(command, shell=isinstance(command, str), capture_output=True)


def test_herdr_as_the_executable_or_with_positional_options_fails_the_test() -> None:
    with pytest.raises(RealHerdrCall):
        subprocess.run(['renamed'], executable='herdr', capture_output=True)
    with pytest.raises(RealHerdrCall):
        # Popen(args, bufsize, executable, stdin, stdout, stderr, preexec_fn, close_fds, shell)
        subprocess.Popen('herdr agent list', -1, None, None, None, None, None, True, True)
    with pytest.raises(RealHerdrCall):
        subprocess.run('agent list', shell=True, executable='herdr', capture_output=True)  # herdr as the shell


def test_starting_herdr_from_asyncio_fails_the_test() -> None:
    with pytest.raises(RealHerdrCall):
        asyncio.run(events.agent_list())


def test_starting_herdr_via_exec_fails_the_test() -> None:
    with pytest.raises(RealHerdrCall):
        os.execvp('herdr', ['herdr', 'attach'])


def test_a_fake_herdr_in_the_test_folder_may_run(tmp_path: Path) -> None:
    fake = tmp_path / 'herdr'
    fake.write_text('#!/bin/sh\necho fake\n')
    fake.chmod(0o755)
    assert subprocess.run([str(fake)], capture_output=True, text=True).stdout == 'fake\n'


def test_other_commands_still_run() -> None:
    assert subprocess.run(['git', '--version'], capture_output=True).returncode == 0
