#!/usr/bin/env python3
"""The backlog: what the product should also do, found after the spec was written.

A spec is written once, before any code exists. Two kinds of thing turn up
afterwards that it does not cover: a requirement the human thinks of while the
run is under way or after it is done, and a gap an agent runs into while
building or grading — the spec is silent on something the work had to decide,
or contradicts itself. Neither is a defect, so neither belongs in the issue
log, and until now neither had anywhere to go: a contract cannot change once it
is accepted, a sprint is cut from `spec.md` and nothing else, and the final
assessment grades `spec.md` and nothing else.

This script keeps those items as data, in `.harness/backlog.jsonl`, and moves
them toward the one place that makes them real — `spec.md`:

- `add` records an item the human asked for. It is approved by being asked for.
- `collect` reads the proposals agents left in a round directory
  (`proposals/generator.json`, `proposals/evaluator.json`,
  `proposals/evaluator-<lens>.json`) and records each as *proposed*. An agent
  that could add to its own spec would be setting its own target, so a
  proposal goes nowhere until a human approves it.
- `decide` records the human's decision, and approving is not one thing. An
  item can be approved to be **built** (`--approve`), approved and **held**
  (`--hold`: wanted, but not in the next build), or approved to be **recorded**
  (`--record`: the build already does this, and the spec should say so). Only
  the first costs a sprint; the last costs one planner call and nothing else.
- `pending` writes the approved items that are not in the spec yet to
  `<sprint dir>/backlog-items.json`, before that sprint is contracted, each
  with its `mode` (`build` or `record`), and says whether any of them needs a
  sprint. Held items are not handed. The planner amends `spec.md` from that
  file.
- `specified` checks that the amended `spec.md` names every one of those items
  by id — and that no `record` item became a feature-ordering entry, which
  would cut a sprint for something already built — and only then records them
  as in the spec. From there an item is the sprint loop's and the final
  assessment's, like anything else the spec says.
- `list` says where every item stands. Nothing stores a status; it is derived
  from the log, so it cannot go stale.

The file is JSON Lines and append-only.

Usage:
    backlog.py add --text-file .harness/artifacts/backlog-item.txt
    backlog.py add --text "Export a session history as CSV"
    backlog.py collect .harness/sprints/03
    backlog.py list [--status proposed] [--json]
    backlog.py decide --approve BL-2 --record BL-5 --hold BL-6 --reject BL-3 [--note "…"]
    backlog.py pending --sprint 4 --out .harness/sprints/04/backlog-items.json
    backlog.py specified --file .harness/sprints/04/backlog-items.json
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

try:
    import fcntl
except ImportError:  # Windows: appends are still single write() calls
    fcntl = None

BACKLOG = os.path.join(".harness", "backlog.jsonl")
SPEC = os.path.join(".harness", "spec.md")
ITEM_ID = re.compile(r"^BL-[0-9]+$")
STATUS_ORDER = ("proposed", "held", "approved", "specified", "rejected")
DECISIONS = ("approved", "held", "rejected")
MODES = ("build", "record")
# Who may leave proposals in a round directory, by file name. A lens evaluator
# of a parallel evaluation writes its own file, so two lenses never share one.
PROPOSAL_FILE = re.compile(r"^(generator|evaluator(?:-[a-z0-9]+)?)\.json$")
MAX_TEXT = 4000
ENTRY_FIELDS = ("title", "text", "why", "assumption", "built")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fail(message):
    print(f"backlog: {message}", file=sys.stderr)
    return 1


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def harness_dir(project_dir):
    return os.path.join(project_dir, ".harness")


def require_run(project_dir):
    if not os.path.isfile(os.path.join(harness_dir(project_dir), "state.json")):
        return f"{harness_dir(project_dir)}/state.json does not exist — this is not a harness run"
    return None


def run_position(project_dir):
    """(phase, sprint, round) from state.json, each None when unavailable."""
    try:
        state = read_json(os.path.join(harness_dir(project_dir), "state.json"))
    except Exception:  # noqa: BLE001
        return None, None, None
    if not isinstance(state, dict):
        return None, None, None

    def int_or_none(value):
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    phase = state.get("phase") if isinstance(state.get("phase"), str) else None
    return phase, int_or_none(state.get("currentSprint")), int_or_none(state.get("currentRound"))


def fingerprint(text):
    """The same request, reworded only in case or spacing, is the same item."""
    normal = " ".join(str(text).casefold().split())
    return hashlib.sha1(normal.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- the log


def load_log(project_dir):
    """(items, decisions, specified lines), in the order they were written."""
    path = os.path.join(project_dir, BACKLOG)
    items, decisions, specified = [], [], []
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                kind = entry.get("kind")
                if kind == "item" and isinstance(entry.get("id"), str) and ITEM_ID.match(entry["id"]):
                    items.append(entry)
                elif kind == "decision" and isinstance(entry.get("id"), str):
                    decisions.append(entry)
                elif kind == "specified" and isinstance(entry.get("ids"), list):
                    specified.append(entry)
    return items, decisions, specified


def append_lines(project_dir, entries):
    """Append JSON lines in one write, under a lock where available."""
    if not entries:
        return
    path = os.path.join(project_dir, BACKLOG)
    data = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries).encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, data)
    finally:
        os.close(fd)


def next_id(items, taken=0):
    highest = max((int(i["id"][3:]) for i in items), default=0)
    return f"BL-{highest + 1 + taken}"


def backlog_state(project_dir):
    """One record per item, with the status the log supports.

    - `proposed`: an agent raised it and no human has decided.
    - `held`: a human approved it and said not yet. Nothing hands it to the
      planner until a later decision approves it.
    - `approved`: a human asked for it, or approved an agent's proposal, and it
      is not in `spec.md` yet. Its `mode` says what approving meant: `build`
      (the product has to change — a sprint) or `record` (the build already
      does it — the spec is brought up to date and nothing is built).
    - `specified`: the planner has written it into `spec.md`.
    - `rejected`: a human said no — or withdrew an item of their own.

    The last decision on an item wins. Once an item is specified no decision
    changes that: the spec is then the place to change it.
    """
    items, decisions, specified = load_log(project_dir)
    last_decision = {}
    for d in decisions:
        if d.get("decision") in DECISIONS:
            last_decision[d["id"]] = d
    in_spec = {}
    for s in specified:
        for item_id in s["ids"]:
            in_spec.setdefault(item_id, s)

    records = []
    for item in items:
        item_id = item["id"]
        decision = last_decision.get(item_id)
        if item_id in in_spec:
            status = "specified"
        elif decision is not None:
            status = decision["decision"]
        else:
            status = "approved" if item.get("source") == "human" else "proposed"
        record = {key: item.get(key) for key in ("id", "ts", "source", "lens", "title", "text", "why",
                                                 "assumption", "phase", "sprint", "round", "file")}
        record["built"] = item.get("built") if isinstance(item.get("built"), bool) else None
        record["status"] = status
        # What approving meant. A line written before 0.22.0 has no mode: it was
        # approved to be built, which is all approval could mean then.
        mode = decision.get("mode") if decision and decision.get("decision") == "approved" else None
        record["mode"] = (mode if mode in MODES else "build") if status in ("approved", "specified") else None
        record["decidedAt"] = decision.get("ts") if decision else None
        record["note"] = decision.get("note") if decision else None
        record["specifiedBeforeSprint"] = in_spec[item_id].get("sprint") if item_id in in_spec else None
        if item_id in in_spec and isinstance(in_spec[item_id].get("recorded"), list):
            record["mode"] = "record" if item_id in in_spec[item_id]["recorded"] else "build"
        record["fingerprint"] = item.get("fingerprint") or fingerprint(item.get("text") or "")
        records.append(record)
    return records


def count_state(records):
    return {status: sum(1 for r in records if r["status"] == status) for status in STATUS_ORDER}


def raised_where(record):
    if record["source"] == "human":
        return "human"
    who = (record["source"] or "agent").replace("harness-", "")
    if record.get("lens"):
        who += f" ({record['lens']} lens)"
    phase, sprint, round_ = record.get("phase"), record.get("sprint"), record.get("round")
    if str(phase or "").startswith("final"):
        where = f"final round {round_}" if round_ is not None else "final assessment"
    elif sprint is not None:
        where = f"sprint {sprint}" + (f" round {round_}" if round_ is not None else "")
    else:
        where = str(phase or "an unrecorded phase")
    return f"{who}, {where}"


# ---------------------------------------------------------------- add


def clean_text(value, limit=MAX_TEXT):
    """A non-empty string within the limit, stripped — or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and len(text) <= limit else None


def text_argument(inline, path, name):
    """The value of `--<name>` or of the file `--<name>-file` points at.

    A human's own words go through a file, not a shell argument: text holding a
    quote, a backtick or `$(…)` must reach the log as it was written, and must
    not be run. Returns (text or None, error or None).
    """
    if inline is not None and path is not None:
        return None, f"give --{name} or --{name}-file, not both"
    if path is None:
        return inline, None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"could not read {path}: {exc}"


def cmd_add(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    raw, error = text_argument(args.text, args.text_file, "text")
    if error:
        return fail(error)
    if raw is None:
        return fail("give the item with --text-file (or --text)")
    text = clean_text(raw)
    if text is None:
        return fail(f"the item must be a non-empty text of at most {MAX_TEXT} characters")
    title = clean_text(args.title, 200) if args.title is not None else None
    if args.title is not None and title is None:
        return fail("--title must be a non-empty string of at most 200 characters")

    records = backlog_state(project_dir)
    mark = fingerprint(text)
    for r in records:
        # A rejected item asked for again is a new request; anything else is the same one.
        if r["fingerprint"] == mark and r["status"] != "rejected":
            print(f"{r['id']} already records this ({r['status']}); nothing added.")
            return 0
    phase, sprint, round_ = run_position(project_dir)
    entry = {
        "kind": "item", "id": next_id(records), "ts": now_iso(), "source": "human",
        "title": title, "text": text, "why": None, "assumption": None,
        "phase": phase, "sprint": sprint, "round": round_, "fingerprint": mark,
    }
    append_lines(project_dir, [entry])
    print(f"{entry['id']} recorded and approved. It goes into spec.md before the next sprint is contracted — "
          "or, if the run is done, when /crystal-harness:build is next run.")
    return 0


# ---------------------------------------------------------------- collect


def round_dir_parts(project_dir, round_dir):
    """('sprints'|'final', 'NN') if `round_dir` is a round directory of this project, else None."""
    rel = os.path.relpath(os.path.abspath(os.path.join(project_dir, round_dir)), project_dir)
    parts = rel.replace(os.sep, "/").split("/")
    if len(parts) == 3 and parts[0] == ".harness" and parts[1] in ("sprints", "final") and parts[2].isdigit():
        return parts[1], parts[2]
    return None


def read_proposals(path):
    """(entries, problems) for one proposals file. A file with any problem yields no entries."""
    try:
        data = read_json(path)
    except Exception as exc:  # noqa: BLE001
        return [], [f"not readable as JSON ({type(exc).__name__})"]
    if not isinstance(data, dict) or not isinstance(data.get("proposals"), list):
        return [], ['must be an object with a "proposals" array']
    entries, problems = [], []
    for index, raw in enumerate(data["proposals"], 1):
        where = f"proposals[{index}]"
        if not isinstance(raw, dict):
            problems.append(f"{where} must be an object")
            continue
        unknown = sorted(set(raw) - set(ENTRY_FIELDS))
        if unknown:
            problems.append(f"{where} has unknown field(s): {', '.join(unknown)}")
        text = clean_text(raw.get("text"))
        if text is None:
            problems.append(f"{where}.text must be a non-empty string of at most {MAX_TEXT} characters: "
                            "what the spec should say")
        # A proposal with no evidence is a wish. The human deciding on it has to be
        # able to see what the agent saw.
        why = clean_text(raw.get("why"))
        if why is None:
            problems.append(f"{where}.why must be a non-empty string: what you saw that shows the gap")
        title = raw.get("title")
        if title is not None and clean_text(title, 200) is None:
            problems.append(f"{where}.title must be a non-empty string of at most 200 characters, or absent")
        assumption = raw.get("assumption")
        if assumption is not None and clean_text(assumption) is None:
            problems.append(f"{where}.assumption must be a non-empty string, or null")
        # Whether the build already does what `text` says. It is the proposer's
        # claim, shown to the human — who alone decides that nothing needs building.
        built = raw.get("built")
        if built is not None and not isinstance(built, bool):
            problems.append(f"{where}.built must be true, false, or absent: whether the build already "
                            "does what `text` says")
        if text is not None and why is not None:
            entries.append({
                "title": clean_text(title, 200) if title is not None else None,
                "text": text, "why": why,
                "assumption": clean_text(assumption) if assumption is not None else None,
                "built": built,
            })
    return ([], problems) if problems else (entries, [])


def cmd_collect(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    located = round_dir_parts(project_dir, args.round_dir)
    if located is None:
        return fail(f"{args.round_dir} is not a round directory (.harness/sprints/NN or .harness/final/NN) of this project")
    kind, number = located
    directory = os.path.join(project_dir, ".harness", kind, number, "proposals")
    names = sorted(os.listdir(directory)) if os.path.isdir(directory) else []

    records = backlog_state(project_dir)
    seen = {r["fingerprint"] for r in records}
    state_phase, _state_sprint, state_round = run_position(project_dir)
    phase = "final" if kind == "final" else (state_phase or "sprint")
    sprint = int(number) if kind == "sprints" else None
    round_ = int(number) if kind == "final" else state_round

    added, known, rejected = [], 0, []
    for name in names:
        match = PROPOSAL_FILE.match(name)
        rel = f".harness/{kind}/{number}/proposals/{name}"
        if not match:
            rejected.append(f"{rel}: not a name anybody writes — expected generator.json, evaluator.json "
                            "or evaluator-<lens>.json. Ignored.")
            continue
        entries, problems = read_proposals(os.path.join(directory, name))
        if problems:
            rejected.extend(f"{rel}: {p}" for p in problems)
            continue
        role, _, lens = match.group(1).partition("-")
        for entry in entries:
            mark = fingerprint(entry["text"])
            if mark in seen:
                known += 1
                continue
            seen.add(mark)
            added.append({
                "kind": "item", "id": next_id(records, len(added)), "ts": now_iso(),
                "source": f"harness-{role}", "lens": lens or None,
                **entry,
                "phase": phase, "sprint": sprint, "round": round_, "file": rel, "fingerprint": mark,
            })
    append_lines(project_dir, added)
    for line in rejected:
        print(f"REJECTED  {line}")
    for entry in added:
        print(f"{entry['id']} proposed by {entry['source']}: {entry['title'] or entry['text'][:80]}")
    print(f"{len(added)} proposal(s) recorded, {known} already known. A proposal waits for a human: "
          "/crystal-harness:backlog.")
    return 2 if rejected else 0


# ---------------------------------------------------------------- list


def cmd_list(args):
    project_dir = os.path.abspath(args.project_dir)
    records = backlog_state(project_dir)
    counts = count_state(records)
    shown = [r for r in records if args.status is None or r["status"] == args.status]
    if args.json:
        print(json.dumps({"counts": counts, "items": shown}, indent=2, ensure_ascii=False))
        return 0
    if not records:
        print(f"No backlog items recorded in {BACKLOG}.")
        return 0
    # The first line stands on its own: it is what a run prints when it ends.
    print(f"{len(records)} backlog item(s): {counts['proposed']} waiting for approval, "
          f"{counts['held']} approved and held, "
          f"{counts['approved']} approved and not yet in the spec, {counts['specified']} in the spec, "
          f"{counts['rejected']} rejected")
    headings = {
        "proposed": "Waiting for approval — an agent proposed it; nothing happens until a human decides",
        "held": "Held — approved, but not handed to any build until a human approves it again",
        "approved": "Approved — goes into spec.md before the next sprint is contracted, or at the next "
                    "/crystal-harness:build of a run that is done",
        "specified": "In the spec — the sprint loop and the final assessment own it from here",
        "rejected": "Rejected",
    }
    for status in STATUS_ORDER:
        group = [r for r in shown if r["status"] == status]
        if not group:
            continue
        print(f"\n{headings[status]}")
        for r in group:
            print(f"  {r['id']}  {raised_where(r)}" + (f" — {r['title']}" if r["title"] else ""))
            if r["mode"] == "record":
                print("     spec only: the build already does this; nothing is built for it")
            print(f"     {r['text']}")
            if r["why"]:
                print(f"     why: {r['why']}")
            if r["assumption"]:
                print(f"     meanwhile: {r['assumption']}")
            if status in ("proposed", "held") and r["source"] != "human":
                print("     the build already does this, its proposer says" if r["built"] is True
                      else "     the build does not do this yet, its proposer says" if r["built"] is False
                      else "     its proposer did not say whether the build already does this")
            if status == "specified" and r["specifiedBeforeSprint"] is not None:
                print(f"     written into spec.md before sprint {r['specifiedBeforeSprint']}")
            if status == "rejected" and r["note"]:
                print(f"     note: {r['note']}")
    return 0


# ---------------------------------------------------------------- decide


def cmd_decide(args):
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    groups = (("--approve", list(args.approve or []), "approved", "build"),
              ("--record", list(args.record or []), "approved", "record"),
              ("--hold", list(args.hold or []), "held", None),
              ("--reject", list(args.reject or []), "rejected", None))
    named = [item_id for _, ids, _, _ in groups for item_id in ids]
    if not named:
        return fail("name at least one item with --approve, --record, --hold or --reject")
    twice = sorted({i for i in named if named.count(i) > 1})
    if twice:
        return fail(f"{', '.join(twice)} named more than once — an item gets one decision")
    records = {r["id"]: r for r in backlog_state(project_dir)}
    errors = []
    for item_id in named:
        if item_id not in records:
            errors.append(f"{item_id} is not in the backlog")
        elif records[item_id]["status"] == "specified":
            errors.append(f"{item_id} is already in spec.md; a decision cannot change that — edit the spec, "
                          "or add a new item that says what should change")
    if errors:
        for line in errors:
            print(f"backlog: {line}", file=sys.stderr)
        return 1  # nothing is recorded unless every named item can be decided
    raw_note, error = text_argument(args.note, args.note_file, "note")
    if error:
        return fail(error)
    note = clean_text(raw_note) if raw_note is not None else None
    lines = []
    for _, ids, decision, mode in groups:
        for item_id in ids:
            line = {"kind": "decision", "ts": now_iso(), "id": item_id, "decision": decision, "note": note}
            if mode is not None:
                line["mode"] = mode
            lines.append(line)
    append_lines(project_dir, lines)
    for line in lines:
        said = {"build": "approved — to be built", "record": "approved — spec only, nothing is built"}.get(
            line.get("mode"), line["decision"])
        print(f"{line['id']} {said}")
        # Recording is safe only for what exists. Nothing re-verifies a recorded
        # item before the next assessment, so the human should hear when the
        # proposer never said the build does it.
        if line.get("mode") == "record" and records[line["id"]]["built"] is not True:
            print(f"NOTE  {line['id']}: nobody has said the build already does this. Recorded items are written "
                  "into spec.md and not built or checked; if the product does not do it, the next assessment "
                  "fails on it. Use --approve to have it built.")
    return 0


# ---------------------------------------------------------------- pending / specified


def cmd_pending(args):
    """Hand the planner the approved items that are not in the spec yet."""
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    items = [
        {key: r[key] for key in ("id", "mode", "source", "title", "text", "why", "assumption")}
        | {"raised": raised_where(r)}
        for r in backlog_state(project_dir) if r["status"] == "approved"
    ]
    needs_sprint = any(i["mode"] == "build" for i in items)
    if not items:
        if os.path.exists(args.out):
            os.remove(args.out)  # never leave an earlier list to be read as this one
        print(f"0 backlog item(s) to add to the spec before sprint {args.sprint}.")
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"sprint": args.sprint, "needsSprint": needs_sprint, "items": items}, f, indent=2,
                  ensure_ascii=False)
        f.write("\n")
    print(f"{len(items)} backlog item(s) to add to the spec before sprint {args.sprint}: "
          + ", ".join(f"{i['id']} ({i['mode']})" for i in items))
    # The second line is the one the caller branches on.
    print("needsSprint: true — at least one item has to be built." if needs_sprint else
          "needsSprint: false — every item is spec only: amend the spec and build nothing for them.")
    return 0


def feature_ordering(spec):
    """The text under the spec's "Feature ordering" heading, up to the next heading of its level or above."""
    lines = spec.splitlines()
    for start, line in enumerate(lines):
        match = re.match(r"^(#{1,6})\s+feature ordering\b", line.strip(), re.IGNORECASE)
        if match:
            level = len(match.group(1))
            body = []
            for following in lines[start + 1:]:
                if re.match(rf"^#{{1,{level}}}\s", following.strip()):
                    break
                body.append(following)
            return "\n".join(body)
    return ""


def cmd_specified(args):
    """Record that the planner wrote the handed items into spec.md — once the spec names each."""
    project_dir = os.path.abspath(args.project_dir)
    problem = require_run(project_dir)
    if problem:
        return fail(problem)
    try:
        handed = read_json(args.file)
        ids = [i["id"] for i in handed["items"]]
        record_ids = [i["id"] for i in handed["items"] if i.get("mode") == "record"]
        sprint = handed.get("sprint")
    except Exception as exc:  # noqa: BLE001
        return fail(f"could not read {args.file}: {exc}")
    if not ids or not all(isinstance(i, str) and ITEM_ID.match(i) for i in ids):
        return fail(f"{args.file} lists no backlog items")
    try:
        with open(os.path.join(project_dir, SPEC), "r", encoding="utf-8") as f:
            spec = f.read()
    except OSError as exc:
        return fail(f"could not read {SPEC}: {exc}")

    # The planner is told to name each item by id where the spec takes it up. An
    # id the spec never mentions is an item nobody can show was written in.
    missing = [i for i in ids if not re.search(rf"\b{re.escape(i)}\b", spec)]
    if missing:
        for item_id in missing:
            print(f"{item_id} is not named anywhere in {SPEC}. Every handed item must be written into the "
                  "spec and named by its id — a `build` item in the feature-ordering entry that covers it, "
                  "a `record` item in its Amendments line.")
        return 2
    # A `record` item is something the build already does. A feature-ordering
    # entry for it would have a sprint cut to build what exists.
    ordering = feature_ordering(spec)
    ordered = [i for i in record_ids if re.search(rf"\b{re.escape(i)}\b", ordering)]
    if ordered:
        for item_id in ordered:
            print(f"{item_id} is a `record` item and is named under \"Feature ordering\" in {SPEC}. The build "
                  "already does it: write it into the sections it belongs in and under Amendments, and add no "
                  "feature-ordering entry for it.")
        return 2
    records = {r["id"]: r for r in backlog_state(project_dir)}
    fresh = [i for i in ids if records.get(i, {}).get("status") != "specified"]
    unknown = [i for i in fresh if i not in records]
    if unknown:
        return fail(f"{', '.join(unknown)} not in the backlog")
    if fresh:
        append_lines(project_dir, [{"kind": "specified", "ts": now_iso(), "ids": fresh, "sprint": sprint,
                                    "recorded": [i for i in fresh if i in record_ids]}])
    print(f"{len(fresh)} backlog item(s) recorded as in the spec: {', '.join(fresh) if fresh else 'none new'}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="crystal-harness backlog")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add", help="record an item the human asked for")
    p.add_argument("--text", default=None)
    p.add_argument("--text-file", default=None, help="a file holding the item's text, verbatim")
    p.add_argument("--title", default=None)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("collect", help="record the proposals agents left in a round directory")
    p.add_argument("round_dir", help=".harness/sprints/NN or .harness/final/NN")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("list", help="where every item stands")
    p.add_argument("--status", choices=STATUS_ORDER, default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("decide", help="record the human's decision on items")
    p.add_argument("--approve", nargs="*", default=[], help="approve to be built: a sprint builds it")
    p.add_argument("--record", nargs="*", default=[],
                   help="approve as spec only: the build already does it, the spec is amended, nothing is built")
    p.add_argument("--hold", nargs="*", default=[], help="approve but keep out of every build until approved again")
    p.add_argument("--reject", nargs="*", default=[])
    p.add_argument("--note", default=None)
    p.add_argument("--note-file", default=None, help="a file holding the human's reason, verbatim")
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("pending", help="write the approved items that are not in the spec yet")
    p.add_argument("--sprint", type=int, required=True, help="the sprint about to be contracted")
    p.add_argument("--out", required=True)
    p.add_argument("--project-dir", default=os.getcwd())
    p = sub.add_parser("specified", help="record handed items as in the spec, once spec.md names each")
    p.add_argument("--file", required=True, help="the file `pending` wrote")
    p.add_argument("--project-dir", default=os.getcwd())
    args = parser.parse_args()
    commands = {"add": cmd_add, "collect": cmd_collect, "list": cmd_list, "decide": cmd_decide,
                "pending": cmd_pending, "specified": cmd_specified}
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
