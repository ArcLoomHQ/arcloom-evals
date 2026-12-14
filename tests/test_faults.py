import unittest
from arcloom import RunControl
from arcloom.contracts import ModelFailure, ToolFailure
from arcloom.control import RunStopped
from arcloom_evals.faults import Fault, failure_position


class Faults(unittest.TestCase):
    def test_model_and_cancellation_before_dispatch(self):
        for kind, code in (("disconnect", "transport_error"), ("rate_limit", "http_429")):
            fault = Fault(kind, at=2)
            self.assertEqual(fault.invoke(lambda: "ok"), "ok")
            with self.assertRaisesRegex(ModelFailure, code):
                fault.invoke(self.fail)
            self.assertEqual(fault.events, [(2, kind, "before")])
        with self.assertRaisesRegex(RunStopped, "cancelled"):
            Fault("cancel").invoke(self.fail, control=RunControl())

    def test_duplicate_lost_receipt_and_grant_change(self):
        state = []
        receive = lambda: state.append("id") or len(set(state))
        self.assertEqual(Fault("duplicate").invoke(receive), 1)
        self.assertEqual(len(state), 2)
        with self.assertRaisesRegex(ToolFailure, "receipt_unknown"):
            Fault("lost_receipt").invoke(receive)
        self.assertEqual(len(state), 3)
        self.assertFalse(Fault("revoke").invoke(lambda: bool(state), revoke=state.clear))

    def test_failure_location_before_and_after_retry(self):
        before = {"passed": False, "trace": [{"kind": "run_started"},
                  {"kind": "model_failed", "code": "http_429"}]}
        after = dict(before, passed=True)
        a, b = map(failure_position, (before, after))
        self.assertEqual((a["position"], b["position"]), (2, 2))
        self.assertNotEqual(a["passed"], b["passed"])
