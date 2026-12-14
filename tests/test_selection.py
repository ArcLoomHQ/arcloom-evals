from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest

from arcloom import Profile
from arcloom.contracts import Reply, Task
from arcloom_evals import Case, Evaluation, save


class Fixture:
    def __init__(self):
        self.ran = False

    def profile(self, value):
        env = self
        class Strategy:
            name = "example-" + value
            def step(self, run, stage):
                if env.ran:
                    raise AssertionError("Shared mutable fixture")
                env.ran = True
                return Reply("yes" if run.task.task_id in value else "no")
        return Profile(value, strategy=Strategy())


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.seen = []
        @contextmanager
        def fixture():
            yield Fixture()
        def grade(env, result):
            self.seen.append(result.state.task.task_id)
            return result.answer == "yes", {"executed":env.ran}
        self.cases = [Case(Task(key, key), split, fixture, grade)
                      for key,split in zip("abcde", ("dev","validation","validation","validation","test"))]
        self.exp = Evaluation(self.cases, {"base":"b","better":"bcde","tradeoff":"cd","flat":"b"},
                              baseline="base", domain="demo")

    def test_frozen_test_and_lineage(self):
        self.exp.develop()
        self.assertFalse(self.exp.propose("tradeoff").accepted)
        self.assertEqual(self.exp.lineage[-1].regressions, (("b",0),))
        self.assertTrue(self.exp.propose("better").accepted)
        self.assertNotIn("e", self.seen)
        report = self.exp.finalize()
        self.assertEqual(report["summary"]["passed"], 1)
        self.assertEqual(self.seen.count("e"), 2)
        with self.assertRaises(RuntimeError):
            self.exp.propose("flat")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.json"
            save(report, path)
            with self.assertRaises(FileExistsError):
                save(report, path)

    def test_allowlist_and_rollback(self):
        with self.assertRaises(ValueError):
            self.exp.propose("change-grader")
        denied = self.exp.propose("flat")
        with self.assertRaises(ValueError):
            self.exp.rollback(denied.candidate)
        self.exp.propose("better")
        self.exp.rollback(self.exp.base)
        self.assertEqual(self.exp.current, self.exp.base)

    def test_duplicate_input(self):
        with self.assertRaises(ValueError):
            Evaluation(self.cases + [self.cases[-1]], {"a":1}, baseline="a", domain="x")
