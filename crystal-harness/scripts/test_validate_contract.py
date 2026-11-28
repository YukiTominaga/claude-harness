#!/usr/bin/env python3
"""Regression tests for the contract validator.

The criterion cap only holds while this script rejects. If it stops rejecting,
contracts drift back past the cap with no visible symptom other than a slower,
more expensive run.

No framework — run it directly:

    python3 crystal-harness/scripts/test_validate_contract.py

Exits 0 when every case matches, 1 otherwise.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

VALIDATOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_contract.py")

OK, INVALID = "ok", "invalid"


def contract(criteria=5, scope=3, extra="", criteria_block=None):
    scope_lines = "\n".join(f"{i}. Item {i}" for i in range(1, scope + 1))
    if criteria_block is None:
        criteria_block = "\n".join(
            f"- **AC-{i}** — Given a state, when an action, then a result." for i in range(1, criteria + 1)
        )
    return f"""# Sprint 01 contract

## Goal
A user can do a thing.

## Scope
{scope_lines}

## Out of scope for this sprint
Nothing.

## Pinned interfaces
- `POST /api/x → 201, id`

## Acceptance criteria
{criteria_block}

## Verification notes
Start the backend.

## Spec coverage
Core flow.
{extra}"""


def known_section(*lines):
    return "\n## Known issues\n" + "\n".join(lines) + "\n"


def handed(*refs):
    """A known-issues.json as `rules.py carry` writes it."""
    return {"sprint": 2, "issues": [{"ref": ref, "summary": "s"} for ref in refs]}


def known_issue_cases():
    """(name, contract text, known-issues.json or None, expected, needle)"""
    two = handed("sprint-01/N-1", "sprint-01/B-2")
    return [
        ("handed nothing, no section needed", contract(), handed(), OK, "0 known issue(s) accounted for"),
        ("every handed issue taken or left", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-2", "- sprint-01/B-2 — left: needs the export sprint first")), two, OK, "2 known issue(s)"),
        ("an issue taken by two criteria, ref in backticks, plain hyphen", contract(extra=known_section(
            "- `sprint-01/N-1` - taken: AC-2, AC-3", "- `sprint-01/B-2` -- left: later")), two, OK, None),
        ("handed issues and no section", contract(), two, INVALID, "missing section '## Known issues'"),
        ("one handed issue goes unmentioned", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-2")), two, INVALID, "does not mention sprint-01/B-2"),
        ("an issue the sprint was not handed", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-2", "- sprint-01/B-2 — left: later", "- sprint-01/N-9 — left: later")), two, INVALID, "was not handed"),
        ("taken by a criterion that does not exist", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-9", "- sprint-01/B-2 — left: later")), two, INVALID, "taken by AC-9"),
        ("taken with no criterion named", contract(extra=known_section(
            "- sprint-01/N-1 — taken: will fix", "- sprint-01/B-2 — left: later")), two, INVALID, "names no criterion"),
        ("left with no reason", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-2", "- sprint-01/B-2 — left:")), two, INVALID, "left with no reason"),
        ("mentioned twice", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-2", "- sprint-01/N-1 — left: later", "- sprint-01/B-2 — left: later")), two, INVALID, "twice"),
        ("a line that says neither taken nor left", contract(extra=known_section(
            "- sprint-01/N-1 — fixed already", "- sprint-01/B-2 — left: later")), two, INVALID, "cannot be read"),
        ("a section in a contract that was handed no file is still checked", contract(extra=known_section(
            "- sprint-01/N-1 — taken: AC-9")), None, INVALID, "taken by AC-9"),
        ("a known-issues file that is not one", contract(), {"issues": "none"}, INVALID, "not a known-issues file"),
    ]


def cases():
    return [
        ("minimal contract", contract(), None, OK, None),
        ("exactly at the default cap", contract(criteria=20), None, OK, None),
        ("over the default cap", contract(criteria=21), None, INVALID, "exceeds the cap of 20"),
        ("config raises the cap", contract(criteria=25), {"harness": {"maxAcceptanceCriteria": 25}}, OK, None),
        ("config lowers the cap", contract(criteria=13), {"harness": {"maxAcceptanceCriteria": 12}}, INVALID, "cap of 12"),
        ("invalid cap in config", contract(), {"harness": {"maxAcceptanceCriteria": 0}}, INVALID, "positive integer"),
        ("missing criteria section", contract().replace("## Acceptance criteria", "## Criteria"), None, INVALID, "missing section '## Acceptance criteria'"),
        ("empty criteria section", contract(criteria_block="None yet."), None, INVALID, "no '- **AC-n**' entries"),
        ("duplicate id", contract(criteria_block="- **AC-1** — a\n- **AC-1** — b"), None, INVALID, "duplicate criterion id AC-1"),
        ("too few scope items", contract(scope=2), None, INVALID, "has 2 numbered items"),
        ("too many scope items", contract(scope=8), None, INVALID, "has 8 numbered items"),
        ("fenced AC lines are not counted", contract(
            criteria=20, extra="\n```\n- **AC-99** — example\n```\n",
        ), None, OK, None),
        ("amendment rewords an existing id", contract(
            extra="\n---\n\n## Evaluator review — round 1\nDecision: accepted-with-amendments\n1. [amendment] AC-2 — new wording\n",
        ), None, OK, None),
        ("amendment adds a new id", contract(
            extra="\n---\n\n## Evaluator review — round 1\nDecision: accepted-with-amendments\n1. [amendment] AC-6 — extra criterion\n",
        ), None, INVALID, "references AC-6"),
        ("revision notes name an unknown id", contract(
            extra="\n## Revision 1 changes\n- AC-9 — added\n",
        ), None, INVALID, "references AC-9"),
    ]


def main():
    root = tempfile.mkdtemp(prefix="contract-test-")
    path = os.path.join(root, "contract.md")
    config_path = os.path.join(root, "config.json")
    try:
        failures = []
        for name, text, config, expected, needle in cases():
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            if os.path.exists(config_path):
                os.remove(config_path)
            if config is not None:
                with open(config_path, "w", encoding="utf-8") as f:
                    json.dump(config, f)
            proc = subprocess.run(
                ["python3", VALIDATOR, path, "--config", config_path],
                capture_output=True, text=True,
            )
            got = OK if proc.returncode == 0 else INVALID
            ok = got == expected
            if ok and needle and needle not in proc.stdout:
                ok = False
                got = f"invalid, but not about {needle!r}"
            if not ok:
                failures.append(name)
                if proc.stdout.strip():
                    print(f"      {proc.stdout.strip().splitlines()[0]}")
            print(f"{'PASS' if ok else 'FAIL'}  {name:<44} want={expected:<8} got={got}")

        known_path = os.path.join(root, "known-issues.json")
        if os.path.exists(config_path):
            os.remove(config_path)
        for name, text, known, expected, needle in known_issue_cases():
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            command = ["python3", VALIDATOR, path, "--config", config_path]
            if known is not None:
                with open(known_path, "w", encoding="utf-8") as f:
                    json.dump(known, f)
                command += ["--known-issues", known_path]
            proc = subprocess.run(command, capture_output=True, text=True)
            got = OK if proc.returncode == 0 else INVALID
            ok = got == expected
            if ok and needle and needle not in proc.stdout:
                ok = False
                got = f"{got}, but not about {needle!r}"
            if not ok:
                failures.append(name)
                if proc.stdout.strip():
                    print(f"      {proc.stdout.strip().splitlines()[0]}")
            print(f"{'PASS' if ok else 'FAIL'}  {name:<44} want={expected:<8} got={got}")

        proc = subprocess.run(["python3", VALIDATOR, path, "--config", config_path, "--known-issues", os.path.join(root, "absent.json")],
                              capture_output=True, text=True)
        ok = proc.returncode == 1 and "absent.json" in proc.stdout
        if not ok:
            failures.append("a missing known-issues file")
        print(f"{'PASS' if ok else 'FAIL'}  {'a known-issues file that is missing is an error':<44} want={INVALID:<8} got={OK if proc.returncode == 0 else INVALID}")

        print()
        if failures:
            print(f"{len(failures)} failing case(s): {', '.join(failures)}")
            return 1
        print(f"all {len(cases()) + len(known_issue_cases()) + 1} contract cases pass")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
