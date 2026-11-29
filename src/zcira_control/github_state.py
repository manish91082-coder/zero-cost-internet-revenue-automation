from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from pathlib import PurePosixPath
from typing import Any, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, parse_qs
from urllib.request import Request, urlopen

from .checkpoints import StaleCheckpoint
from .policy import CANONICAL_STATE_BRANCH, CANONICAL_REPO, PolicyError, validate_git_sha


class GitHubAPIError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"GitHub API status {status}: {message[:240]}")


class BranchHeadConflict(StaleCheckpoint):
    """The branch moved after the expected-head check; no ref update was accepted."""


class StateTransport(Protocol):
    def request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        ...


class UrllibGitHubTransport:
    """Small standard-library GitHub REST transport. The token is never logged or returned."""

    def __init__(self, token: str, repo: str = CANONICAL_REPO, timeout_seconds: int = 20):
        if not isinstance(token, str) or not token.strip():
            raise PolicyError("GitHub token is required at runtime")
        if repo != CANONICAL_REPO:
            raise PolicyError("non-canonical repository is forbidden")
        self._token = token.strip()
        self._repo = repo
        self._timeout = timeout_seconds

    def request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if not path.startswith("/") or path.startswith("//"):
            raise PolicyError("GitHub API path must be repository-relative")
        url = f"https://api.github.com/repos/{self._repo}{path}"
        data = None if payload is None else json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        request = Request(
            url,
            data=data,
            method=method.upper(),
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
                "User-Agent": "zcira-state-store/1.0",
            },
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            try:
                body = json.loads(exc.read().decode("utf-8"))
                message = body.get("message", "request rejected")
            except Exception:
                message = "request rejected"
            raise GitHubAPIError(exc.code, str(message)) from None
        except URLError:
            raise GitHubAPIError(0, "network unavailable") from None
        if not raw:
            return {}
        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GitHubAPIError(502, "GitHub returned a non-JSON response") from None
        if not isinstance(result, dict):
            raise GitHubAPIError(502, "GitHub returned an unexpected response")
        return result


def validate_state_path(path: str) -> None:
    """Allow only the manifest and exact content-addressed state/evidence JSON paths."""
    if not isinstance(path, str):
        raise PolicyError("durable path must be a string")
    parsed = PurePosixPath(path)
    if parsed.is_absolute() or ".." in parsed.parts or "." in parsed.parts or str(parsed) != path:
        raise PolicyError("durable path traversal or non-canonical path")
    if path == "state/manifest.v1.json":
        return
    allowed = (
        r"state/objects/[a-f0-9]{64}\.json",
        r"evidence/snapshots/sha256/[a-f0-9]{64}\.json",
        r"evidence/proposals/sha256/[a-f0-9]{64}\.json",
    )
    if not any(re.fullmatch(pattern, path) for pattern in allowed):
        raise PolicyError("durable adapter path is outside the state/evidence content-addressed allowlist")

class GitHubGitDataStore:
    """Atomic multi-file state commits using Git Data API and a non-force ref update.

    All writes are based on an expected branch-head SHA. Concurrent sibling commits
    cannot both advance the same branch head with force=false.
    """

    def __init__(self, transport: StateTransport, branch: str = CANONICAL_STATE_BRANCH):
        if branch != CANONICAL_STATE_BRANCH:
            raise PolicyError("state store branch is locked to evidence-ledger")
        self.transport = transport
        self.branch = branch
        self._verified_branch_pairs: set[tuple[str, str]] = set()

    def read_head(self) -> str:
        result = self.transport.request("GET", f"/git/ref/heads/{quote(self.branch, safe='')}")
        sha = result.get("object", {}).get("sha")
        validate_git_sha(sha)
        return sha

    def list_tree_entries(self, ref: str | None = None) -> list[dict[str, str]]:
        """Return a complete, bounded leaf-entry listing for an evidence-ledger commit."""
        target_ref = ref or self.branch
        if target_ref == self.branch:
            commit_sha = self.read_head()
        else:
            validate_git_sha(target_ref)
            self._assert_commit_on_state_branch(target_ref)
            commit_sha = target_ref

        commit = self.transport.request("GET", f"/git/commits/{commit_sha}")
        tree_sha = commit.get("tree", {}).get("sha")
        validate_git_sha(tree_sha)
        tree = self.transport.request("GET", f"/git/trees/{tree_sha}?recursive=1")
        if tree.get("truncated") is not False:
            raise GitHubAPIError(502, "evidence-ledger tree is truncated or completeness is unknown")
        raw_entries = tree.get("tree")
        if not isinstance(raw_entries, list) or len(raw_entries) > 10_000:
            raise GitHubAPIError(502, "evidence-ledger tree is missing or exceeds the path bound")

        entries: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw_entries:
            if not isinstance(item, Mapping):
                raise GitHubAPIError(502, "evidence-ledger tree entry is malformed")
            path = item.get("path")
            if not isinstance(path, str) or not path:
                raise GitHubAPIError(502, "evidence-ledger tree path is missing")
            parsed = PurePosixPath(path)
            if parsed.is_absolute() or ".." in parsed.parts or "." in parsed.parts or str(parsed) != path:
                raise GitHubAPIError(502, "evidence-ledger tree contains a non-canonical path")
            if path in seen:
                raise GitHubAPIError(502, "evidence-ledger tree contains a duplicate path")
            seen.add(path)

            entry_type = item.get("type")
            mode = item.get("mode")
            if entry_type == "tree":
                if mode != "040000":
                    raise GitHubAPIError(502, "evidence-ledger directory entry has an invalid mode")
                validate_git_sha(item.get("sha"))
                continue
            if entry_type == "blob":
                if mode not in {"100644", "100755", "120000"}:
                    raise GitHubAPIError(502, "evidence-ledger blob entry has an invalid mode")
            elif entry_type == "commit":
                if mode != "160000":
                    raise GitHubAPIError(502, "evidence-ledger submodule entry has an invalid mode")
            else:
                raise GitHubAPIError(502, "evidence-ledger tree contains an unsupported entry type")
            sha = item.get("sha")
            validate_git_sha(sha)
            entries.append({"path": path, "mode": mode, "type": entry_type, "sha": sha})
        return sorted(entries, key=lambda entry: entry["path"])

    def bootstrap_state_tree(
        self,
        expected_head_sha: str,
        files: Mapping[str, str],
        message: str,
    ) -> dict[str, Any]:
        """Prune the inherited code tree and leave only the generation-zero ledger manifest."""
        if not isinstance(files, Mapping) or set(files) != {"state/manifest.v1.json"}:
            raise PolicyError("empty-ledger bootstrap may publish only the state manifest")
        current_head = self.read_head()
        if current_head != expected_head_sha:
            raise StaleCheckpoint("evidence-ledger head changed before bootstrap preflight")

        entries = self.list_tree_entries(expected_head_sha)
        paths = {entry["path"] for entry in entries}
        manifest_path = "state/manifest.v1.json"
        if manifest_path not in paths:
            raise PolicyError("inherited evidence-ledger tree has no generation-zero manifest")

        delete_entries: list[dict[str, str]] = []
        for entry in entries:
            path = entry["path"]
            if path == manifest_path:
                if entry["type"] != "blob" or entry["mode"] != "100644":
                    raise PolicyError("inherited state manifest must be a regular file")
                continue
            if path.startswith(("state/", "evidence/")):
                if path == "state/README.md":
                    delete_entries.append(entry)
                    continue
                try:
                    validate_state_path(path)
                except PolicyError:
                    raise PolicyError("unknown state/evidence path blocks empty-ledger bootstrap") from None
                raise PolicyError("pre-existing state/evidence objects block empty-ledger bootstrap")
            delete_entries.append(entry)

        result = self._commit_files(expected_head_sha, files, message, delete_entries)
        verified_entries = self.list_tree_entries(result["commit_sha"])
        if [entry["path"] for entry in verified_entries] != sorted(files.keys()):
            raise GitHubAPIError(502, "post-bootstrap ledger tree is not data-only")
        for path, content in files.items():
            if self.read_file(path, ref=result["commit_sha"]) != content:
                raise GitHubAPIError(502, "post-bootstrap ledger manifest fetch-back mismatch")
        result["deleted_paths"] = sorted(entry["path"] for entry in delete_entries)
        result["data_only_tree_verified"] = True
        return result

    def _assert_commit_on_state_branch(self, commit_sha: str) -> None:
        head = self.read_head()
        if commit_sha == head:
            return
        pair = (commit_sha, head)
        if pair in self._verified_branch_pairs:
            return
        comparison = self.transport.request(
            "GET",
            f"/compare/{quote(commit_sha, safe='')}...{quote(self.branch, safe='')}",
        )
        if comparison.get("status") not in {"ahead", "identical"}:
            raise PolicyError("state commit SHA is not an ancestor of evidence-ledger")
        self._verified_branch_pairs.add(pair)

    def read_file(self, path: str, ref: str | None = None) -> str | None:
        validate_state_path(path)
        target_ref = ref or self.branch
        if target_ref != self.branch:
            validate_git_sha(target_ref)
            self._assert_commit_on_state_branch(target_ref)
        encoded_path = quote(path, safe="/")
        encoded_ref = quote(target_ref, safe="")
        try:
            result = self.transport.request("GET", f"/contents/{encoded_path}?ref={encoded_ref}")
        except GitHubAPIError as exc:
            if exc.status == 404:
                return None
            raise
        if result.get("type") != "file" or result.get("encoding") != "base64":
            raise GitHubAPIError(502, "state file response is not a base64 file")
        encoded_content = result.get("content")
        if not isinstance(encoded_content, str):
            raise GitHubAPIError(502, "state file response has no base64 content")
        # GitHub may wrap base64 content across lines. Remove only ASCII
        # whitespace, then reject every non-base64 character.
        normalized_content = re.sub(r"[ \t\r\n]", "", encoded_content)
        try:
            raw_content = base64.b64decode(normalized_content, validate=True)
        except (binascii.Error, ValueError):
            raise GitHubAPIError(502, "state file base64 content is invalid") from None
        expected_blob_sha = result.get("sha")
        if not isinstance(expected_blob_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_blob_sha):
            raise GitHubAPIError(502, "state file response has no valid Git blob SHA")
        git_blob_header = b"blob " + str(len(raw_content)).encode("ascii") + b"\0"
        actual_blob_sha = hashlib.sha1(git_blob_header + raw_content).hexdigest()
        if actual_blob_sha != expected_blob_sha:
            raise GitHubAPIError(502, "state file Git blob SHA mismatch")
        try:
            return raw_content.decode("utf-8")
        except UnicodeDecodeError:
            raise GitHubAPIError(502, "state file content is not UTF-8") from None

    def commit_files(
        self,
        expected_head_sha: str,
        files: Mapping[str, str],
        message: str,
    ) -> dict[str, Any]:
        return self._commit_files(expected_head_sha, files, message, [])

    def _commit_files(
        self,
        expected_head_sha: str,
        files: Mapping[str, str],
        message: str,
        delete_entries: list[dict[str, str]],
    ) -> dict[str, Any]:
        validate_git_sha(expected_head_sha)
        if not isinstance(message, str) or not message.strip() or len(message) > 200:
            raise PolicyError("state commit message must be non-empty and bounded")
        if not isinstance(files, Mapping) or not files:
            raise PolicyError("state commit requires at least one file")
        if len(files) > 100:
            raise PolicyError("one state transaction is limited to 100 files")
        if not isinstance(delete_entries, list) or len(delete_entries) > 10_000:
            raise PolicyError("state bootstrap deletion set exceeds the path bound")

        total_bytes = 0
        for path, content in files.items():
            validate_state_path(path)
            if not isinstance(content, str):
                raise PolicyError("state file contents must be UTF-8 text")
            size = len(content.encode("utf-8"))
            if size > 512_000:
                raise PolicyError("individual state object exceeds 512 KB")
            try:
                parsed_json = json.loads(content)
            except json.JSONDecodeError:
                raise PolicyError("durable state files must contain valid JSON") from None
            if not isinstance(parsed_json, dict):
                raise PolicyError("durable state files must contain a JSON object")
            canonical = json.dumps(parsed_json, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if canonical != content:
                raise PolicyError("durable state JSON must use canonical serialization")
            if path.startswith(("state/objects/", "evidence/snapshots/sha256/", "evidence/proposals/sha256/")):
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                expected_path = path.rsplit("/", 1)[0] + "/" + digest + ".json"
                if path != expected_path:
                    raise PolicyError("content-addressed path must match the exact content SHA-256")
            total_bytes += size
        if total_bytes > 2_000_000:
            raise PolicyError("state transaction exceeds the 2 MB safety bound")

        seen_delete_paths: set[str] = set(files)
        for entry in delete_entries:
            if not isinstance(entry, Mapping) or set(entry.keys()) != {"path", "mode", "type", "sha"}:
                raise PolicyError("bootstrap deletion entry is malformed")
            path = entry.get("path")
            if not isinstance(path, str) or not path:
                raise PolicyError("bootstrap deletion path is invalid")
            parsed = PurePosixPath(path)
            if parsed.is_absolute() or ".." in parsed.parts or "." in parsed.parts or str(parsed) != path:
                raise PolicyError("bootstrap deletion path is non-canonical")
            if path in seen_delete_paths:
                raise PolicyError("bootstrap deletion path collides with a retained path")
            seen_delete_paths.add(path)
            entry_type = entry.get("type")
            mode = entry.get("mode")
            if entry_type == "blob" and mode not in {"100644", "100755", "120000"}:
                raise PolicyError("bootstrap blob deletion mode is invalid")
            if entry_type == "commit" and mode != "160000":
                raise PolicyError("bootstrap submodule deletion mode is invalid")
            if entry_type not in {"blob", "commit"}:
                raise PolicyError("bootstrap deletion entry type is invalid")
            validate_git_sha(entry.get("sha"))

        current_head = self.read_head()
        if current_head != expected_head_sha:
            raise StaleCheckpoint("branch head changed before state commit; re-fetch and rebuild")

        parent = self.transport.request("GET", f"/git/commits/{expected_head_sha}")
        base_tree_sha = parent.get("tree", {}).get("sha")
        validate_git_sha(base_tree_sha)

        tree_entries = []
        blob_shas: dict[str, str] = {}
        for path, content in sorted(files.items()):
            blob = self.transport.request(
                "POST",
                "/git/blobs",
                {"content": content, "encoding": "utf-8"},
            )
            blob_sha = blob.get("sha")
            validate_git_sha(blob_sha)
            raw_content = content.encode("utf-8")
            expected_blob_sha = hashlib.sha1(
                b"blob " + str(len(raw_content)).encode("ascii") + b"\0" + raw_content
            ).hexdigest()
            if blob_sha != expected_blob_sha:
                raise GitHubAPIError(502, "GitHub blob creation SHA mismatch")
            blob_shas[path] = blob_sha
            tree_entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob_sha})
        for entry in delete_entries:
            tree_entries.append({
                "path": entry["path"],
                "mode": entry["mode"],
                "type": entry["type"],
                "sha": None,
            })

        tree = self.transport.request(
            "POST",
            "/git/trees",
            {"base_tree": base_tree_sha, "tree": tree_entries},
        )
        tree_sha = tree.get("sha")
        validate_git_sha(tree_sha)

        commit = self.transport.request(
            "POST",
            "/git/commits",
            {"message": message, "tree": tree_sha, "parents": [expected_head_sha]},
        )
        commit_sha = commit.get("sha")
        validate_git_sha(commit_sha)

        try:
            self.transport.request(
                "PATCH",
                f"/git/refs/heads/{quote(self.branch, safe='')}",
                {"sha": commit_sha, "force": False},
            )
        except GitHubAPIError as exc:
            if exc.status in {409, 422}:
                raise BranchHeadConflict("branch changed during atomic state commit; orphan commit was not published") from None
            if exc.status == 0 or exc.status >= 500:
                try:
                    observed_head = self.read_head()
                except GitHubAPIError:
                    raise exc from None
                if observed_head == commit_sha:
                    pass
                elif observed_head == expected_head_sha:
                    raise exc from None
                else:
                    raise BranchHeadConflict(
                        "ambiguous ref update observed a different branch head; reconcile before retry"
                    ) from None
            else:
                raise

        verified_head = self.read_head()
        if verified_head != commit_sha:
            raise BranchHeadConflict("branch head did not resolve to the proposed state commit")

        return {
            "base_commit_sha": expected_head_sha,
            "commit_sha": commit_sha,
            "tree_sha": tree_sha,
            "blob_shas": blob_shas,
            "branch": self.branch,
            "force_push": False,
        }
