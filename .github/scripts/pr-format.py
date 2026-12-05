#!/usr/bin/env python3
# PR の本文が決まりの形か確かめる（.github/workflows/pr-format.yml から。AGENTS.md の「PR の本文」）
#   PR_TITLE=題名 PR_BODY=本文 python3 .github/scripts/pr-format.py
#   python3 .github/scripts/pr-format.py --self-test
import os
import re
import sys

JIRA_BROWSE = 'https://kawamonn91.atlassian.net/browse/'
PROJECT = 'KC'
SECTIONS = ['Jira', '作業概要', '影響範囲', '確かめたこと', '新たに発生する可能性のあるタスク']
KEY_URL_RE = re.compile(re.escape(JIRA_BROWSE) + rf'({PROJECT}-\d+)(?![\w-])')
KEY_RE = re.compile(rf'(?<![A-Za-z0-9_-])({PROJECT}-\d+)(?![\w-])')
HEADING_RE = re.compile(r'^##\s+(.+?)\s*#*\s*$')
BULLET_RE = re.compile(r'^ ?[-*](?:\s+(.*))?$')
MAX_SUMMARY = 3


def split_sections(body: str) -> tuple[list[str], dict[str, list[str]]]:
    body = re.sub(r'<!--.*?-->', '', body.lstrip('\ufeff').replace('\r\n', '\n'), flags=re.S)
    order: list[str] = []
    lines: dict[str, list[str]] = {}
    cur = None
    for line in body.split('\n'):
        m = HEADING_RE.match(line)
        if m:
            cur = m.group(1)
            order.append(cur)
            lines.setdefault(cur, [])
        elif cur is not None:
            lines[cur].append(line.rstrip())
    return order, lines


def filled(lines: list[str]) -> list[str]:
    """中身のある行だけ（空行と、中身の無い「- 」を除く）"""
    out = []
    for line in lines:
        m = BULLET_RE.match(line)
        if ((m.group(1) or '') if m else line).strip():
            out.append(line)
    return out


def check(title: str, body: str) -> list[str]:
    problems: list[str] = []
    order, lines = split_sections(body or '')
    missing = [s for s in SECTIONS if s not in order]
    if missing:
        problems.append('見出しが足りません: ' + '、'.join(f'「## {s}」' for s in missing) + '（.github/pull_request_template.md の形にする）')
    dup = [s for s in SECTIONS if order.count(s) > 1]
    if dup:
        problems.append('同じ見出しが2つあります: ' + '、'.join(f'「## {s}」' for s in dup))
    present = [s for s in order if s in SECTIONS]
    if not missing and not dup and present != SECTIONS:
        problems.append('見出しの順は「' + ' → '.join(SECTIONS) + '」にしてください')

    keys: list[str] = []
    if 'Jira' in lines:
        jira = filled(lines['Jira'])
        keys = list(dict.fromkeys(KEY_URL_RE.findall('\n'.join(jira))))
        none = any(re.sub(r'^ ?[-*]\s+', '', x).strip().startswith('なし') for x in jira)
        if not keys and not none:
            problems.append(f'「Jira」にチケットのリンク（{JIRA_BROWSE}{PROJECT}-番号）を書いてください。チケットが無いときは「なし（理由）」')
        missing_keys = [k for k in keys if not re.search(rf'(?<![\w-]){re.escape(k)}(?![\w-])', title)]
        if missing_keys:
            problems.append('PR の題名の先頭に、リンクを書いたチケットのキーを入れてください: ' + '、'.join(missing_keys))
        elif keys and not re.match(rf'^{PROJECT}-\d+', title.strip()):
            problems.append('PR の題名は、チケットのキーで始めてください（例: 「' + keys[0] + ' やったこと」）')

    if '作業概要' in lines:
        summary = filled(lines['作業概要'])
        bullets = [x for x in summary if BULLET_RE.match(x)]
        if len(bullets) != len(summary):
            problems.append('「作業概要」は箇条書き（- で始まる行）だけにしてください')
        if not bullets:
            problems.append('「作業概要」に、何をしたかを箇条書きで書いてください（3行まで）')
        elif len(bullets) > MAX_SUMMARY:
            problems.append(f'「作業概要」は箇条書き{MAX_SUMMARY}行までにしてください（今は{len(bullets)}行）')

    for s in ('影響範囲', '確かめたこと', '新たに発生する可能性のあるタスク'):
        if s in lines and not filled(lines[s]):
            problems.append(f'「{s}」が空です（無ければ「なし」と書く）')

    stray = [k for k in dict.fromkeys(KEY_RE.findall((body or '') + '\n' + title)) if k not in keys]
    if stray:
        problems.append(
            '「Jira」にリンクの無いチケットのキーがあります: '
            + '、'.join(stray)
            + f'。対応するなら「Jira」にリンクを書き、関係が無いなら消す（例は {PROJECT}-番号 と書く）'
        )
    return problems


def self_test() -> None:
    url = JIRA_BROWSE + f'{PROJECT}-12'
    good = (
        f'## Jira\n\n- {url}\n\n## 作業概要\n\n- 一\n- 二\n- 三\n\n'
        '## 影響範囲\n\n- 画面のみ\n\n## 確かめたこと\n\n- CI の build\n\n'
        '## 新たに発生する可能性のあるタスク\n\n- なし\n'
    )
    template = open(os.path.join(os.path.dirname(__file__), '..', 'pull_request_template.md'), encoding='utf-8').read()
    cases = [
        ('良い形', f'{PROJECT}-12 画面を直す', good, []),
        ('CRLF でもよい', f'{PROJECT}-12 画面を直す', good.replace('\n', '\r\n'), []),
        ('UTF-8 BOM 付きでもよい', f'{PROJECT}-12 画面を直す', '\ufeff' + good, []),
        ('チケット無し', '小さな直し', good.replace(f'- {url}', '- なし（誤字の直しだけ）'), []),
        ('フォローアップ行あり', f'{PROJECT}-12 画面を直す', good.replace('- なし', '- スマホ幅の余白を見直す'), []),
        ('ひな形のまま', 'x', template, ['Jira', '作業概要', '影響範囲', '確かめたこと', '新たに発生']),
        ('本文が空', 'x', '', ['見出しが足りません']),
        ('題名にキーが無い', '画面を直す', good, ['題名の先頭に']),
        ('題名がキーで始まらない', f'画面を直す {PROJECT}-12', good, ['キーで始めて']),
        ('作業概要が4行', f'{PROJECT}-12 x', good.replace('- 三\n', '- 三\n- 四\n'), ['3行まで']),
        ('作業概要に地の文', f'{PROJECT}-12 x', good.replace('- 一\n', 'まとめ\n- 一\n'), ['箇条書き']),
        ('影響範囲が空', f'{PROJECT}-12 x', good.replace('- 画面のみ', '- '), ['「影響範囲」が空']),
        ('リンクの無いキー', f'{PROJECT}-12 x', good.replace('- なし', f'- {PROJECT}-13 の続き'), ['リンクの無いチケットのキー', f'{PROJECT}-13']),
        ('複数のチケット', f'{PROJECT}-12 {PROJECT}-13 x', good.replace(f'- {url}', f'- {url}\n- {JIRA_BROWSE}{PROJECT}-13'), []),
        ('KC-番号の例は良い', f'{PROJECT}-12 x', good.replace('- 画面のみ', f'- 画面のみ（例 {PROJECT}-番号）'), []),
    ]
    failed = 0
    for name, title, body, expect in cases:
        got = check(title, body)
        joined = '\n'.join(got)
        ok = (not got) if not expect else all(e in joined for e in expect)
        if not ok:
            failed += 1
            print(f'NG {name}: {got}')
    print(f'pr-format の確かめ: {len(cases) - failed}/{len(cases)} 通過')
    sys.exit(1 if failed else 0)


def main() -> None:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if sys.argv[1:] == ['--self-test']:
        self_test()
    problems = check(os.environ.get('PR_TITLE', ''), os.environ.get('PR_BODY', ''))
    if problems:
        lines = ['PR の本文が決まりの形になっていません（AGENTS.md の「PR の本文」）:'] + [f'- {p}' for p in problems]
    else:
        lines = ['PR の本文は決まりの形です。']
    print('\n'.join(lines))
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
