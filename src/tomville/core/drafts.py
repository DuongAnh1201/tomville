"""Project-doc edits queued for the lead's branch and PR; never writes the source doc on save."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import difflib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import TypedDict

from tomville.core import docs, messages
from tomville.core.models import Message

FOLDER = Path('.tomville/doc-drafts')
ID = re.compile(r'[0-9a-f]{16}')


class Draft(TypedDict):
    id: str
    path: str
    base_tag: str
    base_text: str
    text: str
    who: str
    time: str


def _folder(state: Path) -> Path:
    folder = state / FOLDER
    if not folder.resolve().is_relative_to(state.resolve()):
        raise docs.DocError('doc-drafts folder points outside the project')
    return folder


def _file(state: Path, draft_id: str) -> Path:
    if not ID.fullmatch(draft_id):
        raise docs.DocError(f'bad draft ID {draft_id!r}: use `tmv doc drafts`')
    path = _folder(state) / f'{draft_id}.json'
    if path.is_symlink():
        raise docs.DocError(f'draft {draft_id}: symlinks are not allowed')
    return path


def _target(project: Path, names: Sequence[str], path: str) -> tuple[Path, Path, Path, str]:
    root, state = docs.locate(project, path)
    real = docs.resolve_doc(root, names, path, must_exist=False)
    rel = docs.relative(root, real)
    if Path(rel).parts[0] == docs.NOTES:
        raise docs.DocError('Team notes are shared live; use `tmv doc edit` instead of a draft')
    return root, state, real, rel


def _load(project: Path, names: Sequence[str], draft_id: str) -> Draft:
    state = docs.project_root(project)
    path = _file(state, draft_id)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise docs.DocError(f'no draft {draft_id}; use `tmv doc drafts`') from exc
    except (ValueError, UnicodeError) as exc:
        raise docs.DocError(f'draft {draft_id}: invalid draft file') from exc
    fields = Draft.__annotations__
    if (not isinstance(data, dict) or any(not isinstance(data.get(key), str) for key in fields)
            or data['id'] != draft_id or docs._key(data['path']) != draft_id
            or docs.version_tag(data['base_text']) != data['base_tag']):
        raise docs.DocError(f'draft {draft_id}: invalid draft file')
    _, _, _, rel = _target(project, names, data['path'])
    if rel != data['path']:
        raise docs.DocError(f'draft {draft_id}: doc path changed; save a new draft')
    return Draft(**{key: data[key] for key in fields})


def save_draft(project: Path, names: Sequence[str], path: str, base_tag: str, text: str,
               who: str = 'tom', *, lead: str = 'claude') -> Draft:
    """Save/update the one open draft for a Project doc. Its read base is kept inside the draft."""
    _, state, real, rel = _target(project, names, path)
    if not real.is_file():
        raise docs.DocError(f'{path}: no such doc; drafts edit existing Project docs')
    base = docs.load_object(state, base_tag)
    draft_id = docs._key(rel)
    with docs._Lock(state, f'draft:{draft_id}'):
        target = _file(state, draft_id)
        entry = Draft(id=draft_id, path=rel, base_tag=base_tag, base_text=base, text=text, who=who,
                      time=datetime.now(timezone.utc).isoformat(timespec='microseconds'))
        target.parent.mkdir(parents=True, exist_ok=True)
        docs.write_atomic(target, json.dumps(entry, ensure_ascii=False) + '\n')
        # A separate journal keeps draft text out of live document history/observation.
        event = dict(id=draft_id, path=rel, who=who, time=entry['time'], action='save', kind='draft')
        fd = os.open(target.parent / 'events.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8'))
        finally:
            os.close(fd)
        messages.append(state, Message(datetime.now(timezone.utc), who, lead,
                                       change_line(event), 'doc-draft'))
    return entry


def list_drafts(project: Path, names: Sequence[str]) -> list[dict[str, str]]:
    """Open drafts shared by all the project's checkouts, without their full texts."""
    folder = _folder(docs.project_root(project))
    rows = []
    for path in sorted(folder.glob('*.json')):
        if ID.fullmatch(path.stem):
            entry = _load(project, names, path.stem)
            rows.append({key: entry[key] for key in ('id', 'path', 'base_tag', 'who', 'time')})
    return rows


def show_draft(project: Path, names: Sequence[str], draft_id: str) -> dict[str, str]:
    """The saved text and its diff against the exact base, independent of later doc edits."""
    entry = _load(project, names, draft_id)
    diff = ''.join(difflib.unified_diff(entry['base_text'].splitlines(keepends=True),
                                       entry['text'].splitlines(keepends=True),
                                       f"{entry['path']} @{entry['base_tag']}", f"{entry['path']} (draft)"))
    return dict(entry, diff=diff)


def drop_draft(project: Path, names: Sequence[str], draft_id: str) -> dict[str, str | bool]:
    state = docs.project_root(project)
    with docs._Lock(state, f'draft:{draft_id}'):
        entry = _load(project, names, draft_id)
        _file(state, draft_id).unlink()
    return dict(id=draft_id, path=entry['path'], dropped=True)


def apply_draft(project: Path, names: Sequence[str], draft_id: str, *, who: str = 'tom',
                keep: int = docs.DEFAULT_KEEP) -> dict[str, str | bool | int]:
    """Apply through edit_doc's merge checks on a branch. Keep the draft until the PR is handled."""
    state = docs.project_root(project)
    with docs._Lock(state, f'draft:{draft_id}'):
        entry = _load(project, names, draft_id)
        root, _, _, _ = _target(project, names, entry['path'])
        branch = subprocess.run(['git', 'symbolic-ref', '--quiet', '--short', 'HEAD'], cwd=root,
                                capture_output=True, text=True, timeout=5)
        if branch.returncode or not branch.stdout.strip() or branch.stdout.strip() == 'main':
            raise docs.DocError('draft apply requires a branch checkout other than main; create a branch for the PR first')
        result = docs.edit_doc(root, names, entry['path'], entry['base_tag'], entry['text'],
                               state_root=state, who=who, keep=keep, exact=True, draft_id=draft_id, base_text=entry['base_text'])
    return dict(result, id=draft_id)


def log_size(state: Path) -> int:
    try:
        return (_folder(state) / 'events.jsonl').stat().st_size
    except FileNotFoundError:
        return 0


def read_log_since(state: Path, offset: int) -> tuple[list[dict[str, str]], int]:
    """Complete save events after a byte offset; torn final lines wait for the next scan."""
    path = _folder(state) / 'events.jsonl'
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return [], 0
    if size < offset:
        offset = 0
    with path.open('rb') as stream:
        stream.seek(offset)
        data = stream.read()
    end = data.rfind(b'\n') + 1
    found = []
    for line in data[:end].decode('utf-8', 'replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (isinstance(event, dict) and event.get('kind') == 'draft' and event.get('action') == 'save'
                and all(isinstance(event.get(key), str) for key in ('path', 'who', 'id', 'time'))):
            found.append(event)
    return found, offset + end


def change_line(entry: Mapping[str, object]) -> str:
    return docs._plain(f"Draft {entry['path']} saved by {entry['who']}")
