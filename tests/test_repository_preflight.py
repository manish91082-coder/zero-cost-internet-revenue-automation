import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from zcira_control.policy import CANONICAL_REPO, PROJECT_ID
from zcira_control.repository_preflight import evaluate_repository_setup_preflight
from zcira_control.policy import PolicyError

NOW = datetime(2026, 11, 30, 4, 0, tzinfo=timezone.utc)
MAIN_SHA = "a" * 40
LEDGER_SHA = "b" * 40


def make_snapshot():
    return {
        "project_id": PROJECT_ID,
        "canonical_repository": CANONICAL_REPO,
        "repository": {
            "full_name": CANONICAL_REPO,
            "visibility": "public",
            "default_branch": "main",
            "archived": False,
        },
        "branches": [
            {"name": "main", "sha": MAIN_SHA, "protected": True},
            {"name": "evidence-ledger", "sha": LEDGER_SHA, "protected": True},
        ],
        "rulesets": [
            {
                "name": "global-branch-creation-owner-only",
                "target": "*",
                "enforcement": "active",
                "rules": ["restrict_creations"],
                "bypass_actor_roles": ["repository_admins"],
            },
            {
                "name": "main-code-owner-only",
                "target": "main",
                "enforcement": "active",
                "rules": [
                    "restrict_updates", "require_pull_request", "require_status_checks",
                    "block_force_pushes", "restrict_deletions",
                ],
                "bypass_actor_roles": ["repository_admins"],
            },
            {
                "name": "ledger-publisher-only-updates",
                "target": "evidence-ledger",
                "enforcement": "active",
                "rules": ["restrict_updates"],
                "bypass_actor_roles": ["publisher_github_app"],
            },
            {
                "name": "ledger-history-immutability",
                "target": "evidence-ledger",
                "enforcement": "active",
                "rules": ["block_force_pushes", "restrict_deletions"],
                "bypass_actor_roles": [],
            },
            {
                "name": "tag-creation-owner-only",
                "target": "*",
                "enforcement": "active",
                "rules": ["restrict_creations", "restrict_updates", "restrict_deletions"],
                "bypass_actor_roles": ["repository_admins"],
            },
        ],
        "apps": {
            "publisher": {
                "installed": True,
                "repository_selection": "ONLY_ZERO_COST_REVENUE_REPO",
                "permissions": {"metadata": "read", "contents": "write"},
                "bypass_on_main": False,
                "bypass_on_ledger_update_only": True,
            },
            "dispatcher": {
                "installed": True,
                "repository_selection": "ONLY_ZERO_COST_REVENUE_REPO",
                "permissions": {"metadata": "read", "actions": "write"},
                "may_write_repository_content": False,
                "may_dispatch_publisher_workflow": True,
            },
        },
        "owner_approval": None,
    }


class RepositorySetupPreflightTests(unittest.TestCase):
    def test_current_observed_repository_snapshot_is_blocked(self):
        snapshot = make_snapshot()
        snapshot["branches"] = [{"name": "main", "sha": MAIN_SHA, "protected": False}]
        snapshot["rulesets"] = []
        snapshot["apps"] = {}
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("BRANCH_INVENTORY_MISSING_DUPLICATED_OR_UNCLASSIFIED", result["blockers"])
        self.assertIn("MISSING_RULESET:main-code-owner-only", result["blockers"])
        self.assertIn("PUBLISHER_APP_SCOPE_OR_BYPASS_MISMATCH", result["blockers"])
        self.assertFalse(result["repository_write_authorized"])
        self.assertFalse(result["bootstrap_executed"])

    def test_complete_settings_without_approval_wait_for_exact_owner_approval(self):
        result = evaluate_repository_setup_preflight(make_snapshot(), NOW)
        self.assertEqual(result["status"], "READY_FOR_EXACT_OWNER_APPROVAL")
        self.assertFalse(result["repository_write_authorized"])
        self.assertFalse(result["bootstrap_executed"])
        self.assertEqual(result["blockers"], [])

    def test_exact_owner_approval_only_moves_to_separate_review_state(self):
        snapshot = make_snapshot()
        snapshot["owner_approval"] = {
            "status": "APPROVED",
            "mission_id": PROJECT_ID,
            "action": "BOOTSTRAP_EMPTY_LEDGER",
            "target_repository": CANONICAL_REPO,
            "target_branch": "evidence-ledger",
            "source_main_sha": MAIN_SHA,
            "spend_cap_inr": 0,
            "paid_fallback_allowed": False,
            "exact_scope_only": True,
            "expires_at": "2026-11-30T05:00:00Z",
        }
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertEqual(result["status"], "READY_FOR_SEPARATE_BOOTSTRAP_REVIEW")
        self.assertTrue(result["owner_approval_valid"])
        self.assertFalse(result["repository_write_authorized"])
        self.assertFalse(result["bootstrap_executed"])
        self.assertFalse(result["live_mutation_performed"])

    def test_publisher_app_cannot_bypass_main_or_gain_extra_permissions(self):
        snapshot = make_snapshot()
        snapshot["apps"]["publisher"]["bypass_on_main"] = True
        snapshot["apps"]["publisher"]["permissions"]["workflows"] = "write"
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("PUBLISHER_APP_SCOPE_OR_BYPASS_MISMATCH", result["blockers"])

    def test_dispatcher_app_must_not_have_contents_write(self):
        snapshot = make_snapshot()
        snapshot["apps"]["dispatcher"]["permissions"]["contents"] = "write"
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("DISPATCHER_APP_SCOPE_MISMATCH", result["blockers"])

    def test_ledger_history_ruleset_must_have_no_publisher_bypass(self):
        snapshot = make_snapshot()
        history = next(x for x in snapshot["rulesets"] if x["name"] == "ledger-history-immutability")
        history["bypass_actor_roles"] = ["publisher_github_app"]
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("RULESET_MISMATCH:ledger-history-immutability", result["blockers"])

    def test_inactive_or_unknown_ruleset_fails_closed(self):
        snapshot = make_snapshot()
        snapshot["rulesets"][1]["enforcement"] = "evaluate"
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("RULESET_MISMATCH:main-code-owner-only", result["blockers"])

    def test_unclassified_extra_branch_or_ruleset_blocks_readiness(self):
        snapshot = make_snapshot()
        snapshot["branches"].append({"name": "experiment", "sha": "c" * 40, "protected": False})
        snapshot["rulesets"].append({
            "name": "unknown-policy", "target": "*", "enforcement": "active",
            "rules": ["restrict_updates"], "bypass_actor_roles": [],
        })
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("BRANCH_INVENTORY_MISSING_DUPLICATED_OR_UNCLASSIFIED", result["blockers"])
        self.assertIn("UNCLASSIFIED_RULESETS:unknown-policy", result["blockers"])

    def test_private_or_wrong_repository_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["repository"]["visibility"] = "private"
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("REPOSITORY_IDENTITY_OR_ELIGIBILITY_MISMATCH", result["blockers"])

    def test_wrong_main_sha_in_owner_approval_is_rejected(self):
        snapshot = make_snapshot()
        snapshot["owner_approval"] = {
            "status": "APPROVED", "mission_id": PROJECT_ID,
            "action": "BOOTSTRAP_EMPTY_LEDGER", "target_repository": CANONICAL_REPO,
            "target_branch": "evidence-ledger", "source_main_sha": "d" * 40,
            "spend_cap_inr": 0, "paid_fallback_allowed": False,
            "exact_scope_only": True, "expires_at": "2026-11-30T05:00:00Z",
        }
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertIn("OWNER_APPROVAL_SCOPE_MISMATCH", result["blockers"])

    def test_expired_or_naive_owner_approval_is_rejected(self):
        for expiry in ("2026-11-30T03:59:59Z", "2026-11-30T05:00:00"):
            snapshot = make_snapshot()
            snapshot["owner_approval"] = {
                "status": "APPROVED", "mission_id": PROJECT_ID,
                "action": "BOOTSTRAP_EMPTY_LEDGER", "target_repository": CANONICAL_REPO,
                "target_branch": "evidence-ledger", "source_main_sha": MAIN_SHA,
                "spend_cap_inr": 0, "paid_fallback_allowed": False,
                "exact_scope_only": True, "expires_at": expiry,
            }
            result = evaluate_repository_setup_preflight(snapshot, NOW)
            self.assertIn("OWNER_APPROVAL_EXPIRED_OR_INVALID", result["blockers"])

    def test_snapshot_rejects_secrets_and_private_keys(self):
        snapshot = make_snapshot()
        snapshot["publisher_token"] = "must-never-be-stored"
        with self.assertRaises(PolicyError):
            evaluate_repository_setup_preflight(snapshot, NOW)

    def test_missing_main_sha_does_not_authorize_preflight(self):
        snapshot = make_snapshot()
        snapshot["branches"][0]["sha"] = "not-a-sha"
        result = evaluate_repository_setup_preflight(snapshot, NOW)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("CURRENT_MAIN_SHA_UNAVAILABLE", result["blockers"])


if __name__ == "__main__":
    unittest.main()
