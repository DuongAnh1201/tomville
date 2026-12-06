"""Read-only descriptions of the CLI profiles shipped in the installed package."""
from __future__ import annotations

from dataclasses import asdict
from importlib.resources import files
import json
import shlex
import textwrap
import tomllib

from tomville.core import clis


def describe(kind: str) -> dict[str, object]:
    """Inspect built-ins only: no ville overrides, hook-file reads, or configuration writes."""
    if not clis.KIND.fullmatch(kind):
        raise ValueError('invalid CLI kind; expected [a-z][a-z0-9-]* (for example codex)')
    folder = files('tomville') / 'clis'
    default_file = folder / 'default.toml'
    own_file = folder / f'{kind}.toml'
    has_file = kind != clis.DEFAULT and own_file.is_file()
    own = tomllib.loads(own_file.read_text(encoding='utf-8')) if has_file else {}
    profile = clis.load(kind)
    values = asdict(profile)
    sources = {key: own_file.name if key in own else 'default.toml' if key in clis.defaults()
               else 'requested kind' if key == 'kind' else 'built-in fallback' for key in values}
    missing = {}
    for hook, feature in clis.FEATURES.items():
        if hook not in profile.events:
            missing[hook] = profile.missing.get(hook, f'{feature} unavailable')
        elif hook in clis.VERIFIED_HOOKS and not profile.verified:
            missing[hook] = f'{feature} unavailable (hooks not verified; run tmv setup probe {kind})'
    path = profile.hooks_path()
    return {'kind': kind, 'source_file': str(own_file if has_file else default_file),
            'default_file': str(default_file), 'default_only': not has_file,
            'profile': values, 'sources': sources, 'hooks_path': str(path) if path is not None else None,
            'missing_features': missing}


def summary(kind: str) -> dict[str, object]:
    detail = describe(kind)
    profile = detail['profile']
    approvals = 'permission-request' in profile['events'] and profile['verified']
    reason = ('' if approvals else detail['missing_features'].get('permission-request', 'none'))
    if 'permission-request' in profile['events'] and not profile['verified']:
        reason = 'not verified'
    elif detail['default_only']:
        reason = 'none'
    return {'kind': kind, 'approvals': bool(approvals), 'approval_reason': reason,
            'feature_count': len(profile['events']), 'total_features': len(clis.FEATURES),
            'verified': profile['verified'], 'start_args': profile['start_args'],
            'model_flag': profile['model_flag'], 'quit': profile['quit_command'] or 'ctrl+c',
            'source_file': detail['source_file'], 'default_only': detail['default_only']}


def list_profiles() -> list[dict[str, object]]:
    rows = [summary(kind) for kind in clis.known_kinds()]
    rows.append(dict(summary(clis.DEFAULT), kind='other'))
    return rows


def format_table(rows: list[dict[str, object]]) -> str:
    cells = [['kind', 'approvals', 'start options', 'model flag', 'quit']]
    for row in rows:
        approval = (f'✓ ({row["feature_count"]} of {row["total_features"]} features)' if row['approvals']
                    else textwrap.shorten(str(row['approval_reason']), width=36, placeholder='…'))
        cells.append([str(row['kind']), approval, shlex.join(row['start_args']) or '–',
                      str(row['model_flag']) or '–', str(row['quit'])])
    widths = [max(len(row[i]) for row in cells) for i in range(len(cells[0]))]
    return '\n'.join('  '.join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in cells)


def format_profile(detail: dict[str, object]) -> str:
    lines = [str(detail['kind']), f'File: {detail["source_file"]}', f'Defaults: {detail["default_file"]}',
             'Hooks path: ' + (detail['hooks_path'] or 'none'), '', 'Merged profile:']
    for key, value in detail['profile'].items():
        rendered = json.dumps(value, ensure_ascii=False, indent=2).replace('\n', '\n  ')
        lines.append(f'  {key} [{detail["sources"][key]}] = {rendered}')
    lines += ['', 'Missing features:'] + list(detail['missing_features'].values() or ['none'])
    notes = detail['profile']['notes']
    if notes:
        lines += ['', 'Notes:'] + list(notes.values())
    if detail['default_only']:
        lines += ['', 'No CLI file for this kind; default.toml alone is used.']
    return '\n'.join(lines)
