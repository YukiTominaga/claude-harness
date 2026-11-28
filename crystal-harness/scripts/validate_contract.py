#!/usr/bin/env python3
"""Validate the shape of a sprint contract.md — deterministically.

The sprint-contract skill caps acceptance criteria at
`harness.maxAcceptanceCriteria`. A cap written only in prose did not hold: every
coverage rule and every review question pushes toward one more criterion, and
real runs drifted to 34–40 per sprint, which made contracting, building and QA
all heavier. This script is what makes the cap a rule instead of a suggestion.

Checks:
- `## Acceptance criteria` exists and holds at least one `- **AC-n**` entry;
- the entry count is at most the cap (config, default 20);
- no id appears twice;
- `## Scope` holds 3–7 numbered items;
- review blocks and revision notes only reference ids that exist, so an
  amendment cannot smuggle criteria past the cap;
- with `--known-issues`, `## Known issues` says of every issue the sprint was
  handed — and of no other — whether it is `taken` by criteria that exist or
  `left` for a stated reason. An issue the run already knows about may be left
  for later; it may not go unmentioned.

Usage:
    python3 validate_contract.py .harness/sprints/03/contract.md [--config .harness/config.json]
        [--known-issues .harness/sprints/03/known-issues.json]

Exits 0 printing "ok" when the contract conforms; exits 1 listing every
violation otherwise, so the generator can be sent back once with the full list.
"""

import argparse
import json
import os
import re
import sys

DEFAULT_MAX_CRITERIA = 20
SCOPE_MIN, SCOPE_MAX = 3, 7

HEADING = re.compile(r"^##\s+(.+?)\s*$")
CRITERION = re.compile(r"^- \*\*(AC-\d+)\*\*")
SCOPE_ITEM = re.compile(r"^\d+\.\s")
ID_REF = re.compile(r"\bAC-\d+\b")
KNOWN_ISSUES_HEADING = "Known issues"
# - sprint-01/N-2 — taken: AC-7        - sprint-01/N-3 — left: <reason>
KNOWN_ISSUE = re.compile(
    r"^-\s+`?(?P<ref>[^\s`/]+/[^\s`]+)`?\s+(?:—|–|-{1,2})\s+(?P<verb>taken|left)\s*:\s*(?P<rest>.*)$"
)


def sections(text):
    """Map each `## ` heading to its lines, ignoring fenced code blocks."""
    result = {}
    current = None
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        match = HEADING.match(line)
        if match:
            current = match.group(1)
            result.setdefault(current, [])
            continue
        if current is not None:
            result[current].append(line)
    return result


def known_issue_lines(text):
    """What the contract says of each known issue: [(ref, "taken" | "left", rest)].

    Returns None when the contract has no `## Known issues` section. The second
    value lists the bullet lines of the section that could not be read.
    """
    lines = sections(text).get(KNOWN_ISSUES_HEADING)
    if lines is None:
        return None, []
    parsed, unreadable = [], []
    for line in lines:
        match = KNOWN_ISSUE.match(line.strip())
        if match:
            parsed.append((match["ref"], match["verb"], match["rest"].strip()))
        elif line.strip().startswith("- "):
            unreadable.append(line.strip())
    return parsed, unreadable


def taken_issues(text):
    """{ref: [criterion ids]} for every known issue the contract takes."""
    parsed, _ = known_issue_lines(text)
    return {ref: ID_REF.findall(rest) for ref, verb, rest in parsed or [] if verb == "taken"}


def load_known_issues(path):
    """The refs in a known-issues.json written by `rules.py carry`."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    issues = data.get("issues") if isinstance(data, dict) else None
    if not isinstance(issues, list) or any(not isinstance(i, dict) or not isinstance(i.get("ref"), str) for i in issues):
        raise ValueError("not a known-issues file: expected an object with an `issues` array of {ref, …}")
    return [i["ref"] for i in issues]


def load_cap(config_path):
    if not config_path or not os.path.exists(config_path):
        return DEFAULT_MAX_CRITERIA
    with open(config_path, encoding="utf-8") as fh:
        config = json.load(fh)
    cap = (config.get("harness") or {}).get("maxAcceptanceCriteria", DEFAULT_MAX_CRITERIA)
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        raise ValueError(f"harness.maxAcceptanceCriteria must be a positive integer, got {cap!r}")
    return cap


def validate(text, cap, handed=None):
    """`handed` is the list of refs the sprint was handed, or None when it was handed no file."""
    errors = []
    by_heading = sections(text)

    criteria_lines = by_heading.get("Acceptance criteria")
    if criteria_lines is None:
        errors.append("missing section '## Acceptance criteria'")
        ids = []
    else:
        ids = [m.group(1) for m in (CRITERION.match(line) for line in criteria_lines) if m]
        if not ids:
            errors.append("'## Acceptance criteria' has no '- **AC-n**' entries")
        if len(ids) > cap:
            errors.append(
                f"{len(ids)} acceptance criteria exceeds the cap of {cap} "
                "(harness.maxAcceptanceCriteria). Move trailing scope items to "
                "'Out of scope' rather than compressing criteria."
            )
        seen = set()
        for cid in ids:
            if cid in seen:
                errors.append(f"duplicate criterion id {cid}")
            seen.add(cid)

    scope_lines = by_heading.get("Scope")
    if scope_lines is None:
        errors.append("missing section '## Scope'")
    else:
        count = sum(1 for line in scope_lines if SCOPE_ITEM.match(line))
        if not SCOPE_MIN <= count <= SCOPE_MAX:
            errors.append(f"'## Scope' has {count} numbered items; expected {SCOPE_MIN}–{SCOPE_MAX}")

    known = set(ids)
    for heading, lines in by_heading.items():
        if not (heading.startswith("Evaluator review") or heading.startswith("Revision")):
            continue
        for ref in sorted({r for line in lines for r in ID_REF.findall(line)} - known):
            errors.append(
                f"'## {heading}' references {ref}, which is not in '## Acceptance criteria'. "
                "Amendments reword existing ids; they do not add new ones."
            )

    parsed, unreadable = known_issue_lines(text)
    section = f"'## {KNOWN_ISSUES_HEADING}'"
    for line in unreadable:
        errors.append(
            f"{section} has a line that cannot be read: {line[:80]!r}. "
            "Write `- <ref> — taken: AC-n` or `- <ref> — left: <reason>`."
        )
    if parsed is None and handed:
        errors.append(
            f"missing section {section}: this sprint was handed {len(handed)} known issue(s) and must say "
            f"of each whether it is taken or left: {', '.join(handed)}"
        )
    mentioned = set()
    for ref, verb, rest in parsed or []:
        if ref in mentioned:
            errors.append(f"{section} mentions {ref} twice")
        mentioned.add(ref)
        if handed is not None and ref not in handed:
            errors.append(
                f"{section} mentions {ref}, which this sprint was not handed. "
                "A contract disposes only of the issues in its known-issues.json."
            )
        if verb == "taken":
            named = ID_REF.findall(rest)
            if not named:
                errors.append(f"{section}: {ref} is taken but names no criterion. Write `taken: AC-n`.")
            for cid in sorted(set(named) - set(ids)):
                errors.append(f"{section}: {ref} is taken by {cid}, which is not in '## Acceptance criteria'")
        elif not rest:
            errors.append(f"{section}: {ref} is left with no reason")
    if parsed is not None:
        for ref in [r for r in handed or [] if r not in mentioned]:
            errors.append(f"{section} does not mention {ref}. Say `taken: AC-n` or `left: <reason>`.")

    return ids, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("contract")
    parser.add_argument("--config", default=os.path.join(".harness", "config.json"))
    parser.add_argument("--known-issues", default=None,
                        help="the known-issues.json this sprint was handed, written by `rules.py carry`")
    args = parser.parse_args()

    try:
        with open(args.contract, encoding="utf-8") as fh:
            text = fh.read()
        cap = load_cap(args.config)
    except (OSError, ValueError) as exc:
        print(f"{args.contract}: {exc}")
        sys.exit(1)
    known = None
    if args.known_issues:
        try:
            known = load_known_issues(args.known_issues)
        except (OSError, ValueError) as exc:
            print(f"{args.known_issues}: {exc}")
            sys.exit(1)

    ids, errors = validate(text, cap, known)
    if errors:
        for message in errors:
            print(f"{args.contract}: {message}")
        sys.exit(1)
    handed = "" if known is None else f", {len(known)} known issue(s) accounted for"
    print(f"ok ({len(ids)} criteria, cap {cap}{handed})")


if __name__ == "__main__":
    main()
