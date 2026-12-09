"""What `.harness/config.json` asks of a round — resolved in one place.

Three settings decide how long a sprint takes, and each used to be read by
whoever needed it, in prose:

- `harness.browserVerification` — `true`, `false`, or `"final"`. `"final"` means
  the browser is used where it pays for itself: the final assessment drives the
  interface through Playwright, and sprint QA grades headless. Every reader has
  to agree on which rounds that is, so `browser_wanted` is the only place that
  decides it.
- `harness.contractReview` — `false` means a sprint contract is checked by
  `validate_contract.py` and reviewed by nobody.
- `harness.agentOptions` — the effort and model each step's agent is spawned
  with, when that is not what the agent's definition says. Drafting a contract
  does not need the effort a build does; the defaults below say so, and a
  project can say otherwise per step.

A setting that cannot be read is an error, never a default: a misspelt
`browserVerification` that quietly became "no browser" is exactly the silent loss
of coverage the verification modes exist to prevent.

Imported by round.py and merge_verdicts.py, which are run as files, so it is
found beside them without any path set-up.
"""

import json
import os

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The steps of a run that spawn an agent whose options a project may set.
STEPS = ("contract", "contractReview", "build", "revision", "sprintQa", "finalQa")
OPTION_KEYS = ("effort", "model")
# Where no project has said otherwise. A step that is not here runs as its
# agent's definition says. Contract work is short, structured writing against a
# spec that already exists; it is not where a run's quality is decided, and at
# the generator's own effort it was costing every sprint the time of a build step.
DEFAULT_OPTIONS = {
    "contract": {"effort": "high"},
    "contractReview": {"effort": "medium"},
}
ROUND_KINDS = ("sprint", "final")


class ConfigError(Exception):
    """`config.json` cannot be used as it stands. `str()` is a sentence for the human."""


def read_harness(project_dir):
    """The `harness` object of `.harness/config.json`. Raises ConfigError."""
    path = os.path.join(project_dir, ".harness", "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
    except FileNotFoundError as exc:
        raise ConfigError(f"{path} does not exist — run /crystal-harness:init first") from exc
    except Exception as exc:  # noqa: BLE001
        raise ConfigError(f"{path} could not be read as JSON ({type(exc).__name__})") from exc
    harness = config.get("harness") if isinstance(config, dict) else None
    if not isinstance(harness, dict):
        raise ConfigError(f"{path} has no `harness` object")
    return harness


def browser_setting(harness):
    """`harness.browserVerification` as True, False or "final". Raises ConfigError."""
    value = harness.get("browserVerification", False)
    if value is True or value is False or value == "final":
        return value
    raise ConfigError(
        f"harness.browserVerification is {json.dumps(value)}; it must be true, false or \"final\" "
        "(the browser in the final assessment only)"
    )


def browser_wanted(harness, kind):
    """Whether a round of this kind — "sprint" or "final" — is to use the browser."""
    if kind not in ROUND_KINDS:
        raise ValueError(f"kind must be one of {ROUND_KINDS}, not {kind!r}")
    value = browser_setting(harness)
    return kind == "final" if value == "final" else value


def contract_review(harness):
    """Whether an evaluator reviews each sprint contract. Raises ConfigError."""
    value = harness.get("contractReview", True)
    if not isinstance(value, bool):
        raise ConfigError(f"harness.contractReview is {json.dumps(value)}; it must be true or false")
    return value


def all_agent_options(harness):
    """{step: {"effort": …, "model": …}} for every step, defaults applied. Raises ConfigError.

    A project's entry is merged over the default for that step; `null` for a key
    removes it, which is how a project says "as the agent's definition has it".
    """
    configured = harness.get("agentOptions", {})
    if configured is None:
        configured = {}
    if not isinstance(configured, dict):
        raise ConfigError("harness.agentOptions must be an object keyed by step")
    unknown = sorted(set(configured) - set(STEPS))
    if unknown:
        raise ConfigError(
            f"harness.agentOptions names {', '.join(unknown)}; the steps are {', '.join(STEPS)}"
        )
    resolved = {}
    for step in STEPS:
        options = dict(DEFAULT_OPTIONS.get(step, {}))
        entry = configured.get(step, {})
        if entry is None:
            entry = {}
        if not isinstance(entry, dict):
            raise ConfigError(f"harness.agentOptions.{step} must be an object")
        for key, value in entry.items():
            if key not in OPTION_KEYS:
                raise ConfigError(
                    f"harness.agentOptions.{step}.{key} is not an option; the options are {', '.join(OPTION_KEYS)}"
                )
            if value is None:
                options.pop(key, None)
            elif key == "effort" and value not in EFFORTS:
                raise ConfigError(
                    f"harness.agentOptions.{step}.effort is {json.dumps(value)}; it must be one of {', '.join(EFFORTS)}"
                )
            elif not isinstance(value, str) or not value.strip():
                raise ConfigError(f"harness.agentOptions.{step}.{key} must be a non-empty string or null")
            else:
                options[key] = value
        resolved[step] = options
    return resolved


def resolve(project_dir):
    """Everything an orchestrating command needs to know before it spawns anyone."""
    harness = read_harness(project_dir)
    return {
        "browserVerification": browser_setting(harness),
        "browser": {kind: browser_wanted(harness, kind) for kind in ROUND_KINDS},
        "contractReview": contract_review(harness),
        "agentOptions": all_agent_options(harness),
    }
