"""Compare a single allowed change in two domains. No credentials or external data."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from arcloom.contracts import Task, ToolFailure
from arcloom.runtime import NO_RETRY
from arcloom_documents import DOCUMENT_PROFILE
from arcloom_retry import RETRY_TRANSIENT
from arcloom_shipping import SHIPPING_PROFILE
from arcloom_evals import Case, Evaluation, save, summary


class Service:
    def __init__(self, original, timeout):
        self.original = original
        self.timeout = timeout
        self.calls = 0

    def profile(self, policy):
        source = self.original.tools[0]
        def perform(args, invocation):
            self.calls += 1
            if self.timeout and self.calls == 1:
                raise ToolFailure("timeout", retryable=True)
            return source.execute(args, invocation)
        return replace(self.original, tools=(replace(source, execute=perform, effect="read"),),
                       retry_policy=policy)


def case(profile, split, key, text, expected, timeout):
    @contextmanager
    def reset():
        yield Service(profile, timeout)

    def grade(service, result):
        answer_ok = result.status == "completed" and expected in (result.answer or "")
        evidence = [item.result for item in result.state.history if getattr(item, "result", None)]
        if profile is DOCUMENT_PROFILE:
            verified = any(p["id"] == expected for item in evidence for p in item["matches"])
        else:
            verified = any(item["order_id"] in text and item["status"] == expected for item in evidence)
        return answer_ok and verified, {"observed": verified, "attempts": service.calls}

    return Case(Task(key, text), split, reset, grade, revision="fixture-1-" + str(timeout))


def experiment(profile):
    orders = [
        ("Track ORD-1001", "in transit"), ("Check ORD-1002", "delivered"),
        ("Where is ORD-1001?", "in transit"), ("Has ORD-1002 arrived?", "delivered"),
    ]
    documents = [
        ("unopened", "returns#1"), ("standard shipping", "shipping#1"),
        ("unopened items", "returns#1"), ("five business days", "shipping#1"),
    ]
    inputs = documents if profile is DOCUMENT_PROFILE else orders
    splits = ("dev", "validation", "validation", "test")
    cases = [case(profile, splits[i], str(i), text, expected, i != 2)
             for i, (text, expected) in enumerate(inputs)]
    return Evaluation(cases, {"off": NO_RETRY, "retry": RETRY_TRANSIENT},
                      baseline="off", domain=profile.name)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for profile in (SHIPPING_PROFILE, DOCUMENT_PROFILE):
            evaluation = experiment(profile)
            dev = evaluation.develop()
            assert any(t["code"] == "timeout" for t in dev[0]["trace"])
            candidate = evaluation.propose("retry")
            report = evaluation.finalize()
            save(report, Path(folder) / (profile.name + ".json"))
            print(profile.name, candidate.validation, candidate.accepted,
                  summary(report["baseline_test"])["passed"], report["summary"]["passed"])
