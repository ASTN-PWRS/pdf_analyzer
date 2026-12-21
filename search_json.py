import json
import re
import sys
from pathlib import Path


def parse_query(query):
    """検索条件を解析する"""

    match = re.fullmatch(
        r"\s*(.+?)\s+(AND|OR)\s+(.+?)\s*",
        query,
        flags=re.IGNORECASE
    )

    if not match:
        raise ValueError("検索条件は 'AA AND BB' または 'AA OR BB'")

    aa, operator, bb = match.groups()

    return aa, operator.upper(), bb


def is_match(text, aa, operator, bb):
    """AND / OR判定"""

    text = text.casefold()
    aa = aa.casefold()
    bb = bb.casefold()

    found_aa = aa in text
    found_bb = bb in text

    if operator == "AND":
        return found_aa and found_bb

    return found_aa or found_bb


def search_nodes(nodes, aa, operator, bb):
    """JSON階層を再帰検索"""

    results = []

    for node in nodes:
        text = node.get("text", "")

        if text and is_match(text, aa, operator, bb):
            results.append({
                "id": node.get("id"),
                "type": node.get("type"),
                "text": text,
                "bbox": node.get("bbox")
            })

        children = node.get("children", [])

        results.extend(
            search_nodes(children, aa, operator, bb)
        )

    return results


def search_json(file_path, query):
    aa, operator, bb = parse_query(query)

    with open(file_path, encoding="utf-8") as f:
        data = json.load(f)

    nodes = data.get("parsed", {}).get("structure", [])

    return search_nodes(nodes, aa, operator, bb)


def main():
    if len(sys.argv) != 3:
        print('Usage: python json_search.py page_001.json "AA AND BB"')
        sys.exit(1)

    file_path = Path(sys.argv[1])
    query = sys.argv[2]

    results = search_json(file_path, query)

    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
    