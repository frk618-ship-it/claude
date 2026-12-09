"""Check a hand-written digest JSON against the `pending` output before running apply-digest.

Usage: python check_digest.py <pending.json> <digest.json>
Exit code 1 when there are errors (apply-digest would silently drop or keep bad data).
"""

from __future__ import annotations

import json
import re
import sys

IMPACTS = ("靶材需求", "靶材供給", "競爭格局", "原料成本", "技術趨勢", "政策風險")
REASON_RE = re.compile(r"^(%s)[::]\S.{2,40}$" % "|".join(IMPACTS))
SIMPLIFIED = set("这个们为说经对发产业实现进时动态价长东车设计关体从问区还与专应项样")


def sentences(text: str) -> int:
    return len([s for s in re.split(r"[。!?!?]", text) if s.strip()])


def check(pending: dict, digest: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []

    def section(kind: str, valid: list[str]):
        todo = {e["id"]: e for e in pending.get(kind) or []}
        given = {str(e.get("id", "")): e for e in digest.get(kind) or []}
        for i in sorted(set(given) - set(todo)):
            warnings.append(f"{kind} {i}: not in pending list: an already-summarized item being re-scored (fine when aligning duplicates; ignored if the id is not in the report)")
        for i, p in todo.items():
            e = given.get(i)
            if e is None:
                errors.append(f"{kind} {i}: missing ({p['title'][:40]})")
                continue
            if kind == "news" and e.get("duplicate_of"):
                target = str(e["duplicate_of"])
                if target == i:
                    errors.append(f"{kind} {i}: duplicate_of points to itself")
                elif target in todo and given.get(target, {}).get("duplicate_of"):
                    errors.append(f"{kind} {i}: duplicate_of {target}, which is itself marked a duplicate")
                continue  # removed by apply-digest; no summary needed
            summary = (e.get("summary") or "").strip()
            if not summary:
                errors.append(f"{kind} {i}: empty summary")
            elif len(summary) > 140:
                warnings.append(f"{kind} {i}: summary is {len(summary)} chars, aim for 1-2 sentences")
            if SIMPLIFIED & set(summary):
                warnings.append(f"{kind} {i}: summary may contain Simplified characters")
            imp = e.get("importance")
            if not isinstance(imp, int) or not 1 <= imp <= 5:
                errors.append(f"{kind} {i}: importance must be an integer 1-5, got {imp!r}")
            if e.get("category") not in valid:
                errors.append(f"{kind} {i}: category {e.get('category')!r} not in {valid}")
            if kind == "news" and isinstance(imp, int):
                reason = (e.get("reason") or "").strip()
                if imp >= 4 and not REASON_RE.match(reason):
                    errors.append(f"{kind} {i}: importance {imp} needs reason '影響面:原因' "
                                  f"(影響面 one of {'、'.join(IMPACTS)}), got {reason!r}")
                if imp <= 3 and reason:
                    warnings.append(f"{kind} {i}: reason given for importance {imp}; it will still show")
            for flag, need in p.items():
                if flag.startswith("needs_") and need:
                    key = flag[len("needs_"):]
                    if not (e.get(key) or "").strip():
                        errors.append(f"{kind} {i}: {flag} is true but {key} is empty")

    section("news", pending.get("categories") or [])
    section("papers", pending.get("topics") or [])

    if pending.get("need_overview"):
        ov = (digest.get("overview") or "").strip()
        if not ov:
            errors.append("overview: required (need_overview is true)")
        elif not 3 <= sentences(ov) <= 5:
            warnings.append(f"overview: {sentences(ov)} sentences, aim for 3-5 (the home page shows the first three)")
        n_t, n_w = len(digest.get("key_trends") or []), len(digest.get("watch_points") or [])
        if not 3 <= n_t <= 6:
            errors.append(f"key_trends: {n_t} items, need 3-6")
        if not 2 <= n_w <= 5:
            errors.append(f"watch_points: {n_w} items, need 2-5")
    elif (digest.get("overview") or "").strip():
        warnings.append("overview given although need_overview is false: it will replace the existing one")
    return errors, warnings


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    pending = json.loads(open(argv[1], encoding="utf-8").read())
    digest = json.loads(open(argv[2], encoding="utf-8").read())
    errors, warnings = check(pending, digest)
    for w in warnings:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    n = len(pending.get("news") or []) + len(pending.get("papers") or [])
    print(f"{'FAIL' if errors else 'OK'}: {n} pending entries, {len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
