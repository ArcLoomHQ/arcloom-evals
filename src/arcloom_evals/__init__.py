"""Domain-owned fixtures, grading and version decisions outside the agent runtime."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Callable

from arcloom import RunControl, TreeLimits
from arcloom.contracts import Limits, Task


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class Case:
    task: Task
    split: str
    fixture: Callable
    grade: Callable
    revision: str = "1"


@dataclass(frozen=True)
class ControlPolicy:
    """Trusted per-task control factory. Change the revision when the grants change."""

    revision: str
    create: Callable[[Task], RunControl]

    def __post_init__(self):
        if not isinstance(self.revision, str) or not self.revision.strip() or not callable(self.create):
            raise ValueError("Expected a versioned control factory")


@dataclass(frozen=True)
class Version:
    parent: str
    option: str
    candidate: str
    dataset: str
    validation: tuple
    regressions: tuple
    accepted: bool
    reason: str


class Evaluation:
    """The caller supplies trusted fixtures and an allowlist, never executable candidate code."""

    def __init__(self, cases, choices, *, baseline, domain, limits=Limits(), tree_limits=TreeLimits(), repeats=1, controls=None):
        self.cases = tuple(cases)
        ids = [case.task.task_id for case in self.cases]
        requests = [" ".join(c.task.request.casefold().split()) for c in self.cases]
        if len(set(ids)) != len(ids) or len(requests) != len(set(requests)):
            raise ValueError("Duplicate task ID or request across splits")
        if {c.split for c in self.cases} != {"dev", "validation", "test"}:
            raise ValueError("Provide all three disjoint splits")
        if (not domain or baseline not in choices or any(not isinstance(name, str) or not name
                for name in choices) or type(repeats) is not int or repeats < 1):
            raise ValueError("Invalid experiment settings")
        self.domain = domain
        self.limits, self.tree_limits, self.repeats = limits, tree_limits, repeats
        self.choices = dict(choices)
        self.dataset = digest([domain, [(case.split, asdict(case.task), case.revision)
                                        for case in self.cases], asdict(limits),
                               asdict(tree_limits) if tree_limits else None, repeats])
        if controls is not None and not isinstance(controls, ControlPolicy):
            raise TypeError("Expected a ControlPolicy")
        self.controls = controls
        if controls is not None:
            self.dataset = digest([self.dataset, "controls", controls.revision])
        self.versions = {digest([self.dataset, baseline]): baseline}
        self.base = self.current = next(iter(self.versions))
        self.lineage = []
        self.closed = False
        self.search = []
        self.shadows = []
        self.disabled = set()
        self._parents = {}

    def _run(self, option, split, *, cases=None):
        from dataclasses import replace
        rows = []
        for case in self.cases if cases is None else cases:
            if case.split != split:
                continue
            for iteration in range(self.repeats):
                events = []
                began = perf_counter()
                with case.fixture() as environment:
                    profile = environment.profile(self.choices[option])
                    profile = replace(profile, limits=self.limits, tree_limits=self.tree_limits)
                    host = profile.build(events.append)
                    control = RunControl() if self.controls is None else self.controls.create(case.task)
                    if not isinstance(control, RunControl):
                        raise TypeError("A policy must return a fresh RunControl")
                    result = host.run(case.task, control=control)
                    passed, evidence = case.grade(environment, result)
                    if type(passed) is not bool or not isinstance(evidence, dict):
                        raise TypeError("A grader must return a bool and JSON evidence")
                    identity = host.fingerprint
                    rows.append({
                        "task": case.task.task_id, "sample": iteration, "source": case.revision,
                        "run": result.run_id, "profile": profile.name, "implementation": identity,
                        "status": result.status, "passed": passed, "evidence": json.loads(json.dumps(evidence)),
                        "steps": result.tree_steps, "tool_calls": result.tree_tool_calls,
                        "tokens": result.tree_tokens, "missing_usage": result.missing_usage,
                        "elapsed_ms": round(1000*(perf_counter()-began), 3),
                        "effects": list(result.effects),
                        "trace": [{"run": e.run_id, "seq": e.sequence, "kind": e.kind,
                                   "code": e.details.get("code"), "tool": e.details.get("tool")}
                                  for e in events],
                    })
        return rows

    def _open(self):
        if self.closed:
            raise RuntimeError("Held-out cases already evaluated. Start a new experiment with fresh cases.")

    def develop(self):
        self._open()
        return self._run(self.versions[self.current], "dev")

    def propose(self, option):
        self._open()
        if option not in self.choices or option in self.disabled:
            raise ValueError("Candidate is outside the approved search space")
        before = self._run(self.versions[self.current], "validation")
        after = self._run(option, "validation")
        self.search.extend((before, after))
        scores = (sum(r["passed"] for r in before), sum(r["passed"] for r in after))
        losses = tuple((a["task"], a["sample"]) for a, b in zip(before, after)
                       if a["passed"] and not b["passed"])
        accepted = scores[1] > scores[0] and not losses
        candidate = digest([self.current, option, self.dataset])
        decision = Version(self.current, option, candidate, self.dataset, scores, losses, accepted,
                           "regression" if losses else "improved" if accepted else "no_improvement")
        self.lineage.append(decision)
        if accepted:
            self._parents[candidate] = self.current
            self.versions[candidate] = option
            self.current = candidate
        return decision

    def shadow(self, cases, *, authorize):
        """Compare an accepted option to its parent on fresh authorized sandbox cases.

        Only use independent test fixtures. This method does not redirect production traffic.
        A regression withdraws the option and restores the immediate parent.
        """
        self._open()
        candidate = self.current
        if candidate not in self._parents:
            raise ValueError("Select an improved candidate first")
        parent = self._parents[candidate]
        if self.versions[parent] in self.disabled:
            raise ValueError("Parent is disabled")
        batch = tuple(cases)
        if not batch or any(case.split != "shadow" for case in batch):
            raise ValueError("Expected fresh shadow cases")
        known = {case.task.task_id for case in self.cases}
        requests = {" ".join(c.task.request.casefold().split()) for c in self.cases}
        for case in batch:
            key = case.task.task_id
            text = " ".join(case.task.request.casefold().split())
            if key in known or text in requests:
                raise ValueError("Shadow cases must be disjoint")
            known.add(key)
            requests.add(text)
        if not callable(authorize) or authorize(parent, candidate, batch) is not True:
            raise PermissionError("Shadow evaluation denied")
        base = self._run(self.versions[parent], "shadow", cases=batch)
        trial = self._run(self.versions[candidate], "shadow", cases=batch)
        losses = [a["task"] for a, b in zip(base, trial) if a["passed"] and not b["passed"]]
        if losses:
            self.disabled.add(self.versions[candidate])
            self.rollback(parent)
        record = {"parent": parent, "candidate": candidate, "regressions": losses,
                  "reverted": bool(losses), "before": base, "after": trial,
                  "dataset": digest([(asdict(c.task), c.revision) for c in batch])}
        self.shadows.append(record)
        return record

    def rollback(self, version):
        self._open()
        if version not in self.versions or self.versions[version] in self.disabled:
            raise ValueError("Cannot activate an unaccepted version")
        self.lineage.append(Version(self.current, self.versions[version], version, self.dataset,
                                    (), (), True, "rollback"))
        self.current = version

    def finalize(self):
        self._open()
        self.closed = True
        before = self._run(self.versions[self.base], "test")
        after = self._run(self.versions[self.current], "test")
        return {"domain": self.domain, "dataset": self.dataset, "baseline": self.base, "selected": self.current,
                "lineage": [asdict(d) for d in self.lineage], "search": self.search,
                "shadows": self.shadows, "disabled": sorted(self.disabled),
                "baseline_test": before, "selected_test": after, "summary": summary(after)}


def summary(rows):
    if not rows:
        raise ValueError("No evaluation rows")
    return {"passed": sum(r["passed"] for r in rows), "total": len(rows),
            "median_ms": median(r["elapsed_ms"] for r in rows),
            **{field: sum(row[field] for row in rows)
               for field in ("steps", "tool_calls", "tokens", "missing_usage")}}


def save(report, path):
    """Persist a new evidence file, never overwrite an existing evaluation."""
    with Path(path).open("x", encoding="utf8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
