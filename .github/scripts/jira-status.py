#!/usr/bin/env python3
# Jira（KC）のチケット状態（進行中・完了）を自動で進める
# （.github/workflows/jira-status.yml および auto-merge.yml から）
#   python3 .github/scripts/jira-status.py --self-test
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('followups', os.path.join(HERE, 'followups.py'))
followups = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(followups)

PROJECT = followups.PROJECT
KEY_RE = re.compile(rf'(?<![A-Za-z0-9_-])({PROJECT}-\d+)(?![\w-])')
TARGETS = ('進行中', '完了')
EVENT_TARGET = {'opened': '進行中', 'merged': '完了'}
say = followups.say


def keys_of(*texts: str) -> list[str]:
    return list(dict.fromkeys(k for t in texts for k in KEY_RE.findall(t or '')))


def should_move(target: str, name: str, category: str) -> bool:
    """前にだけ進める（進行中は未着手から、完了は完了以外から）"""
    if name == target or category == 'done':
        return False
    if target == '進行中':
        return category == 'new'
    return target == '完了'


def move(jira, key: str, target: str, dry: bool = False) -> str:
    issue = jira.call('GET', f'/rest/api/3/issue/{key}?fields=status', soft=True)
    if '_error' in issue:
        raise SystemExit(f'{key} を読めませんでした: {issue["_error"][:300]}')
    status = (issue.get('fields') or {}).get('status') or {}
    name, category = status.get('name', ''), (status.get('statusCategory') or {}).get('key', '')
    if not should_move(target, name, category):
        return f'- {key}: 「{name}」のまま（「{target}」へは進めない）'
    ts = jira.call('GET', f'/rest/api/3/issue/{key}/transitions').get('transitions', [])
    t = next((x for x in ts if (x.get('to') or {}).get('name') == target), None)
    if not t:
        raise SystemExit(f'{key}: 「{name}」から「{target}」へのトランジションがありません')
    if dry:
        return f'- {key}: 「{name}」→「{target}」にできる（DRY_RUN）'
    jira.call('POST', f'/rest/api/3/issue/{key}/transitions', {'transition': {'id': t['id']}})
    return f'- {key}: 「{name}」→「{target}」'


def self_test() -> None:
    cases = [
        ('題名とブランチからキー（重複除去）', keys_of(f'{PROJECT}-12 {PROJECT}-3 x', f'{PROJECT}-12-branch'), [f'{PROJECT}-12', f'{PROJECT}-3']),
        ('他スペースのキーは読まない', keys_of('SCRUM-1 x', 'UHDG-2-y'), []),
        ('未着手 → 進行中', should_move('進行中', '未着手', 'new'), True),
        ('進行中 → 進行中は何もしない', should_move('進行中', '進行中', 'indeterminate'), False),
        ('完了 → 進行中には戻さない', should_move('進行中', '完了', 'done'), False),
        ('進行中 → 完了', should_move('完了', '進行中', 'indeterminate'), True),
        ('未着手 → 完了', should_move('完了', '未着手', 'new'), True),
        ('完了 → 完了は何もしない', should_move('完了', '完了', 'done'), False),
    ]
    failed = [name for name, got, want in cases if got != want]
    for name in failed:
        print('NG', name)
    print(f'jira-status の確かめ: {len(cases) - len(failed)}/{len(cases)} 通過')
    sys.exit(1 if failed else 0)


def main() -> None:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if sys.argv[1:] == ['--self-test']:
        self_test()
    event = os.environ.get('JIRA_EVENT', '').strip()
    if event:
        target = EVENT_TARGET.get(event)
        if not target:
            raise SystemExit(f'JIRA_EVENT は {"・".join(EVENT_TARGET)} のどれか（{event}）')
        title, branch = os.environ.get('PR_TITLE', ''), os.environ.get('PR_BRANCH', '')
        number = os.environ.get('PR_NUMBER', '').strip()
        if not title and number:
            out = subprocess.run(
                ['gh', 'pr', 'view', number, '--json', 'title,headRefName'],
                check=True,
                capture_output=True,
                text=True,
                encoding='utf-8',
            ).stdout
            pr = json.loads(out)
            title, branch = pr.get('title', ''), pr.get('headRefName', '')
        keys = keys_of(title, branch)
    else:
        target = os.environ.get('JIRA_STATUS', '').strip()
        if target not in TARGETS:
            raise SystemExit(f'JIRA_STATUS は {"・".join(TARGETS)} のどれか（{target}）')
        keys = keys_of(os.environ.get('JIRA_KEYS', ''))
    if not keys:
        say(f'{PROJECT} のチケットのキーが無いので、状態は動かしません。')
        return
    email, token = os.environ.get('JIRA_EMAIL', '').strip(), os.environ.get('JIRA_API_TOKEN', '').strip()
    if not email or not token:
        say(f'::warning::Jira のトークン（JIRA_EMAIL・JIRA_API_TOKEN）が GitHub の Secrets に無いので、{"・".join(keys)} を「{target}」にできません。')
        return
    jira = followups.Jira(email, token, followups.resolve_base_url())
    errors: list[str] = []
    for key in keys:
        try:
            say(move(jira, key, target, bool(os.environ.get('DRY_RUN'))))
        except SystemExit as e:
            msg = str(e)
            say(f'::warning::{msg}')
            errors.append(msg)
    if errors:
        raise SystemExit('\n'.join(errors))


if __name__ == '__main__':
    main()
