"""Deterministic fault points for single-threaded synthetic test fixtures."""

from arcloom.contracts import ModelFailure, ToolFailure


class Fault:
    """Wrap exactly one boundary. Use a fresh instance per sample and synthetic data only."""

    def __init__(self, kind, *, at=1):
        if kind not in ("cancel", "disconnect", "duplicate", "lost_receipt", "rate_limit", "revoke"):
            raise ValueError("Unknown fault")
        if type(at) is not int or at <= 0:
            raise ValueError("Expected a positive occurrence")
        self.kind, self.at = kind, at
        self.calls = 0
        self.events = []

    def invoke(self, operation, *, control=None, revoke=None):
        """Wrap a fake transport, idempotent receiver, write or authorization check."""
        self.calls += 1
        if self.calls != self.at:
            return operation()
        if self.kind in ("lost_receipt", "duplicate"):
            operation()
            self.events.append((self.calls, self.kind, "after"))
            if self.kind == "lost_receipt":
                raise ToolFailure("receipt_unknown")
            return operation()
        self.events.append((self.calls, self.kind, "before"))
        if self.kind == "cancel":
            if control is None:
                raise ValueError("Supply the active control")
            control.cancel(source="supervisor")
            control.check()
        if self.kind == "revoke":
            if not callable(revoke):
                raise ValueError("Supply a revocation action")
            revoke()
            return operation()
        raise ModelFailure("http_429" if self.kind == "rate_limit" else "transport_error")


def failure_position(row):
    """Identify the first error/rejection in an Evaluation row, distinguishing recovered calls."""
    for position, event in enumerate(row["trace"], 1):
        if event["kind"] in ("tool_rejected", "tool_failed", "tool_aborted", "model_failed",
                              "model_interrupted", "context_revoked", "component_error"):
            return {"position": position, "kind": event["kind"], "code": event.get("code"),
                    "passed": row["passed"]}
    if not row["passed"]:
        return {"position": None, "kind": "result", "code": row["status"], "passed": False}
    return None
