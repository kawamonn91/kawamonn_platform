#!/usr/bin/env python3
# マージされた PR の「新たに発生する可能性のあるタスク」を、Jira（KC）に「改善候補」タスクとして足す
# （.github/workflows/followups.yml および auto-merge.yml から）
#   python3 .github/scripts/followups.py --self-test
import base64
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

SECTION = '新たに発生する可能性のあるタスク'
PROJECT = 'KC'
LABEL = '改善候補'
JIRA_SITE = 'https://kawamonn91.atlassian.net'
SUMMARY_MAX = 255
OPTIONAL_MARK_RE = re.compile(r'^[（(]\s*(?:画面|バックエンド|両方)\s*[）)]\s*')

_spec = importlib.util.spec_from_file_location('pr_format', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pr-format.py'))
pr_format = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr_format)


def items(body: str) -> list[str]:
    """「新たに発生する可能性のあるタスク」の箇条書きを1行ずつ（「なし」と空は除く）"""
    _, lines = pr_format.split_sections(body or '')
    out: list[str] = []
    for line in pr_format.filled(lines.get(SECTION, [])):
        m = pr_format.BULLET_RE.match(line)
        if not m:
            continue
        text = re.sub(r'\s+', ' ', m.group(1) or '').strip()
        text = OPTIONAL_MARK_RE.sub('', text).strip()
        if not text or text.startswith('なし'):
            continue
        if text not in out:
            out.append(text)
    return out


def summary_of(text: str) -> str:
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1] + '…'


def adf(pr_number: str, pr_title: str, pr_url: str, text: str, keys: list[str]) -> dict:
    para = [
        {'type': 'text', 'text': f'PR #{pr_number}「{pr_title}」の「{SECTION}」から自動で足した（'},
        {'type': 'text', 'text': pr_url, 'marks': [{'type': 'link', 'attrs': {'href': pr_url}}]},
        {'type': 'text', 'text': '）。'},
    ]
    content = [{'type': 'paragraph', 'content': para}]
    if len(text) > SUMMARY_MAX:
        content.append({'type': 'paragraph', 'content': [{'type': 'text', 'text': '元の文: ' + text}]})
    if keys:
        content.append({'type': 'paragraph', 'content': [{'type': 'text', 'text': '元の PR のチケット: ' + '、'.join(keys)}]})
    return {'version': 1, 'type': 'doc', 'content': content}


def resolve_base_url() -> str:
    explicit = os.environ.get('JIRA_BASE_URL', '').strip()
    if explicit:
        return explicit.rstrip('/')
    cloud_id = os.environ.get('JIRA_CLOUD_ID', '').strip()
    if not cloud_id:
        req = urllib.request.Request(f'{JIRA_SITE}/_edge/tenant_info', headers={'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=15) as r:
            cloud_id = (json.loads(r.read()) or {}).get('cloudId', '').strip()
    if not cloud_id:
        raise SystemExit('Jira の cloudId を取得できませんでした（JIRA_CLOUD_ID または JIRA_BASE_URL を設定してください）')
    return f'https://api.atlassian.com/ex/jira/{cloud_id}'


class Jira:
    def __init__(self, email: str, token: str, base: str):
        self.base = base.rstrip('/')
        self.auth = 'Basic ' + base64.b64encode(f'{email}:{token}'.encode()).decode()

    def call(self, method: str, path: str, body: dict | None = None, soft: bool = False) -> dict:
        req = urllib.request.Request(
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': self.auth, 'Accept': 'application/json', 'Content-Type': 'application/json'},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors='replace')[:500]
            if soft:
                return {'_error': f'{e.code} {detail}'}
            raise SystemExit(f'Jira の API が失敗しました: {method} {path} → {e.code} {detail}')

    def existing_summaries(self) -> set[str]:
        found: set[str] = set()
        token = None
        while True:
            body: dict = {'jql': f'project = {PROJECT} AND labels = "{LABEL}"', 'fields': ['summary'], 'maxResults': 100}
            if token:
                body['nextPageToken'] = token
            r = self.call('POST', '/rest/api/3/search/jql', body)
            for issue in r.get('issues', []):
                found.add((issue.get('fields') or {}).get('summary', ''))
            token = r.get('nextPageToken')
            if not token or r.get('isLast') is True:
                return found

    def task_type(self) -> dict:
        r = self.call('GET', f'/rest/api/3/issue/createmeta/{PROJECT}/issuetypes')
        types = r.get('issueTypes') or r.get('values') or []
        return next(({'id': t['id']} for t in types if t.get('name') in ('タスク', 'Task')), {'name': 'タスク'})

    def create(self, fields: dict) -> str:
        # 親エピックや担当者の指定で失敗した場合は外して作り直す
        r = self.call('POST', '/rest/api/3/issue', {'fields': fields}, soft=True)
        if '_error' not in r:
            return r.get('key', '?')
        fallback = {k: v for k, v in fields.items() if k not in ('assignee', 'parent')}
        say(f'::warning::担当・親エピック付きで作れなかったため、最小項目で作成します（{r["_error"][:200]}）')
        return self.call('POST', '/rest/api/3/issue', {'fields': fallback}).get('key', '?')


def say(line: str) -> None:
    print(line)
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if path:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')


def pr_from_gh(number: str) -> dict:
    out = subprocess.run(
        ['gh', 'pr', 'view', number, '--json', 'title,body,url,state'],
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    ).stdout
    return json.loads(out)


def self_test() -> None:
    body = (
        '## Jira\n\n- なし（小さな直し）\n\n## 作業概要\n\n- 一\n\n## 影響範囲\n\n- 画面のみ\n\n## 確かめたこと\n\n- CI\n\n'
        f'## {SECTION}\n\n<!-- 説明 -->\n- ダークモードの   コントラストを見直す\n- なし\n- \n'
        '  - 字下げした行は足さない\n- （画面）ダークモードの コントラストを見直す\n- スマホ幅の余白を詰める\n'
    )
    cases = [
        ('2件（重複・なし・空・印を整理）', items(body), ['ダークモードの コントラストを見直す', 'スマホ幅の余白を詰める']),
        ('「なし」だけ', items(f'## {SECTION}\n\n- なし\n'), []),
        ('見出しが無い', items('## 作業概要\n\n- 一\n'), []),
        ('CRLF', items(body.replace('\n', '\r\n')), ['ダークモードの コントラストを見直す', 'スマホ幅の余白を詰める']),
        ('長い題は255文字に切る', len(summary_of('あ' * 300)), SUMMARY_MAX),
    ]
    failed = [name for name, got, want in cases if got != want]
    for name in failed:
        print('NG', name)
    print(f'followups の確かめ: {len(cases) - len(failed)}/{len(cases)} 通過')
    sys.exit(1 if failed else 0)


def main() -> None:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if sys.argv[1:] == ['--self-test']:
        self_test()
    number = os.environ.get('PR_NUMBER', '').strip()
    if not number:
        raise SystemExit('PR_NUMBER が要ります')
    title, body, url = os.environ.get('PR_TITLE', ''), os.environ.get('PR_BODY', ''), os.environ.get('PR_URL', '')
    if not body:
        pr = pr_from_gh(number)
        if pr.get('state') != 'MERGED':
            say(f'PR #{number} はマージされていないので、改善リストには足しません（{pr.get("state")}）。')
            return
        title, body, url = pr.get('title', ''), pr.get('body', ''), pr.get('url', '')

    todo = items(body)
    if not todo:
        say(f'PR #{number} の「{SECTION}」に足すものはありません。')
        return
    email, token = os.environ.get('JIRA_EMAIL', '').strip(), os.environ.get('JIRA_API_TOKEN', '').strip()
    if not email or not token:
        say(f'::warning::Jira のトークン（JIRA_EMAIL・JIRA_API_TOKEN）が GitHub の Secrets に無いので、改善リストに足せません（PR #{number}、{len(todo)} 件）。')
        return

    parent_epic = os.environ.get('JIRA_PARENT_EPIC', '').strip()
    assignee_id = os.environ.get('JIRA_ASSIGNEE_ID', '').strip()
    jira = Jira(email, token, resolve_base_url())
    have = jira.existing_summaries()
    keys = list(dict.fromkeys(pr_format.KEY_RE.findall('\n'.join(pr_format.split_sections(body)[1].get('Jira', [])))))
    new = [t for t in todo if summary_of(t) not in have]
    for t in todo:
        if t not in new:
            say(f'- すでにある: {summary_of(t)}')
    if not new:
        say(f'PR #{number} の分は、すべて改善リストにあります。')
        return
    if os.environ.get('DRY_RUN'):
        for t in new:
            say(f'- 足す（DRY_RUN）: {summary_of(t)}' + (f'（親: {parent_epic}）' if parent_epic else ''))
        return

    issue_type = jira.task_type()
    for t in new:
        fields: dict = {
            'project': {'key': PROJECT},
            'issuetype': issue_type,
            'summary': summary_of(t),
            'labels': [LABEL],
            'description': adf(number, title, url, t, keys),
        }
        if parent_epic:
            fields['parent'] = {'key': parent_epic}
        if assignee_id:
            fields['assignee'] = {'id': assignee_id}
        key = jira.create(fields)
        say(f'- 足した: {key} {summary_of(t)}' + (f'（親: {parent_epic}）' if parent_epic else ''))


if __name__ == '__main__':
    main()
