"""Command line entry point. Core command modules stay independent of Textual."""
from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from time import sleep as _sleep

from tomville import __version__
from tomville.core.board.base import BoardUnavailable
from tomville.core.events import EventReader
from tomville.core.settings import OfficeSettings, config_path, load_settings, read_toml, write_config_value


def common_options(parser: argparse.ArgumentParser) -> None:
    # Suppressed defaults let options appear before or after any subcommand.
    parser.add_argument('-C', '--project', type=Path, default=argparse.SUPPRESS, metavar='DIR')
    parser.add_argument('--config', type=Path, default=argparse.SUPPRESS, help='settings TOML file')
    parser.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='machine-readable output')
    parser.add_argument('--no-color', action='store_true', default=argparse.SUPPRESS, help='disable colors (also NO_COLOR)')
    verbosity = parser.add_mutually_exclusive_group()
    verbosity.add_argument('-q', '--quiet', action='store_true', default=argparse.SUPPRESS)
    verbosity.add_argument('-v', '--verbose', action='store_true', default=argparse.SUPPRESS)
    parser.add_argument('--lead', default=argparse.SUPPRESS, metavar='AGENT', help='who sits at the front desk (default: claude)')
    parser.add_argument('--fps', type=int, choices=(5, 10, 15, 30), default=argparse.SUPPRESS)
    parser.add_argument('--style', choices=('emoji', 'ascii', 'blocks'), default=argparse.SUPPRESS)
    parser.add_argument('--theme', choices=('night', 'game-boy', 'green-screen'), default=argparse.SUPPRESS)
    parser.add_argument('--pet', action='append', default=argparse.SUPPRESS, metavar='AGENT=PET')
    parser.add_argument('--board', default=argparse.SUPPRESS, help='github, tasks-md, or Markdown file path')
    parser.add_argument('--board-check', type=float, default=argparse.SUPPRESS, metavar='SEC', help='GitHub interval (minimum 10)')
    parser.add_argument('--poll', type=float, default=argparse.SUPPRESS, metavar='SEC')
    parser.add_argument('--layout', choices=('auto', 'landscape', 'portrait'), default=argparse.SUPPRESS)
    parser.add_argument('--ui', choices=('classic', 'workspace'), default=argparse.SUPPRESS,
                        help='office UI for this run: classic (default) or workspace; '
                             'press u in the office to switch live and remember the choice')
    parser.add_argument('--team', choices=('lead', 'pipeline'), default=argparse.SUPPRESS)
    parser.add_argument('--demo', action='store_true', default=argparse.SUPPRESS, help='fake agents and tasks, no network or herdr')
    parser.add_argument('--still', action='store_true', default=argparse.SUPPRESS, help='jump directly to target positions')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='tomville', description='A retro game view of your agent team, built on top of herdr.')
    parser.add_argument('-V', '--version', action='version', version=f'tomville {__version__}')
    common_options(parser)
    commands = parser.add_subparsers(dest='command')
    team_group = commands.add_parser('team', help='manage this project’s team')
    common_options(team_group)
    team_commands = team_group.add_subparsers(dest='team_command', required=True)
    team_delete = team_commands.add_parser('delete', help='human-only removal of this ville; notes stay')
    common_options(team_delete)
    team_delete.add_argument('--yes', action='store_true', help='does not skip the terminal or typed-name confirmation')
    team_delete.add_argument('--delete-labels', action='store_true', help='also delete agent:* labels; keep status labels')
    remove = commands.add_parser('remove', help='remove a job-free agent from a lead team')
    common_options(remove)
    remove.add_argument('name')
    remove.add_argument('--yes', action='store_true', help='confirm removal without skipping job checks')
    remove.add_argument('--delete-label', action='store_true', help='also delete the GitHub agent label')
    agent = commands.add_parser('agent', help='add or list configured team agents')
    common_options(agent)
    agent_commands = agent.add_subparsers(dest='agent_command', required=True)
    agent_list = agent_commands.add_parser('list', help='list configured agents and their status')
    common_options(agent_list)
    agent_add = agent_commands.add_parser('add', help='add an agent to a lead team', conflict_handler='resolve')
    common_options(agent_add)
    agent_add.add_argument('name', nargs='?')
    agent_add.add_argument('--kind')
    agent_add.add_argument('--model')
    agent_add.add_argument('--place', choices=('worktree', 'pane'))
    agent_add.add_argument('--role', choices=('worker', 'secretary'))
    agent_add.add_argument('--pet', dest='agent_pet')
    agent_add.add_argument('--color')
    agent_add.add_argument('--yes', action='store_true', help='use defaults for unanswered questions')
    agent_add.add_argument('--no-start', action='store_true', help='save the agent without offering startup')
    role = commands.add_parser('role', help='give an agent the lead, worker or secretary role (the lead role: Tom only)')
    common_options(role)
    role.add_argument('name', help='the agent in this ville')
    role.add_argument('role', choices=('lead', 'worker', 'secretary'))
    role.add_argument('--yes', action='store_true', help="skip the confirmation (the checks still run)")
    role.add_argument('--email', help="the secretary's email, when the ville has none")
    role.add_argument('--no-restart', action='store_true', help="don't offer to restart the agents concerned")
    status = commands.add_parser('status', help='print the team and board')
    common_options(status)
    status.add_argument('--watch', nargs='?', const=1, type=float, metavar='SEC')
    status.add_argument('--agent', metavar='NAME')
    watch = commands.add_parser('watch', help='wait for a GitHub issue or PR change, then exit')
    common_options(watch)
    watch.add_argument('--limit', type=int, default=1000, help='maximum issue/PR history per list; fail visibly if reached')
    doctor = commands.add_parser('doctor', help='check setup and print fixes')
    common_options(doctor)
    clis = commands.add_parser('clis', help='show the CLI profiles shipped with Tomville (read-only)')
    common_options(clis)
    cli_commands = clis.add_subparsers(dest='clis_command')
    cli_show = cli_commands.add_parser('show', help='show a merged built-in profile and its sources')
    common_options(cli_show)
    cli_show.add_argument('kind')
    timeline = commands.add_parser('timeline', help='export retained events as Markdown history')
    common_options(timeline)
    history_commands = timeline.add_subparsers(dest='timeline_command', required=True)
    export = history_commands.add_parser('export', help='backfill generated notes/timeline history without duplicates')
    common_options(export)
    config = commands.add_parser('config', help='read and write user settings')
    common_options(config)
    config_commands = config.add_subparsers(dest='config_command', required=True)
    for name in ('path', 'show', 'get', 'set'):
        sub = config_commands.add_parser(name)
        common_options(sub)
        if name in ('get', 'set'):
            sub.add_argument('key')
        if name == 'set':
            sub.add_argument('value')
    send = commands.add_parser('send', help='prompt another agent and log who sent it')
    common_options(send)
    send.add_argument('agent', help='herdr name of the agent to prompt')
    send.add_argument('text', nargs='+', help='the prompt')
    send.add_argument('--wait', action='store_true', help='wait until the agent settles (passed to herdr)')
    send.add_argument('--timeout', type=int, metavar='MS', help='give up after MS milliseconds (passed to herdr)')
    telegram = commands.add_parser('telegram', help='optional phone chat for this ville')
    common_options(telegram)
    telegram.add_argument('telegram_command', choices=('setup', 'run', 'status', 'pause', 'resume', 'off'))
    reply = commands.add_parser('reply', help='reply with Telegram HTML or a formatted PR diff')
    common_options(reply)
    reply_source = reply.add_mutually_exclusive_group(required=True)
    reply_source.add_argument('text', nargs='?', help='HTML: b, i, code or pre/code with class=language-X')
    reply_source.add_argument('--diff', type=positive_issue, metavar='PR', help='send a GitHub PR diff with per-file headers')
    reply_source.add_argument('--diff-file', type=Path, metavar='FILE', help='send a saved git diff')
    hook = commands.add_parser('hook', help=argparse.SUPPRESS)
    hook.add_argument('name', choices=('claude-pre-tool-use', 'permission-request', 'permission-denied', 'ask-user-question', 'stop', 'probe-record'))
    hook.add_argument('--probe-project', type=Path)
    hook.add_argument('--kind')
    hook.add_argument('--run')
    hook.add_argument('--feature')
    hook.add_argument('--probe-marker')
    new = commands.add_parser('new', help='create a new ville for this project')
    common_options(new)
    new.add_argument('name', nargs='?', help='name of the ville')
    new.add_argument('--yes', action='store_true', help='accept the defaults, no questions')
    new.add_argument('--claude-settings', type=Path, metavar='FILE', help='Claude Code settings.json for the hook (default: ~/.claude/settings.json)')
    new.add_argument('--no-gitignore', action='store_true', help="don't add the Tomville block to .gitignore")
    new.add_argument('--not-git', action='store_true', help='create the ville even though the folder is not a git repository')
    setup = commands.add_parser('setup', help='redo emoji test, CLI questions, labels, agent rules or the Claude hook')
    common_options(setup)
    setup.add_argument('--yes', action='store_true', help='redo labels, rules and hook without asking; skip the emoji test unless --style is given')
    setup.add_argument('--claude-settings', type=Path, metavar='FILE', help='Claude Code settings.json for the hook (default: ~/.claude/settings.json)')
    setup.add_argument('--no-gitignore', action='store_true', help="don't add or refresh the Tomville block in .gitignore")
    setup.add_argument('setup_part', nargs='?', choices=('launcher', 'cli', 'probe'),
                       help='launcher KIND: install a launcher; cli AGENT: redo CLI questions; probe KIND: record-only hook check')
    setup.add_argument('kind', nargs='?')
    up = commands.add_parser('up', help='start the team and office in herdr')
    common_options(up)
    down = commands.add_parser('down', help='close the whole team, then herdr if nothing else runs in it')
    common_options(down)
    stop = down.add_mutually_exclusive_group()
    stop.add_argument('name', nargs='?', help='stop only this agent')
    stop.add_argument('--office', action='store_true', help='close only the office tab; agents keep working')
    stop.add_argument('--agents', action='store_true', help='the default: the whole team (kept for scripts)')
    down.add_argument('--yes', action='store_true', help="don't ask; required without a terminal")
    down.add_argument('--force', action='store_true', help='also stop agents that are working or waiting for an answer')
    task = commands.add_parser('task', help='manage GitHub task cards')
    common_options(task)
    tasks = task.add_subparsers(dest='task_command', required=True)
    new = tasks.add_parser('new')
    common_options(new)
    new.add_argument('title')
    new.add_argument('--body', default='')
    new.add_argument('--agent')
    take = tasks.add_parser('take')
    common_options(take)
    take.add_argument('number', type=positive_issue)
    take.add_argument('--agent')
    move = tasks.add_parser('move')
    common_options(move)
    move.add_argument('number', type=positive_issue)
    move.add_argument('column', choices=('todo', 'doing', 'review', 'done'))
    listing = tasks.add_parser('list')
    common_options(listing)
    listing.add_argument('--agent')
    listing.add_argument('--status', choices=('todo', 'doing', 'review', 'done'))
    doc = commands.add_parser('doc', help='shared Markdown docs; with no subcommand, in a terminal, opens the Docs app')
    common_options(doc)
    doc.set_defaults(doc_parser=doc)
    docs = doc.add_subparsers(dest='doc_command')
    doc_list = docs.add_parser('list', help='list docs with title, last editor and last change (default: notes/)')
    common_options(doc_list)
    doc_list.add_argument('dir', nargs='?', default='notes', metavar='DIR')
    doc_search = docs.add_parser('search', help='find text in doc titles and content (case-insensitive)')
    common_options(doc_search)
    doc_search.add_argument('text', metavar='TEXT')
    doc_search.add_argument('dir', nargs='?', default='notes', metavar='DIR')
    doc_move = docs.add_parser('move', help='move or rename a doc, keeping its history')
    common_options(doc_move)
    doc_move.add_argument('path')
    doc_move.add_argument('new_path', metavar='NEW_PATH')
    doc_delete = docs.add_parser('delete', help='delete a doc recoverably; restore with doc revert PATH TAG')
    common_options(doc_delete)
    doc_delete.add_argument('path')
    doc_read = docs.add_parser('read', help='print a doc and its version tag')
    common_options(doc_read)
    doc_read.add_argument('path')
    doc_read.add_argument('--section', help='heading path like "Setup > Linux"')
    doc_new = docs.add_parser('new', help='create a doc from a small template')
    common_options(doc_new)
    doc_new.add_argument('path')
    doc_new.add_argument('--title', required=True)
    doc_edit = docs.add_parser('edit', help='edit a doc (or one section) with the new text on stdin; merges concurrent edits')
    common_options(doc_edit)
    doc_edit.add_argument('path')
    doc_edit.add_argument('--section', help='heading path like "Setup > Linux"')
    doc_edit.add_argument('--base', required=True, metavar='TAG', help='the version tag `doc read` printed')
    how = doc_edit.add_mutually_exclusive_group()
    how.add_argument('--replace', action='store_true', help='replace the section (with its heading line) or whole file (default)')
    how.add_argument('--append', action='store_true', help='add the text at the end of the section or file')
    doc_edit.add_argument('--merge', action='store_true', help='on overlapping changes, write conflict markers instead of refusing')
    doc_resolve = docs.add_parser('resolve', help='clear the conflicted mark once no conflict markers are left')
    common_options(doc_resolve)
    doc_resolve.add_argument('path')
    doc_log = docs.add_parser('log', help='who changed what, newest last')
    common_options(doc_log)
    doc_log.add_argument('path')
    doc_log.add_argument('-n', type=int, default=20, metavar='N', help='show the last N changes (default 20; 0 = all)')
    doc_diff = docs.add_parser('diff', help='unified diff from a stored version to the file now')
    common_options(doc_diff)
    doc_diff.add_argument('path')
    doc_diff.add_argument('--since', metavar='TAG', help='default: the version before the latest change')
    doc_revert = docs.add_parser('revert', help='restore an old version as a new, logged edit')
    common_options(doc_revert)
    doc_revert.add_argument('path')
    doc_revert.add_argument('tag', metavar='TAG')
    doc_revert.add_argument('--base', metavar='TAG', help='the version you last read (default: the file now)')
    doc_revert.add_argument('--merge', action='store_true', help='on overlapping changes, write conflict markers instead of refusing')
    doc_drafts = docs.add_parser('drafts', help='list open Project-doc drafts for the lead')
    common_options(doc_drafts)
    doc_draft = docs.add_parser('draft', help='save, inspect, drop or apply a Project-doc draft')
    common_options(doc_draft)
    draft_commands = doc_draft.add_subparsers(dest='draft_command', required=True)
    draft_save = draft_commands.add_parser('save', help='save new text from stdin without changing the Project doc')
    common_options(draft_save)
    draft_save.add_argument('path')
    draft_save.add_argument('--base', required=True, metavar='TAG', help='the version tag from doc read')
    draft_show = draft_commands.add_parser('show', help='show the diff against the saved base')
    common_options(draft_show)
    draft_show.add_argument('id', metavar='ID')
    draft_drop = draft_commands.add_parser('drop', help='remove an open draft')
    common_options(draft_drop)
    draft_drop.add_argument('id', metavar='ID')
    draft_apply = draft_commands.add_parser('apply', help='merge a draft into this branch checkout; refuses main')
    common_options(draft_apply)
    draft_apply.add_argument('id', metavar='ID')
    for writer in (draft_save, draft_apply):
        writer.add_argument('--as', dest='as_name', metavar='NAME', help='writer when no herdr pane tells (default: tom)')
    for writer in (doc_new, doc_edit, doc_resolve, doc_revert, doc_move, doc_delete):
        writer.add_argument('--as', dest='as_name', metavar='NAME', help='who is writing when no herdr pane tells (default: tom)')
    worktree_group = commands.add_parser('worktree', help='inspect or prune merged git worktrees')
    common_options(worktree_group)
    worktree_commands = worktree_group.add_subparsers(dest='worktree_command', required=True)
    worktree_prune = worktree_commands.add_parser('prune', help='list merged worktrees and ask before removing safe extra ones')
    common_options(worktree_prune)
    worktree_prune.add_argument('--dry-run', action='store_true', help='list merged worktrees without removing anything')
    worktree_prune.add_argument('--yes', action='store_true', help='remove every safe extra merged worktree without asking')
    return parser


def positive_issue(value):
    try:
        number = int(value.removeprefix('#'))
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('issue number must be a positive integer')


def output(value, args, text=None):
    if args.json:
        print(json.dumps(value, ensure_ascii=False), flush=True)
    elif not args.quiet:
        print(text if text is not None else value, flush=True)


def doc_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core import docs, drafts

    from tomville.core.tasks import agent_from_pane

    roots, keep = settings.docs_roots, settings.docs_keep
    if args.doc_command is None:  # the Docs app
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            args.doc_parser.error('the following arguments are required: doc_command')  # as before the app
        from tomville.tui.docs_app import DocsApp
        DocsApp(project, roots, keep, who=agent_from_pane() or 'tom', lead=settings.lead or 'claude').run()
        return 0
    who = agent_from_pane() or getattr(args, 'as_name', None) or 'tom'
    try:
        if args.doc_command == 'list':
            root, state = docs.locate(project, args.dir)
            rows = docs.list_docs(root, roots, args.dir, state, keep)
            lines = [f"{r['path']}  {r['title']}  ({r['editor'] or '-'}, {r['changed']})  {r['version']}" + ('  CONFLICTED' if r['conflicted'] else '') for r in rows]
            output(rows, args, '\n'.join(lines) or f'no docs in {args.dir}')
        elif args.doc_command == 'drafts':
            rows = drafts.list_drafts(project, roots)
            output(rows, args, '\n'.join(f"{r['id']}  {r['path']}  ({r['who']}, {r['time']})" for r in rows) or 'no open drafts')
        elif args.doc_command == 'draft':
            if args.draft_command == 'save':
                result = drafts.save_draft(project, roots, args.path, args.base, sys.stdin.read(), who,
                                           lead=settings.lead or 'claude')
                output(result, args, f"saved draft {result['id']} for {result['path']}; the lead will apply it on a branch for a PR")
            elif args.draft_command == 'show':
                result = drafts.show_draft(project, roots, args.id)
                output(result, args, result['diff'].rstrip('\n') or 'no difference from base')
            elif args.draft_command == 'drop':
                result = drafts.drop_draft(project, roots, args.id)
                output(result, args, f"dropped draft {result['id']} for {result['path']}")
            else:
                result = drafts.apply_draft(project, roots, args.id, who=who, keep=keep)
                output(result, args, f"applied draft {result['id']} to {result['path']} (version {result['version']}); open a PR, then drop the draft after it is handled")
        elif args.doc_command == 'search':
            root, _ = docs.locate(project, args.dir)
            rows = docs.search_docs(root, roots, args.text, args.dir)
            output(rows, args, '\n'.join(f"{r['path']}:{r['line']}  {r['section'] or '-'}  {r['text']}" for r in rows) or 'no matches')
        elif args.doc_command == 'move':
            root, state = docs.locate(project, args.path)
            new_root, _ = docs.locate(project, args.new_path)
            result = docs.move_doc(root, roots, args.path, args.new_path, new_root=new_root, state_root=state, who=who, keep=keep)
            output(result, args, f"moved {result['from_path']} to {result['path']} (version {result['version']})")
        elif args.doc_command == 'delete':
            root, state = docs.locate(project, args.path)
            result = docs.delete_doc(root, roots, args.path, state_root=state, who=who, keep=keep)
            output(result, args, f"deleted {result['path']}; restore with `tmv doc revert {result['path']} {result['version']}`")
        elif args.doc_command == 'read':
            root, state = docs.locate(project, args.path)
            result = docs.read_doc(root, roots, args.path, args.section, state, keep)
            note = '\nCONFLICTED: fix the markers, then `tmv doc resolve`' if result['conflicted'] else ''
            output(result, args, f"{result['text'].rstrip()}\n\nversion: {result['version']}{note}")
        elif args.doc_command == 'new':
            root, state = docs.locate(project, args.path)
            result = docs.new_doc(root, roots, args.path, args.title, state, who, keep)
            output(result, args, f"created {result['path']} (version {result['version']})")
        elif args.doc_command == 'edit':
            root, state = docs.locate(project, args.path)
            result = docs.edit_doc(root, roots, args.path, args.base, sys.stdin.read(), section=args.section,
                                   mode='append' if args.append else 'replace', merge=args.merge, state_root=state, who=who, keep=keep)
            text = f"{'merged and ' if result['merged'] else ''}written {result['path']} (version {result['version']})"
            if result['conflicted']:
                text = f"{result['path']}: {result['conflicts']} conflict(s) written with markers; fix them, then `tmv doc resolve {result['path']}` (version {result['version']})"
            elif not result['written']:
                text = f"{result['path']} already has this content (version {result['version']})"
            output(result, args, text)
        elif args.doc_command == 'log':
            root, state = docs.locate(project, args.path)
            rows = docs.log_doc(root, roots, args.path, state, args.n, keep)
            output(rows, args, '\n'.join(
                f"{r['time']}  {r['who']}  {r['op']}" + (f" \"{r['section']}\"" if r.get('section') else '')
                + f"  {r['before'] or '-'} → {r['after']}" + ('  CONFLICTED' if r.get('conflicted') else '') for r in rows) or 'no history yet')
        elif args.doc_command == 'diff':
            root, state = docs.locate(project, args.path)
            result = docs.diff_doc(root, roots, args.path, args.since, state, keep)
            output(result, args, result['diff'].rstrip('\n') or 'no difference')
        elif args.doc_command == 'revert':
            root, state = docs.locate(project, args.path)
            result = docs.revert_doc(root, roots, args.path, args.tag, base_tag=args.base, merge=args.merge, state_root=state, who=who, keep=keep)
            text = (f"{result['path']}: {result['conflicts']} conflict(s) written with markers; fix them, then `tmv doc resolve {result['path']}`" if result['conflicted']
                    else f"reverted {result['path']} to {args.tag} (version {result['version']})" if result['written']
                    else f"{result['path']} is already at {args.tag}")
            output(result, args, text)
        else:
            root, state = docs.locate(project, args.path)
            result = docs.resolve_doc_conflicts(root, roots, args.path, state, who, keep)
            output(result, args, f"resolved {result['path']} (version {result['version']})")
    except docs.DocConflict as exc:
        if args.json:
            output({'error': str(exc), 'conflict': True, 'version': exc.version, 'diff': exc.diff}, args)
        else:
            print(f'tomville: {exc}\n{exc.diff}', file=sys.stderr)
        return 3
    except docs.DocError as exc:
        raise ValueError(str(exc)) from exc
    return 0



def clis_command(args: argparse.Namespace) -> int:
    from tomville.core import cli_info

    if args.clis_command == 'show':
        detail = cli_info.describe(args.kind)
        output(detail, args, cli_info.format_profile(detail))
    else:
        rows = cli_info.list_profiles()
        output(rows, args, cli_info.format_table(rows))
    return 0

def config_command(args: argparse.Namespace) -> int:
    path = config_path(args.config)
    watch_root = None
    if getattr(args, 'key', None) == 'board.watch' and args.config is None:
        from tomville.core.messages import repo_root
        from tomville.core.ville import has_ville, ville_path
        root = repo_root(args.project.expanduser().resolve())
        if has_ville(root):
            path, watch_root = ville_path(root), root
    if args.config_command == 'path':
        output(str(path), args)
    elif args.config_command == 'show':
        data = read_toml(path)
        output(data, args, path.read_text() if path.exists() else '')
    elif args.config_command == 'set':
        value = write_config_value(path, args.key, args.value)
        if watch_root is not None:
            from tomville.core.ville import install_rules
            install_rules(watch_root, load_settings(watch_root))
        note = ' (the office switches at its next start)' if args.key == 'ui' else ''
        output({'key': args.key, 'value': value}, args, f'{args.key} = {value}{note}')
    else:
        data = read_toml(path)
        try:
            for part in args.key.split('.'):
                data = data[part]
        except (KeyError, TypeError):
            raise ValueError(f'setting not found in {path}: {args.key}') from None
        output(data, args)
    return 0


def status_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core.status import snapshot, format_status

    if args.watch is not None and not 0 < args.watch < float('inf'):
        raise ValueError('--watch interval must be positive and finite')
    reader = EventReader(project, settings)
    while True:
        data = snapshot(reader, project, settings, args.agent)
        output(data, args, format_status(data, settings))
        if args.watch is None:
            return int(bool(data['errors']))
        _sleep(args.watch)


def task_command(args, project, settings):
    from tomville.core.tasks import Tasks

    if args.task_command == 'list':
        reader = EventReader(project, settings)
        if settings.demo:
            from tomville.core.status import demo_data
            reader.cards = {c.id: c for c in demo_data()[1]}
        else:
            reader.update_board()
        if reader.offline_since:
            raise OSError('board unavailable')
        from dataclasses import asdict
        cards = [asdict(c) for c in reader.cards.values() if (not args.agent or c.agent == args.agent) and (not args.status or c.column == args.status)]
        output(cards, args, '\n'.join(f"{c['id']} {c['column']} {c['title']}" + (f" ({c['agent']})" if c['agent'] else '') for c in cards))
        return 0
    tasks = Tasks(project, settings)
    if args.task_command == 'new':
        result = tasks.new(args.title, args.body, args.agent)
    elif args.task_command == 'take':
        result = tasks.move(args.number, 'doing', args.agent or tasks.current_agent())
    else:
        result = tasks.move(args.number, args.column)
    output({'result': result}, args, result)
    return 0


def prompt(question, default):
    return input(f'{question} [{default}]: ').strip() or default


def confirm(question):
    return prompt(question + ' (yes/no)', 'yes').lower().startswith('y')


def telegram_setup(project, args):
    """Run `tmv telegram setup` for the new ville; a failure leaves the ville without Telegram."""
    command = [sys.executable, '-m', 'tomville.cli', '-C', str(project), 'telegram', 'setup']
    if args.config:
        command[4:4] = ['--config', str(args.config)]
    try:
        failed = subprocess.run(command).returncode
    except OSError as exc:
        failed = str(exc)
    if failed:
        print(f'Telegram is not set up ({failed}); run `tmv telegram setup` to try again.')


def gitignore_step(args: argparse.Namespace) -> list[str]:
    """The .gitignore block is added by default (#190): it's safe to run again. --no-gitignore skips it."""
    return [] if getattr(args, 'no_gitignore', False) else ['gitignore']


# Commands that use a ville: refused in the home folder and outside a git repository (#197).
VILLE_COMMANDS = frozenset({None, 'up', 'down', 'status', 'task', 'send', 'watch', 'doc', 'setup', 'new',
                            'timeline', 'telegram', 'reply', 'remove', 'role', 'team', 'worktree'})
HOME_REFUSAL = '~ is your home folder; run tmv inside a project (a git repository)'


def is_git_repo(path: Path) -> bool:
    """Whether `path` is inside a git work tree; True when git itself can't say."""
    try:
        result = subprocess.run(['git', 'rev-parse', '--is-inside-work-tree'], cwd=path, capture_output=True,
                                text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True  # no git to ask: don't stand in the way; tmv doctor reports a missing git
    return result.returncode == 0 and result.stdout.strip() == 'true'


def check_project(command: str | None, project: Path, demo: bool) -> None:
    """Refuse a ville in the home folder or outside a git repository (`tmv new` asks instead)."""
    if command not in VILLE_COMMANDS or (demo and command in (None, 'status')):
        return
    if project == Path.home().expanduser().resolve():
        raise ValueError(HOME_REFUSAL)
    if command != 'new' and not is_git_repo(project):
        raise ValueError(f"{project} isn't a git repository; run `git init` there first, or run tmv inside a project")


def new_command(args: argparse.Namespace, project: Path, *, start: bool = True) -> int:
    from tomville.core import ville

    if ville.has_ville(project):
        raise ValueError('this project already has a ville; run `tmv setup` to redo parts of it')
    if not getattr(args, 'not_git', False) and not is_git_repo(project):
        # --yes doesn't skip this: a ville outside a repository is almost always a mistake (#197)
        anyway = sys.stdin.isatty() and prompt("This folder isn't a git repository. Create the ville anyway? (yes/no)",
                                               'no').lower().startswith('y')
        if not anyway:
            raise ValueError("this folder isn't a git repository; run `git init` first, or `tmv new --not-git`")
    ask = (lambda question, default: default) if args.yes else prompt
    answers = ville.ask_answers(project, args.name, ask)
    print(f'Saved {ville.write_ville(project, answers.data())}')
    if answers.telegram:
        telegram_setup(project, args)
    settings = load_settings(project, config=args.config)
    failed = ville.run_steps(project, settings, gitignore_step(args) + list(ville.STEPS),
                             args.claude_settings or ville.claude_settings_path())
    if answers.agent_specs:
        print('Extra start options for an agent: `tmv setup cli AGENT`.')
    if start and answers.agent_specs and not args.yes and confirm('Start the team now?'):
        return max(int(failed > 0), team_command(args, project, settings, 'up'))
    elif start:
        print('Next: run `tmv up` to start the team (`tmv doctor` lists what is missing), then `tmv` in its own tab.')
    return int(failed > 0)


def setup_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core import ville

    if args.setup_part == 'probe':
        from tomville.core import probe
        if not args.kind:
            raise ValueError('usage: tmv setup probe KIND')
        if not ville.has_ville(project):
            raise ValueError('no ville in this project; run tmv new first')
        probe.require_lead(project, settings)
        if not sys.stdin.isatty():
            raise ValueError('hook probe requires interactive confirmation; --yes cannot bypass it')
        target = args.claude_settings if args.kind == 'claude' else None
        return int(not probe.run(project, settings, args.kind, input, target=target))
    if args.setup_part == 'launcher':
        from tomville.core.team import install_launcher
        if not args.kind:
            raise ValueError('usage: tmv setup launcher KIND')
        output({'result': install_launcher(args.kind, lambda question: args.yes or confirm(question))}, args)
        return 0
    if args.kind and args.setup_part != 'cli':
        raise ValueError('unexpected setup argument')
    if not ville.has_ville(project):
        raise ValueError('no ville in this project; run `tmv new` first')
    if args.setup_part == 'cli':
        if not args.kind:
            raise ValueError('usage: tmv setup cli AGENT (or KIND)')
        spec = settings.agents.get(args.kind)
        kind = spec.kind if spec else args.kind
        print(f'Saved {ville.redo_cli(project, kind, prompt)}: [clis.{kind}]')
        return 0
    updates = {key: getattr(args, key) for key in ('style', 'theme') if hasattr(args, key)}
    if 'style' not in updates and not args.yes and confirm('Redo the emoji test?'):
        updates['style'] = ville.calibrate(prompt)
    if updates:
        print(f'Saved {ville.update_ville(project, updates)}: ' + ', '.join(f'{k} = {v}' for k, v in updates.items()))
    for kind in ville.asked_kinds(settings):
        if not args.yes and confirm(f'Redo the CLI questions for {kind} (start options, model flag)?'):
            print(f'Saved {ville.redo_cli(project, kind, prompt)}: [clis.{kind}]')
    steps = gitignore_step(args) + [step for step in ville.STEPS if args.yes or confirm(f'Redo {step}?')]
    return int(ville.run_steps(project, settings, steps, args.claude_settings or ville.claude_settings_path()) > 0)


def remove_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core.agent_removal import remove

    def confirm(name: str) -> bool:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError('remove requires a terminal for confirmation, or --yes')
        return input(f'Remove {name} from the team? [y/N] ').strip().lower() in ('y', 'yes')

    return remove(project, settings, args.name, yes=args.yes, delete_label=args.delete_label,
                  confirm=confirm, config=args.config)


def agent_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core import agents

    if args.agent_command == 'list':
        rows = agents.list_agents(project, settings)
        columns = ('name', 'kind', 'model', 'role', 'place', 'status')
        text = ' · '.join(columns) + '\n' + '\n'.join(' · '.join(row[key] for key in columns) for row in rows)
        output(rows, args, text.rstrip())
        return 0
    check_project('setup', project, False)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    def ask(question: str, default: str) -> str:
        if not interactive:
            raise ValueError('agent add requires a terminal or --yes for unanswered questions')
        return prompt(question, default)

    options = agents.AddOptions(args.name, args.kind, args.model, args.place, args.role,
                                args.agent_pet, args.color, args.yes, args.no_start)

    def confirm_start(name: str) -> bool:
        return input(f'Start {name} now? [Y/n] ').strip().lower() in ('', 'y', 'yes')

    return agents.add(project, settings, options, ask, interactive=interactive,
                      confirm_start=confirm_start, config=args.config)


def in_terminal() -> bool:
    """A person at a terminal: both stdin and stdout are TTYs."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def role_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core import roles

    settings = load_settings(project, config=args.config)  # the ville's own lead, never a --lead override
    terminal = in_terminal()

    def ask(question: str, default: str) -> str:
        if not terminal:
            raise ValueError("tmv role needs a terminal for this question, or --email / --yes")
        return prompt(question, default)

    def yes_no(question: str) -> bool:
        answer = input(question).strip().lower()
        return answer in ('y', 'yes') or (question.endswith('[Y/n] ') and answer == '')

    options = roles.RoleOptions(args.yes, args.email, args.no_restart)
    return roles.change(project, settings, args.name, args.role, options, terminal=terminal, ask=ask,
                        confirm=yes_no, config=args.config)


def team_command(args: argparse.Namespace, project: Path, settings: OfficeSettings, command: str,
                 *, open_office: bool = True) -> int:
    from tomville.core import team, ville

    if command == 'up' and not ville.has_ville(project):
        args.name, args.yes, args.claude_settings = None, False, None
        if new_command(args, project, start=False):
            return 1
        settings = load_settings(project, config=args.config)
    def show(preview: list[dict[str, object]]) -> None:
        for row in preview:
            if row['agent'] == 'herdr':
                print(f"herdr {row['result']}", file=sys.stderr, flush=True)
            else:
                print(f"{row['agent']} · {row['pane'] or '—'} · {row['result']}", file=sys.stderr, flush=True)

    def approve_shutdown(preview: list[dict[str, object]]) -> bool:
        show(preview)
        if args.yes:
            return True
        if not sys.stdin.isatty():
            raise ValueError('tmv down requires --yes when non-interactive')
        if args.name:
            question = f'Stop {args.name}? [y/N] '
        elif any(row['agent'] == 'herdr' and row['result'] == 'closes' for row in preview):
            question = 'Close the team and herdr? [y/N] '
        else:
            question = 'Close the team? herdr stays open. [y/N] '
        return input(question).strip().lower() in ('y', 'yes')

    if command == 'up':  # every agent is told to read AGENTS.md: make sure it holds the rules
        for notice in ville.hook_notices(settings):
            print(notice, file=sys.stderr, flush=True)
        try:
            changed = ville.install_rules(project, settings)
            if changed and not args.quiet:
                print(f"rules: written to {', '.join(p.name for p in changed)}", file=sys.stderr, flush=True)
        except OSError as exc:
            print(f'rules: FAILED: {exc}', file=sys.stderr, flush=True)
    if command == 'up':
        rows = team.up(project, settings) if open_office else team.up(project, settings, open_office=False)
    else:
        # The whole team is the default since #242 (--agents is its old name). A ville without a
        # lead team keeps the office-only default: there is no team to stop.
        full = args.agents or not (args.name or args.office) and settings.team == 'lead' and bool(settings.agents)
        try:
            rows = team.down(project, args.name, settings=settings, agents=full, confirm=approve_shutdown, force=args.force)
        except team.Refused as exc:
            show(exc.rows)
            print(f'tmv down: {exc}', file=sys.stderr, flush=True)
            return 1

    lines = ['agent · place · pane · result']
    for row in rows:
        lines.append(' · '.join(str(row.get(k) or '—') for k in ('agent', 'place', 'pane', 'result')))
        if row.get('detail'):
            lines.append(row['detail'])
        if row.get('fix'):
            lines.append('Fix: ' + row['fix'])
    output(rows, args, '\n'.join(lines))
    failed = any(row['result'].startswith('FAILED') for row in rows)
    if command == 'down' and any(row['agent'] == 'herdr' and row['result'] == 'closing' for row in rows):
        print('herdr: closing; run tmv to bring the team back', file=sys.stderr, flush=True)
        try:
            team.stop_herdr(project)  # last: this pane closes with herdr
        except team.ERRORS as exc:
            print(f'herdr: FAILED to close: {exc}', file=sys.stderr, flush=True)
            return 1
    return int(failed)


def offer_team_start(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> str:
    """Offer the normal startup path before opening an interactive empty/partial office.

    Inside herdr: start the missing agents with `tmv up`. In a normal terminal: start herdr
    and the team there, then attach (#243). Returns '' (nothing started), 'started' or 'attached'.
    """
    if settings.demo or settings.team != 'lead' or not settings.agents:
        return ''
    from tomville.core import team, ville

    if not ville.has_ville(project):
        return ''
    if os.environ.get('HERDR_ENV') != '1':
        return offer_herdr_start(project, settings)
    if settings.autostart == 'no' or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return ''
    try:
        running = {team.agent_name(agent) for agent in team.herdr(project, 'agent', 'list', timeout=5)['agents']}
    except team.ERRORS:
        return ''  # The office reader presents its usual offline state.
    missing = [name for name in settings.agents if name not in running]
    if not missing:
        return ''
    question = (f"The team isn't running ({', '.join(missing)}). Start it now with tmv up?"
                if len(missing) == len(settings.agents) else f"Start the missing ones ({', '.join(missing)})?")
    if settings.autostart == 'yes' or input(question + ' [Y/n] ').strip().lower() in ('', 'y', 'yes'):
        team_command(args, project, settings, 'up', open_office=False)
        return 'started'
    return ''


def offer_herdr_start(project: Path, settings: OfficeSettings) -> str:
    """Plain `tmv` in a normal terminal: bring herdr and the team back, then attach (#243)."""
    from tomville.core import launch

    if not launch.installed():
        print(f'tomville: {launch.MISSING}', file=sys.stderr)
        return ''  # the offline office, as before #243
    current = launch.plan(project, settings)
    if current.team:
        return ''  # the team runs: today's office in this terminal
    terminal = sys.stdin.isatty() and sys.stdout.isatty()
    if not terminal or settings.autostart == 'no':
        print(f'tomville: the team isn\'t running; {launch.HINT}', file=sys.stderr)
        return ''
    line = launch.last_down(project)
    if line:
        print(line)
    if settings.autostart != 'yes' and input(current.question + ' [Y/n] ').strip().lower() not in ('', 'y', 'yes'):
        return ''
    launch.open_team(project, settings, current, settings.name or project.name)
    print('herdr: attaching…', flush=True)
    launch.attach()
    return 'attached'


def offer_new(args, project, settings):
    """Bare `tomville` in a project with no ville: offer `tmv new`. True if it created one."""
    if settings.demo or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    from tomville.core.ville import has_ville

    if has_ville(project):
        return False
    if not confirm('No ville in this project yet. Create one now with `tmv new`?'):
        return False
    args.name, args.yes, args.claude_settings = None, False, None
    new_command(args, project)
    return True


def dependency_checks():
    """Check imports in the running tool's interpreter, not another install."""
    checks = []
    for module in ('textual', 'tomli_w'):
        try:
            importlib.import_module(module)
        except ImportError as exc:
            checks.append(dict(name=f'Dependency {module}', ok=False,
                               detail=str(exc), required=True,
                               fix='uv tool install --editable . --reinstall'))
        else:
            checks.append(dict(name=f'Dependency {module}', ok=True,
                               detail='installed', required=True, fix=''))
    return checks


def worktree_command(args: argparse.Namespace, project: Path, settings: OfficeSettings) -> int:
    from tomville.core import worktrees

    def confirm(question: str) -> bool:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError('worktree prune requires a terminal for confirmation, or --yes / --dry-run')
        return input(question + ' ').strip().lower() in ('y', 'yes')

    confirm_fn = confirm if (not args.dry_run and not args.yes and sys.stdin.isatty() and sys.stdout.isatty()) else None
    result = worktrees.prune_worktrees(project, settings, dry_run=args.dry_run, yes=args.yes, confirm=confirm_fn)
    rows = result['worktrees']
    if not rows:
        text = 'No merged worktrees.'
    else:
        lines: list[str] = []
        for row in rows:
            pr = f", PR #{row['pr']}" if row.get('pr') is not None else ''
            action = row['action']
            status = 'would remove' if action == 'would_remove' else row['message']
            lines.append(f"{row['path']} (branch {row['branch']}{pr}) — {status}")
        text = '\n'.join(lines)
    output(result, args, text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    for name, default in {'project': Path.cwd(), 'config': None, 'json': False, 'no_color': False, 'quiet': False, 'verbose': False}.items():
        if not hasattr(args, name):
            setattr(args, name, default)
    if args.command == 'hook':
        if args.name == 'probe-record':
            from tomville.core import probe
            if args.probe_project is None or not args.kind or not args.run or not args.feature:
                return 0
            return probe.record(args.probe_project, args.kind, args.run, args.feature, sys.stdin)
        if args.name == 'claude-pre-tool-use':
            from tomville.core.messages import claude_hook
            return claude_hook(kind=args.kind or 'claude')
        from tomville.core.approvals import hook
        return hook(args.name)
    project = args.project.expanduser().resolve()
    try:
        if args.command == 'clis':
            return clis_command(args)
        if args.command == 'config':
            return config_command(args)
        if not project.is_dir():
            raise ValueError(f'project directory does not exist: {project}')
        keys = {'source': 'board', 'check_seconds': 'board_check', 'poll_seconds': 'poll', 'pets': 'pet'}
        settings = load_settings(project, config=args.config, **{key: getattr(args, keys.get(key, key), None) for key in ('source', 'check_seconds', 'poll_seconds', 'pets', 'fps', 'style', 'theme', 'layout', 'ui', 'team', 'lead', 'demo', 'still')})
        if args.verbose:
            print(f'Project: {project} · Settings: {config_path(args.config)}', file=sys.stderr)
        check_project(args.command, project, settings.demo)
        if args.command == 'team':
            if settings.demo:
                raise ValueError('team delete cannot change a demo ville')
            from tomville.core import team_delete
            def confirm_hooks(question: str) -> bool:
                return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')
            return team_delete.delete(project, terminal=sys.stdin.isatty() and sys.stdout.isatty(),
                                      ask_name=input, confirm_hooks=confirm_hooks, config=args.config,
                                      delete_labels=args.delete_labels)
        if args.command == 'remove':
            return remove_command(args, project, settings)
        if args.command == 'agent':
            return agent_command(args, project, settings)
        if args.command == 'role':
            return role_command(args, project, settings)
        if args.command == 'worktree':
            return worktree_command(args, project, settings)
        if args.command == 'watch':
            from tomville.core import watch
            from tomville.core.messages import repo_root
            root = repo_root(project)
            settings = load_settings(root, config=args.config, **{key: getattr(args, keys.get(key, key), None) for key in ('source', 'check_seconds', 'poll_seconds', 'pets', 'fps', 'style', 'theme', 'layout', 'ui', 'team', 'lead', 'demo', 'still')})
            changes = watch.run(root, settings, limit=args.limit)
            output(changes, args, '\n'.join(watch.format_change(change) for change in changes))
            return 0
        if args.command in ('telegram', 'reply'):
            from tomville.core import telegram
            if args.command == 'reply':
                from tomville.core.messages import repo_root
                root = repo_root(project)
                diff_file = args.diff_file.expanduser() if args.diff_file is not None else None
                if diff_file is not None and not diff_file.is_absolute():
                    diff_file = project / diff_file
                telegram.reply(root, load_settings(root, config=args.config), args.text, diff=args.diff, diff_file=diff_file)
                return 0
            action = args.telegram_command
            if action == 'setup':
                telegram.setup(project, settings, prompt)
            elif action == 'run':
                telegram.run(project, settings)
            elif action == 'off':
                telegram.off(project, settings, lambda question: input(question + ' [y/N] ').lower() in ('yes', 'y'))
            elif action in ('pause', 'resume'):
                telegram.change_config(settings, paused=action == 'pause')
                output('Paused' if action == 'pause' else 'Resumed', args)
            else:
                ok, detail = telegram.health(settings)
                output({'ok': ok, 'detail': detail}, args, 'Telegram: ' + detail)
                return int(not ok)
            return 0
        if args.command == 'timeline':
            from tomville.core.timeline import TimelineStore
            store = TimelineStore(project, **settings.timeline)
            added = store.export()
            output({'exported': added, 'directory': str(store.root / 'notes/timeline')}, args,
                   f'Exported {added} event(s) to {store.root / "notes/timeline"}')
            return 0
        if args.command == 'status':
            return status_command(args, project, settings)
        if args.command == 'doctor':
            from tomville.core.doctor import diagnose
            dependencies = dependency_checks()
            result = diagnose(project, settings, args.config)
            result['checks'] = dependencies + result['checks']
            result['problems'] += sum(not check['ok'] for check in dependencies)
            lines = [f'Tomville doctor · v{__version__}']
            for check in result['checks']:
                if args.quiet and check['ok']:
                    continue
                lines.append(f"{'OK' if check['ok'] else 'FAIL' if check['required'] else 'WARN'} {check['name']}: {check['detail']}" + (f" → {check['fix']}" if check['fix'] else ''))
            lines.append(f"{result['problems']} problems · {result['warnings']} warnings")
            output(result, args, '\n'.join(lines))
            return int(result['problems'] > 0)
        if args.command in ('up', 'down'):
            return team_command(args, project, settings, args.command)
        if args.command == 'doc':
            return doc_command(args, project, settings)
        if args.command == 'task':
            return task_command(args, project, settings)
        if args.command == 'new':
            return new_command(args, project)
        if args.command == 'setup':
            return setup_command(args, project, settings)
        if args.command == 'send':
            from tomville.core.messages import repo_root, send
            result = send(repo_root(project), args.agent, ' '.join(args.text), args.wait, args.timeout)
            output({'sent': args.agent, 'herdr': result}, args, f'sent to {args.agent}')
            return 0
        created_ville = False
        if (args.command is None and not settings.demo
                and sys.stdin.isatty() and sys.stdout.isatty()
                and offer_new(args, project, settings)):
            settings = load_settings(project, config=args.config)
            created_ville = True
        started = offer_team_start(args, project, settings) if args.command is None and not created_ville else ''
        if started == 'attached':
            return 0  # herdr replaced this process; only a stubbed exec gets here
        if started:
            settings = load_settings(project, config=args.config, **{key: getattr(args, keys.get(key, key), None) for key in ('source', 'check_seconds', 'poll_seconds', 'pets', 'fps', 'style', 'theme', 'layout', 'ui', 'team', 'lead', 'demo', 'still')})
        from tomville.tui.switch import run_office
        previous_no_color = os.environ.get('NO_COLOR')
        if args.no_color:
            os.environ['NO_COLOR'] = '1'
        try:
            run_office(project, settings, live=not settings.demo, config=args.config)
        finally:
            if previous_no_color is None:
                os.environ.pop('NO_COLOR', None)
            else:
                os.environ['NO_COLOR'] = previous_no_color
        return 0
    except KeyboardInterrupt:
        return 0
    except EOFError:
        print('tomville: cancelled', file=sys.stderr)
        return 1
    except (ValueError, TypeError, KeyError) as exc:
        if args.json:
            output({'error': str(exc)}, args)
            return 2
        parser.error(str(exc))
    except (OSError, subprocess.SubprocessError, BoardUnavailable) as exc:
        if args.json:
            output({'error': str(exc)}, args)
        else:
            print(f'tomville: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
