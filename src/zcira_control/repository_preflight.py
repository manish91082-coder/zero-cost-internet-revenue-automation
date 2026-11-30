from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Mapping

from .policy import CANONICAL_REPO, CANONICAL_CODE_BRANCH, CANONICAL_STATE_BRANCH, PROJECT_ID, PolicyError


_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_FORBIDDEN_KEY_PARTS = {
    "token", "accesstoken", "authorization", "secret", "privatekey",
    "password", "clientsecret", "installationtoken", "jwt",
}

_REQUIRED_RULESETS = {
    "global-branch-creation-owner-only": {
        "target": "*",
        "rules": {"restrict_creations"},
        "bypass_actor_roles": {"repository_admins"},
    },
    "main-code-owner-only": {
        "target": CANONICAL_CODE_BRANCH,
        "rules": {
            "restrict_updates", "require_pull_request", "require_status_checks",
            "block_force_pushes", "restrict_deletions",
        },
        "bypass_actor_roles": {"repository_admins"},
    },
    "ledger-publisher-only-updates": {
        "target": CANONICAL_STATE_BRANCH,
        "rules": {"restrict_updates"},
        "bypass_actor_roles": {"publisher_github_app"},
    },
    "ledger-history-immutability": {
        "target": CANONICAL_STATE_BRANCH,
        "rules": {"block_force_pushes", "restrict_deletions"},
        "bypass_actor_roles": set(),
    },
    "tag-creation-owner-only": {
        "target": "*",
        "rules": {"restrict_creations", "restrict_updates", "restrict_deletions"},
        "bypass_actor_roles": {"repository_admins"},
    },
}


def _reject_secret_material(value: Any, path: str = "$") -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = re.sub(r"[^a-z0-9]", "", str(key).casefold())
            if any(part in normalized for part in _FORBIDDEN_KEY_PARTS):
                raise PolicyError(f"secret-bearing field is forbidden in repository snapshot at {path}.{key}")
            _reject_secret_material(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secret_material(child, f"{path}[{index}]")


def _string_set(value: Any) -> set[str] | None:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        return None
    if len(value) != len(set(value)):
        return None
    return set(value)


def _parse_expiry(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _evaluate_rulesets(value: Any, checks: dict[str, str], blockers: list[str]) -> None:
    if not isinstance(value, list):
        checks["rulesets"] = "FAIL"
        blockers.append("RULESETS_SNAPSHOT_MISSING")
        return
    by_name: dict[str, Mapping[str, Any]] = {}
    malformed = False
    for item in value:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            malformed = True
            continue
        name = item["name"]
        if name in by_name:
            malformed = True
        by_name[name] = item
    if malformed:
        checks["rulesets"] = "FAIL"
        blockers.append("RULESETS_SNAPSHOT_MALFORMED_OR_DUPLICATED")
        return

    unknown = set(by_name) - set(_REQUIRED_RULESETS)
    if unknown:
        blockers.append("UNCLASSIFIED_RULESETS:" + ",".join(sorted(unknown)))

    for name, expected in _REQUIRED_RULESETS.items():
        item = by_name.get(name)
        if item is None:
            checks[f"ruleset:{name}"] = "FAIL"
            blockers.append(f"MISSING_RULESET:{name}")
            continue
        rules = _string_set(item.get("rules"))
        bypass = _string_set(item.get("bypass_actor_roles"))
        ok = (
            item.get("target") == expected["target"]
            and item.get("enforcement") == "active"
            and rules == expected["rules"]
            and bypass == expected["bypass_actor_roles"]
        )
        checks[f"ruleset:{name}"] = "PASS" if ok else "FAIL"
        if not ok:
            blockers.append(f"RULESET_MISMATCH:{name}")


def _evaluate_apps(value: Any, checks: dict[str, str], blockers: list[str]) -> None:
    if not isinstance(value, Mapping):
        checks["apps"] = "FAIL"
        blockers.append("APP_INSTALLATION_SNAPSHOT_MISSING")
        return

    publisher = value.get("publisher")
    publisher_ok = (
        isinstance(publisher, Mapping)
        and publisher.get("installed") is True
        and publisher.get("repository_selection") == "ONLY_ZERO_COST_REVENUE_REPO"
        and publisher.get("permissions") == {"metadata": "read", "contents": "write"}
        and publisher.get("bypass_on_main") is False
        and publisher.get("bypass_on_ledger_update_only") is True
    )
    checks["publisher_app"] = "PASS" if publisher_ok else "FAIL"
    if not publisher_ok:
        blockers.append("PUBLISHER_APP_SCOPE_OR_BYPASS_MISMATCH")

    dispatcher = value.get("dispatcher")
    dispatcher_ok = (
        isinstance(dispatcher, Mapping)
        and dispatcher.get("installed") is True
        and dispatcher.get("repository_selection") == "ONLY_ZERO_COST_REVENUE_REPO"
        and dispatcher.get("permissions") == {"metadata": "read", "actions": "write"}
        and dispatcher.get("may_write_repository_content") is False
        and dispatcher.get("may_dispatch_publisher_workflow") is True
    )
    checks["dispatcher_app"] = "PASS" if dispatcher_ok else "FAIL"
    if not dispatcher_ok:
        blockers.append("DISPATCHER_APP_SCOPE_MISMATCH")


def _evaluate_owner_approval(
    value: Any,
    current_main_sha: str,
    now: datetime,
    checks: dict[str, str],
    blockers: list[str],
) -> bool:
    if value is None:
        checks["owner_approval"] = "NOT_PROVIDED"
        return False
    if not isinstance(value, Mapping):
        checks["owner_approval"] = "FAIL"
        blockers.append("OWNER_APPROVAL_MALFORMED")
        return False
    expected = {
        "status": "APPROVED",
        "mission_id": PROJECT_ID,
        "action": "BOOTSTRAP_EMPTY_LEDGER",
        "target_repository": CANONICAL_REPO,
        "target_branch": CANONICAL_STATE_BRANCH,
        "source_main_sha": current_main_sha,
        "spend_cap_inr": 0,
        "paid_fallback_allowed": False,
        "exact_scope_only": True,
    }
    if any(value.get(key) != expected_value for key, expected_value in expected.items()):
        checks["owner_approval"] = "FAIL"
        blockers.append("OWNER_APPROVAL_SCOPE_MISMATCH")
        return False
    expiry = _parse_expiry(value.get("expires_at"))
    if expiry is None or expiry <= now.astimezone(timezone.utc):
        checks["owner_approval"] = "FAIL"
        blockers.append("OWNER_APPROVAL_EXPIRED_OR_INVALID")
        return False
    checks["owner_approval"] = "PASS"
    return True


def evaluate_repository_setup_preflight(
    snapshot: Mapping[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate a normalized, read-only GitHub settings snapshot.

    This function never calls GitHub, creates branches, changes rulesets,
    installs Apps, writes secrets, or executes the ledger bootstrap. A valid
    owner approval only moves the result to a separate-review state; it never
    authorizes or performs a repository write.
    """
    if not isinstance(snapshot, Mapping):
        raise PolicyError("repository preflight snapshot must be an object")
    _reject_secret_material(snapshot)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise PolicyError("preflight evaluation time must be timezone-aware")

    checks: dict[str, str] = {}
    blockers: list[str] = []

    repository = snapshot.get("repository")
    repo_ok = (
        snapshot.get("project_id") == PROJECT_ID
        and snapshot.get("canonical_repository") == CANONICAL_REPO
        and isinstance(repository, Mapping)
        and repository.get("full_name") == CANONICAL_REPO
        and repository.get("visibility") == "public"
        and repository.get("default_branch") == CANONICAL_CODE_BRANCH
        and repository.get("archived") is False
    )
    checks["repository_identity"] = "PASS" if repo_ok else "FAIL"
    if not repo_ok:
        blockers.append("REPOSITORY_IDENTITY_OR_ELIGIBILITY_MISMATCH")

    branches = snapshot.get("branches")
    branch_by_name: dict[str, Mapping[str, Any]] = {}
    branch_malformed = not isinstance(branches, list)
    if isinstance(branches, list):
        for item in branches:
            if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
                branch_malformed = True
                continue
            name = item["name"]
            if name in branch_by_name:
                branch_malformed = True
            branch_by_name[name] = item
    branch_set_ok = (
        not branch_malformed
        and set(branch_by_name) == {CANONICAL_CODE_BRANCH, CANONICAL_STATE_BRANCH}
        and all(
            isinstance(branch_by_name[name].get("sha"), str)
            and _SHA_RE.fullmatch(branch_by_name[name]["sha"])
            for name in (CANONICAL_CODE_BRANCH, CANONICAL_STATE_BRANCH)
        )
    )
    checks["branch_inventory"] = "PASS" if branch_set_ok else "FAIL"
    if not branch_set_ok:
        blockers.append("BRANCH_INVENTORY_MISSING_DUPLICATED_OR_UNCLASSIFIED")

    main_sha = None
    if CANONICAL_CODE_BRANCH in branch_by_name:
        main_sha = branch_by_name[CANONICAL_CODE_BRANCH].get("sha")
    if not isinstance(main_sha, str) or not _SHA_RE.fullmatch(main_sha or ""):
        blockers.append("CURRENT_MAIN_SHA_UNAVAILABLE")

    _evaluate_rulesets(snapshot.get("rulesets"), checks, blockers)
    _evaluate_apps(snapshot.get("apps"), checks, blockers)

    owner_approved = False
    if isinstance(main_sha, str) and _SHA_RE.fullmatch(main_sha):
        owner_approved = _evaluate_owner_approval(
            snapshot.get("owner_approval"), main_sha, current, checks, blockers
        )
    else:
        checks["owner_approval"] = "NOT_EVALUATED"

    if blockers:
        status = "BLOCKED"
    elif owner_approved:
        status = "READY_FOR_SEPARATE_BOOTSTRAP_REVIEW"
    else:
        status = "READY_FOR_EXACT_OWNER_APPROVAL"

    return {
        "status": status,
        "checks": checks,
        "blockers": sorted(set(blockers)),
        "owner_approval_valid": owner_approved,
        "repository_write_authorized": False,
        "bootstrap_executed": False,
        "live_mutation_performed": False,
    }
