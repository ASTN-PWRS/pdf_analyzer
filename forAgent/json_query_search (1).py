#!/usr/bin/env python3
"""Agentが生成した検索条件JSONを安全に検証し、PDF解析JSONを検索する。"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MAX_DEPTH = 24
MAX_NODES = 200
MAX_TERM_LENGTH = 500
TEXT_OPERATORS = {'CONTAINS', 'EQ', 'STARTSWITH'}
NUMBER_OPERATORS = {'GT', 'GTE', 'LT', 'LTE'}
TEXT_TYPES = {'P', 'Span', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
              'LayoutTextBlock', 'TextBlock', 'L', 'LI', 'Caption', 'Title'}


class QueryError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def fail(code, message):
    raise QueryError(code, message)


def check_keys(obj, allowed, required, where):
    if not isinstance(obj, dict):
        fail('INVALID_SCHEMA', f'{where}はオブジェクトである必要があります')
    extra = set(obj) - set(allowed)
    missing = set(required) - set(obj)
    if extra or missing:
        fail('INVALID_SCHEMA', f'{where}: 不明なキー={sorted(extra)}、不足={sorted(missing)}')


def validate_request(req):
    check_keys(req, {'status', 'scope', 'query', 'error'}, {'status', 'scope', 'query'}, 'root')
    if req['status'] == 'error':
        fail('AGENT_ERROR', str(req.get('error') or 'Agentが検索式の変換に失敗しました'))
    if req['status'] != 'ok' or 'error' in req:
        fail('INVALID_SCHEMA', 'statusはok、正常時にerrorは指定できません')
    scope = req['scope']
    if scope not in ('block', 'page', 'document'):
        fail('UNSUPPORTED_SCOPE', f'未対応のscope: {scope!r}')
    state = {'count': 0, 'fields': set()}

    def visit(node, depth):
        state['count'] += 1
        if state['count'] > MAX_NODES or depth > MAX_DEPTH:
            fail('QUERY_TOO_COMPLEX', '条件の深さまたは総数が上限を超えています')
        if not isinstance(node, dict):
            fail('INVALID_SCHEMA', '条件ノードはオブジェクトである必要があります')
        op = node.get('operator')
        if op in ('AND', 'OR'):
            check_keys(node, {'operator', 'conditions'}, {'operator', 'conditions'}, op)
            conditions = node['conditions']
            if not isinstance(conditions, list) or len(conditions) < 2:
                fail('INVALID_SCHEMA', f'{op}.conditionsには2件以上必要です')
            for child in conditions:
                visit(child, depth + 1)
        elif op == 'NOT':
            check_keys(node, {'operator', 'condition'}, {'operator', 'condition'}, op)
            visit(node['condition'], depth + 1)
        elif op in TEXT_OPERATORS | NUMBER_OPERATORS:
            check_keys(node, {'operator', 'field', 'value'},
                       {'operator', 'field', 'value'}, op)
            field, value = node['field'], node['value']
            if field not in ('text', 'type', 'page'):
                fail('UNSUPPORTED_FIELD', f'未対応のfield: {field!r}')
            if op in NUMBER_OPERATORS:
                if field != 'page' or type(value) is not int or value < 1:
                    fail('INVALID_VALUE', f'{op}は正の整数のpageにのみ使用できます')
            elif field == 'page':
                if op != 'EQ' or type(value) is not int or value < 1:
                    fail('INVALID_VALUE', 'pageは正整数のEQ、GT、GTE、LT、LTEに対応します')
            else:
                if not isinstance(value, str) or not value.strip() or len(value) > MAX_TERM_LENGTH:
                    fail('INVALID_VALUE', '文字列valueは空でない500文字以下にしてください')
                if field == 'type' and op != 'EQ':
                    fail('UNSUPPORTED_OPERATOR', 'typeにはEQのみ使用できます')
            state['fields'].add(field)
        else:
            fail('UNSUPPORTED_OPERATOR', f'未対応のoperator: {op!r}')

    visit(req['query'], 0)
    if scope != 'block' and 'type' in state['fields']:
        fail('SCOPE_FIELD_MISMATCH', 'type検索はblockスコープのみ対応します')
    if scope == 'document' and 'page' in state['fields']:
        fail('SCOPE_FIELD_MISMATCH', 'documentスコープでpageの比較はできません')
    return scope, req['query']


def evaluate(node, record):
    op = node['operator']
    if op == 'AND':
        return all(evaluate(child, record) for child in node['conditions'])
    if op == 'OR':
        return any(evaluate(child, record) for child in node['conditions'])
    if op == 'NOT':
        return not evaluate(node['condition'], record)
    field, value = node['field'], node['value']
    actual = record.get(field)
    if actual is None:
        return False
    if field == 'page':
        return {'EQ': lambda: actual == value, 'GT': lambda: actual > value,
                'GTE': lambda: actual >= value, 'LT': lambda: actual < value,
                'LTE': lambda: actual <= value}[op]()
    a, b = str(actual).casefold(), value.casefold()
    if op == 'CONTAINS':
        return b in a
    if op == 'EQ':
        return a == b
    if op == 'STARTSWITH':
        return a.startswith(b)
    fail('UNSUPPORTED_OPERATOR', f'未対応のoperator: {op}')


def page_number(data, path):
    value = data.get('page')
    if type(value) is int and value > 0:
        return value
    if isinstance(value, dict):
        for key in ('number', 'page_number', 'index'):
            v = value.get(key)
            if type(v) is int and v > 0:
                return v
    try:
        return int(path.stem.split('_')[-1])
    except ValueError:
        fail('INVALID_PAGE', f'ページ番号を取得できません: {path}')


def extract_blocks(nodes, page, file_path):
    blocks = []

    def walk(node, ancestor_texts):
        if not isinstance(node, dict):
            return
        kind = node.get('type')
        text = node.get('text')
        if not isinstance(text, str):
            text = ''
        # 親Pの集約テキストと子Spanの重複を避ける。
        skip = kind == 'Span' and any(text and text in parent for parent in ancestor_texts)
        include = (kind in TEXT_TYPES or (kind not in {'Document', 'Sect', 'Div', 'Figure', 'Table'}
                                           and not node.get('children')))
        if include and text.strip() and not skip:
            blocks.append({'id': node.get('id'), 'type': kind, 'text': text,
                           'bbox': node.get('bbox'), 'page': page,
                           'file': str(file_path)})
        next_ancestors = ancestor_texts + ([text] if kind == 'P' and text else [])
        for child in node.get('children', []):
            walk(child, next_ancestors)

    for root in nodes:
        walk(root, [])
    return blocks


def load_pages(path):
    if not path.exists():
        fail('INPUT_NOT_FOUND', f'入力パスが存在しません: {path}')
    files = [path] if path.is_file() else sorted(path.rglob('page_*.json'))
    if not files:
        fail('NO_PAGE_FILES', 'page_*.jsonが見つかりません')
    pages = []
    for file in files:
        try:
            data = json.loads(file.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            fail('INVALID_PAGE_JSON', f'{file}: {exc}')
        if not isinstance(data, dict) or not isinstance(data.get('parsed'), dict):
            fail('INVALID_PAGE_JSON', f'{file}: parsedがありません')
        nodes = data['parsed'].get('structure')
        if not isinstance(nodes, list):
            fail('INVALID_PAGE_JSON', f'{file}: parsed.structureは配列が必要です')
        number = page_number(data, file)
        # parent directory defines a single document; do not mix documents.
        doc_id = str(file.parent.resolve())
        pages.append({'document_id': doc_id, 'page': number, 'file': str(file),
                      'blocks': extract_blocks(nodes, number, file)})
    return pages


def positive_terms(node, negated=False):
    op = node['operator']
    if op == 'NOT':
        return positive_terms(node['condition'], not negated)
    if op in ('AND', 'OR'):
        return [term for child in node['conditions']
                for term in positive_terms(child, negated)]
    if not negated and node['field'] == 'text':
        return [node]
    return []


def search(scope, query, pages):
    results = []
    if scope == 'block':
        for pg in pages:
            for block in pg['blocks']:
                if evaluate(query, block):
                    result = dict(block)
                    result['document_id'] = pg['document_id']
                    results.append(result)
        return results

    grouped = defaultdict(list)
    for pg in pages:
        key = (pg['document_id'], pg['page']) if scope == 'page' else (pg['document_id'],)
        grouped[key].append(pg)
    for key, group in grouped.items():
        blocks = [b for pg in group for b in pg['blocks']]
        combined = '\n'.join(b['text'] for b in blocks)
        target = {'text': combined, 'page': group[0]['page'] if scope == 'page' else None}
        if evaluate(query, target):
            terms = positive_terms(query)
            evidence = [b for b in blocks if any(evaluate(term, b) for term in terms)]
            results.append({'document_id': group[0]['document_id'],
                            'page': group[0]['page'] if scope == 'page' else None,
                            'pages': sorted({p['page'] for p in group}),
                            'text': combined, 'evidence_blocks': evidence})
    return results


def run(argv=None):
    parser = argparse.ArgumentParser(description='Agent検索条件JSONを安全に検索実行')
    parser.add_argument('input', help='page_001.json、またはpage_*.jsonを含むディレクトリ')
    parser.add_argument('query', help='Agentが返したJSONファイル')
    parser.add_argument('-o', '--output', help='検索結果保存先（省略時は標準出力）')
    args = parser.parse_args(argv)
    try:
        try:
            req = json.loads(Path(args.query).read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            fail('INVALID_QUERY_JSON', str(exc))
        scope, query = validate_request(req)
        results = search(scope, query, load_pages(Path(args.input)))
        response = {'status': 'ok', 'scope': scope,
                    'count': len(results), 'results': results}
        status_code = 0
    except QueryError as exc:
        response = {'status': 'error', 'code': exc.code, 'message': exc.message,
                    'count': 0, 'results': []}
        status_code = 1
    except (OSError, RecursionError, TypeError, ValueError) as exc:
        response = {'status': 'error', 'code': 'PROCESSING_ERROR',
                    'message': str(exc), 'count': 0, 'results': []}
        status_code = 1
    serialized = json.dumps(response, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(serialized + '\n', encoding='utf-8')
    else:
        print(serialized)
    return status_code


if __name__ == '__main__':
    sys.exit(run())
