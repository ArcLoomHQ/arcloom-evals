"""Domain-owned fixtures, grading and version decisions outside the agent runtime."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Callable

from arcloom import TreeLimits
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

    def __init__(self, cases, choices, *, baseline, domain, limits=Limits(), tree_limits=TreeLimits(), repeats=1):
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
        self.versions = {digest([self.dataset, baseline]): baseline}
        self.base = self.current = next(iter(self.versions))
        self.lineage = []
        self.closed = False
        self.search = []

    def _run(self, option, split):
        from dataclasses import replace
        from arcloom import RunControl
        rows = []
        for case in self.cases:
            if case.split != split:
                continue
            for iteration in range(self.repeats):
                events = []
                began = perf_counter()
                with case.fixture() as environment:
                    profile = environment.profile(self.choices[option])
                    profile = replace(profile, limits=self.limits, tree_limits=self.tree_limits)
                    host = profile.build(events.append)
                    result = host.run(case.task, control=RunControl())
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
        if option not in self.choices:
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
            self.versions[candidate] = option
            self.current = candidate
        return decision

    def rollback(self, version):
        self._open()
        if version not in self.versions:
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
