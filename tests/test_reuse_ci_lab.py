import unittest

from reuse_ci_lab import gate_verdict, plan_reuse


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.identity = {
            "repository": "owner/lab",
            "pr": 76,
            "head": "fork-head",
            "base": "base",
            "source": "tested-merge",
            "run": 42,
        }
        self.plan = {"identity": self.identity, "attempt": 2, "contracts": {
            "core": "core-contract-digest",
            "cli-unit": "cli-contract-digest",
        }}
        self.receipts = [
            {"identity": self.identity, "attempt": 1, "contract": contract,
             "digest": digest, "result": "success"}
            for contract, digest in self.plan["contracts"].items()
        ]
        self.handoff = {"identity": self.identity, "from_attempt": 1,
                        "to_attempt": 2, "receipts": self.receipts}

    def test_carries_both_exactly_matched_passing_results(self):
        self.assertEqual(plan_reuse(self.plan, self.handoff), ["cli-unit", "core"])

    def test_missing_handoff_runs_both_contracts_again(self):
        self.assertEqual(plan_reuse(self.plan, None), [])

    def test_changed_source_or_wrong_attempt_runs_both_again(self):
        changed_plan = {**self.plan, "identity": {**self.identity, "source": "changed"}}
        old_plan = {**self.plan, "attempt": 3}
        self.assertEqual(plan_reuse(changed_plan, self.handoff), [])
        self.assertEqual(plan_reuse(old_plan, self.handoff), [])

    def test_failed_or_duplicate_result_is_not_reused(self):
        self.receipts[0]["result"] = "failure"
        self.assertEqual(plan_reuse(self.plan, self.handoff), ["cli-unit"])
        self.receipts.append(self.receipts[1])
        self.assertEqual(plan_reuse(self.plan, self.handoff), [])

    def test_changed_contract_definition_runs_only_that_contract_again(self):
        changed = {**self.plan, "contracts": {**self.plan["contracts"], "core": "new"}}
        self.assertEqual(plan_reuse(changed, self.handoff), ["cli-unit"])

    def test_reuse_cannot_replace_an_approved_check_that_failed(self):
        self.assertEqual(gate_verdict(["cli-unit", "core"], "skipped", "skipped", "failure"), "failure")

    def test_missing_handoff_requires_both_fresh_results(self):
        self.assertEqual(gate_verdict([], "success", "success", "success"), "success")
        self.assertEqual(gate_verdict([], "success", "skipped", "success"), "failure")

    def test_green_automatic_checks_still_wait_for_authorization(self):
        self.assertEqual(gate_verdict([], "success", "success", "skipped"), "waiting")


if __name__ == "__main__":
    unittest.main()
