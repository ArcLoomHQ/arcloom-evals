from contextlib import contextmanager
import unittest

from arcloom import Managed, Profile, RunControl
from arcloom.contracts import Task
from arcloom.managed import Service
from arcloom.ports import Call, Driver, Finish, Value
from arcloom_evals import Case, ControlPolicy, Evaluation


KEY = "record.read@1"


def run_set(controls=None):
    def advance(view):
        return Finish(view.previous.text) if view.previous else Call(KEY, view.request, "finish")

    class Fixture:
        def profile(self, option):
            driver = Driver("query", option, (KEY,), (), advance)
            service = Service(KEY, lambda run, arg: Value("record", arg))
            return Profile("demo", strategy=Managed(driver, [service], scope="a", policy="v1",
                                                     deliver=lambda run, view, answer: answer == view.request))

    @contextmanager
    def fixture():
        yield Fixture()

    def grade(env, result):
        return result.answer == result.state.task.request, {}

    cases = [Case(Task(split, split), split, fixture, grade) for split in ("dev", "validation", "test")]
    return Evaluation(cases, {"base": "a", "other": "b"}, baseline="base", domain="test",
                      repeats=2, controls=controls)


class ControlTests(unittest.TestCase):
    def test_same_grants_and_fresh_controls_for_every_plan_and_split(self):
        created = []

        def control(task):
            value = RunControl(authorize=lambda kind, key: kind == "service" and key == KEY)
            created.append((task.task_id, value))
            return value

        experiment = run_set(ControlPolicy("policy-v1", control))
        self.assertTrue(all(r["passed"] for r in experiment.develop()))
        self.assertEqual(experiment.propose("other").validation, (2, 2))
        self.assertEqual([s for s, _ in created], ["dev"] * 2 + ["validation"] * 4)
        self.assertEqual(experiment.finalize()["summary"]["passed"], 2)
        self.assertEqual(len({id(c) for _, c in created}), 10)
        self.assertTrue(all(c.stopped.is_set() for _, c in created))

    def test_missing_or_invalid_controls_fail_closed(self):
        self.assertEqual(run_set().develop()[0]["status"], "service_denied")
        with self.assertRaises(TypeError):
            run_set(ControlPolicy("wrong", lambda task: None)).develop()
        shared = RunControl()
        with self.assertRaises(ValueError):
            run_set(ControlPolicy("bad", lambda task: shared)).develop()

    def test_policy_revision_participates_in_dataset_identity(self):
        a = run_set(ControlPolicy("v1", lambda task: RunControl()))
        b = run_set(ControlPolicy("v2", lambda task: RunControl()))
        self.assertNotEqual(a.dataset, b.dataset)
        self.assertNotEqual(a.dataset, run_set().dataset)
        with self.assertRaises(ValueError):
            ControlPolicy("", lambda task: RunControl())
