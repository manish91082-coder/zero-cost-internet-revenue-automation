import base64
import hashlib
import json
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from zcira_control.github_state import (
    BranchHeadConflict, GitHubAPIError, GitHubGitDataStore, validate_state_path,
)
from zcira_control.checkpoints import StaleCheckpoint
from zcira_control.policy import PolicyError


def git_blob_sha(content):
    raw = content.encode("utf-8")
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


class FakeTransport:
    def __init__(self):
        self.head = "a" * 40
        self.ref_paths = []
        self.content_refs = []
        self.trees = {"b" * 40: {}}
        self.commits = {self.head: {"tree": {"sha": "b" * 40}, "parents": []}}
        self.blobs = {}
        self.race_before_patch = False
        self.blob_posts = 0
        self.read_content_override = None
        self.read_sha_override = None
        self.blob_sha_override = None
        self.lose_patch_response_before_update = False
        self.lose_patch_response_after_update = False
        self.tree_truncated = False

    def _concurrent_commit(self):
        parent = self.head
        tree = self.commits[parent]["tree"]["sha"]
        sha = hashlib.sha1((parent + "concurrent").encode()).hexdigest()
        self.commits[sha] = {"tree": {"sha": tree}, "parents": [parent]}
        self.head = sha

    def request(self, method, path, payload=None):
        method = method.upper()
        if path.startswith("/git/ref/heads/") or path.startswith("/git/refs/heads/"):
            self.ref_paths.append(path)
        if method == "GET" and path == "/git/ref/heads/evidence-ledger":
            return {"object": {"sha": self.head}}
        if method == "GET" and path.startswith("/compare/"):
            pair = path[len("/compare/"):]
            base_sha, head_ref = pair.split("...", 1)
            head_sha = self.head if head_ref == "evidence-ledger" else head_ref

            def ancestors(start):
                found = set()
                stack = [start]
                while stack:
                    current = stack.pop()
                    commit = self.commits.get(current)
                    if commit is None:
                        continue
                    parents = commit.get("parents", [])
                    for parent in parents:
                        parent_sha = parent["sha"] if isinstance(parent, dict) else parent
                        if parent_sha not in found:
                            found.add(parent_sha)
                            stack.append(parent_sha)
                return found

            if base_sha == head_sha:
                status = "identical"
            elif base_sha in ancestors(head_sha):
                status = "ahead"
            elif head_sha in ancestors(base_sha):
                status = "behind"
            else:
                status = "diverged"
            return {"status": status}
        if method == "GET" and path.startswith("/git/commits/"):
            sha = path.rsplit("/", 1)[-1]
            return self.commits[sha]
        if method == "GET" and path.startswith("/git/trees/"):
            parsed = urlsplit(path)
            tree_sha = parsed.path.rsplit("/", 1)[-1]
            if tree_sha not in self.trees:
                raise GitHubAPIError(404, "tree not found")
            entries = [
                {"path": item_path, "mode": "100644", "type": "blob", "sha": blob_sha}
                for item_path, blob_sha in sorted(self.trees[tree_sha].items())
            ]
            return {"truncated": self.tree_truncated, "tree": entries}
        if method == "GET" and path.startswith("/contents/"):
            parsed = urlsplit(path)
            file_path = unquote(parsed.path[len("/contents/"):])
            ref = parse_qs(parsed.query)["ref"][0]
            self.content_refs.append(ref)
            commit_sha = self.head if ref == "evidence-ledger" else ref
            tree_sha = self.commits[commit_sha]["tree"]["sha"]
            blob_sha = self.trees[tree_sha].get(file_path)
            if blob_sha is None:
                raise GitHubAPIError(404, "not found")
            encoded_content = base64.b64encode(self.blobs[blob_sha].encode()).decode()
            if self.read_content_override is not None:
                encoded_content = self.read_content_override
            returned_sha = blob_sha if self.read_sha_override is None else self.read_sha_override
            return {
                "type": "file",
                "encoding": "base64",
                "content": encoded_content,
                "sha": returned_sha,
            }
        if method == "POST" and path == "/git/blobs":
            self.blob_posts += 1
            content = payload["content"]
            sha = git_blob_sha(content)
            self.blobs[sha] = content
            returned_sha = sha if self.blob_sha_override is None else self.blob_sha_override
            return {"sha": returned_sha}
        if method == "POST" and path == "/git/trees":
            tree = dict(self.trees[payload["base_tree"]])
            for entry in payload["tree"]:
                if entry.get("sha") is None:
                    if entry["path"] not in tree:
                        raise GitHubAPIError(422, "cannot delete missing tree path")
                    tree.pop(entry["path"])
                else:
                    tree[entry["path"]] = entry["sha"]
            serialized = json.dumps(tree, sort_keys=True)
            sha = hashlib.sha1(serialized.encode()).hexdigest()
            self.trees[sha] = tree
            return {"sha": sha}
        if method == "POST" and path == "/git/commits":
            sha = hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            self.commits[sha] = {
                "tree": {"sha": payload["tree"]},
                "parents": [{"sha": parent} for parent in payload["parents"]],
            }
            return {"sha": sha}
        if method == "PATCH" and path == "/git/refs/heads/evidence-ledger":
            if self.lose_patch_response_before_update:
                self.lose_patch_response_before_update = False
                raise GitHubAPIError(0, "simulated connection loss before ref update")
            if self.race_before_patch:
                self.race_before_patch = False
                self._concurrent_commit()
            proposed = self.commits[payload["sha"]]
            parents = proposed["parents"]
            parent_sha = parents[0]["sha"] if parents and isinstance(parents[0], dict) else parents[0]
            if payload["force"] is not False or parent_sha != self.head:
                raise GitHubAPIError(422, "non-fast-forward")
            self.head = payload["sha"]
            if self.lose_patch_response_after_update:
                self.lose_patch_response_after_update = False
                raise GitHubAPIError(0, "simulated connection loss after ref update")
            return {"object": {"sha": self.head}}
        raise AssertionError(f"unexpected fake request: {method} {path}")


class GitHubStateStoreTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.store = GitHubGitDataStore(self.transport)

    def test_two_files_are_committed_atomically_and_read_back(self):
        base = self.store.read_head()
        object_content = '{"id":"x"}'
        object_path = "state/objects/" + hashlib.sha256(object_content.encode()).hexdigest() + ".json"
        result = self.store.commit_files(
            base,
            {
                "state/manifest.v1.json": '{"generation":0}',
                object_path: object_content,
            },
            "test atomic state commit",
        )
        self.assertEqual(self.store.read_head(), result["commit_sha"])
        self.assertEqual(self.store.read_file("state/manifest.v1.json", result["commit_sha"]), '{"generation":0}')
        self.assertEqual(self.store.read_file(object_path, result["commit_sha"]), object_content)
        self.assertFalse(result["force_push"])

    def test_stale_head_is_rejected_before_any_blob_is_created(self):
        old = self.store.read_head()
        self.transport._concurrent_commit()
        before = self.transport.blob_posts
        with self.assertRaises(StaleCheckpoint):
            self.store.commit_files(old, {"state/objects/" + hashlib.sha256(b"{}").hexdigest() + ".json": "{}"}, "stale")
        self.assertEqual(self.transport.blob_posts, before)

    def test_non_fast_forward_race_is_rejected(self):
        base = self.store.read_head()
        self.transport.race_before_patch = True
        with self.assertRaises(BranchHeadConflict):
            self.store.commit_files(base, {"state/objects/" + hashlib.sha256(b"{}").hexdigest() + ".json": "{}"}, "race")
        self.assertNotEqual(self.store.read_head(), base)

    def test_only_state_json_paths_are_writable(self):
        with self.assertRaises(PolicyError):
            validate_state_path("config/mission_registry.v1.json")
        with self.assertRaises(PolicyError):
            validate_state_path("state/../secrets/token.json")
        with self.assertRaises(PolicyError):
            validate_state_path("state/notes.txt")

    def test_exact_evidence_paths_are_allowed_but_arbitrary_evidence_paths_are_denied(self):
        validate_state_path("evidence/snapshots/sha256/" + "a" * 64 + ".json")
        validate_state_path("evidence/proposals/sha256/" + "b" * 64 + ".json")
        with self.assertRaises(PolicyError):
            validate_state_path("evidence/snapshots/raw-page.html")
        with self.assertRaises(PolicyError):
            validate_state_path("evidence/proposals/sha256/not-a-digest.json")

    def test_evidence_content_address_must_match_exact_sha256_and_fetches_back(self):
        base = self.store.read_head()
        content = '{"kind":"metadata-only-snapshot"}'
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        path = f"evidence/snapshots/sha256/{digest}.json"
        result = self.store.commit_files(base, {path: content}, "test evidence snapshot commit")
        self.assertEqual(self.store.read_file(path, result["commit_sha"]), content)
        bad_path = "evidence/proposals/sha256/" + ("f" * 64) + ".json"
        with self.assertRaises(PolicyError):
            self.store.commit_files(self.store.read_head(), {bad_path: content}, "reject mismatched evidence digest")

    def test_object_path_must_match_content_sha256(self):
        base = self.store.read_head()
        with self.assertRaises(PolicyError):
            self.store.commit_files(base, {"state/objects/" + ("f" * 64) + ".json": "{}"}, "bad object hash")

    def test_state_files_must_be_canonical_json_objects(self):
        base = self.store.read_head()
        with self.assertRaises(PolicyError):
            self.store.commit_files(base, {"state/manifest.v1.json": "{ \"x\": 1 }"}, "non-canonical")
        with self.assertRaises(PolicyError):
            self.store.commit_files(base, {"state/manifest.v1.json": "[]"}, "not object")

    def test_read_file_accepts_wrapped_base64_and_verifies_git_blob_sha(self):
        base = self.store.read_head()
        content = '{"generation":1}'
        result = self.store.commit_files(
            base, {"state/manifest.v1.json": content}, "prepare wrapped base64 read"
        )
        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
        self.transport.read_content_override = "\n".join(
            encoded[index:index + 8] for index in range(0, len(encoded), 8)
        )
        self.assertEqual(
            self.store.read_file("state/manifest.v1.json", result["commit_sha"]),
            content,
        )

    def test_read_file_rejects_invalid_base64_instead_of_silently_ignoring_bytes(self):
        base = self.store.read_head()
        content = '{"generation":1}'
        result = self.store.commit_files(
            base, {"state/manifest.v1.json": content}, "prepare invalid base64 read"
        )
        self.transport.read_content_override = "eyJnZW5lcmF0aW9uIjoxf!%%="
        with self.assertRaisesRegex(GitHubAPIError, "status 502"):
            self.store.read_file("state/manifest.v1.json", result["commit_sha"])

    def test_read_file_rejects_git_blob_sha_mismatch(self):
        base = self.store.read_head()
        content = '{"generation":1}'
        result = self.store.commit_files(
            base, {"state/manifest.v1.json": content}, "prepare blob sha mismatch read"
        )
        self.transport.read_sha_override = "0" * 40
        with self.assertRaisesRegex(GitHubAPIError, "status 502"):
            self.store.read_file("state/manifest.v1.json", result["commit_sha"])

    def test_blob_creation_response_sha_must_match_git_object_content(self):
        base = self.store.read_head()
        self.transport.blob_sha_override = "f" * 40
        with self.assertRaisesRegex(GitHubAPIError, "status 502"):
            self.store.commit_files(
                base, {"state/manifest.v1.json": '{"generation":1}'}, "reject blob sha mismatch"
            )

    def test_ref_update_lost_response_after_server_commit_is_reconciled_read_only(self):
        base = self.store.read_head()
        self.transport.lose_patch_response_after_update = True
        result = self.store.commit_files(
            base, {"state/manifest.v1.json": '{"generation":1}'}, "recover applied ref update"
        )
        self.assertEqual(result["commit_sha"], self.store.read_head())
        self.assertEqual(result["base_commit_sha"], base)
        self.assertFalse(result["force_push"])

    def test_ref_update_lost_response_before_server_commit_remains_uncommitted(self):
        base = self.store.read_head()
        self.transport.lose_patch_response_before_update = True
        with self.assertRaisesRegex(GitHubAPIError, "status 0"):
            self.store.commit_files(
                base, {"state/manifest.v1.json": '{"generation":1}'}, "preserve uncommitted ref update"
            )
        self.assertEqual(self.store.read_head(), base)


    def test_non_ancestor_commit_sha_is_rejected(self):
        foreign = "f" * 40
        self.transport.commits[foreign] = {"tree": {"sha": "b" * 40}, "parents": []}
        with self.assertRaises(PolicyError):
            self.store.read_file("state/manifest.v1.json", ref=foreign)

    def test_ancestor_commit_sha_is_allowed_for_deterministic_fetchback(self):
        base = self.store.read_head()
        manifest_content = '{"generation":0}'
        first = self.store.commit_files(
            base, {"state/manifest.v1.json": manifest_content}, "first ledger commit"
        )
        first_head = first["commit_sha"]
        object_content = "{}"
        object_path = "state/objects/" + hashlib.sha256(object_content.encode()).hexdigest() + ".json"
        self.store.commit_files(first_head, {object_path: object_content}, "second ledger commit")
        self.assertEqual(
            self.store.read_file("state/manifest.v1.json", ref=first_head),
            manifest_content,
        )

    def test_branch_is_locked_to_evidence_ledger_and_never_falls_back_to_main(self):
        from zcira_control.github_state import GitHubGitDataStore
        with self.assertRaises(PolicyError):
            GitHubGitDataStore(self.transport, branch="main")
        with self.assertRaises(PolicyError):
            GitHubGitDataStore(self.transport, branch="other")
        self.store.read_head()
        self.store.read_file("state/manifest.v1.json")
        self.assertEqual(self.transport.ref_paths, ["/git/ref/heads/evidence-ledger"])
        self.assertEqual(self.transport.content_refs, ["evidence-ledger"])

    def test_main_branch_ref_cannot_be_used_for_state_reads(self):
        with self.assertRaises(PolicyError):
            self.store.read_file("state/manifest.v1.json", ref="main")

    def test_bootstrap_state_tree_prunes_inherited_code_and_fetches_back_data_only_head(self):
        base = self.store.read_head()
        manifest = '{"branch":"evidence-ledger","generation":0}'
        seeded = {
            "state/manifest.v1.json": manifest,
            "state/README.md": "# legacy state documentation",
            ".github/workflows/zcira-readonly-validation.yml": "name: legacy",
            "src/zcira_control/policy.py": "trusted code",
            "config/s7b_publisher_policy.v1.json": "{}",
            "README.md": "legacy repository readme",
        }
        for path, content in seeded.items():
            blob_sha = git_blob_sha(content)
            self.transport.blobs[blob_sha] = content
            self.transport.trees["b" * 40][path] = blob_sha

        result = self.store.bootstrap_state_tree(
            base,
            {"state/manifest.v1.json": manifest},
            "test data-only ledger bootstrap",
        )

        self.assertEqual(self.store.read_head(), result["commit_sha"])
        self.assertEqual(result["data_only_tree_verified"], True)
        self.assertEqual(
            result["deleted_paths"],
            sorted(set(seeded) - {"state/manifest.v1.json"}),
        )
        self.assertEqual(
            [entry["path"] for entry in self.store.list_tree_entries()],
            ["state/manifest.v1.json"],
        )
        self.assertEqual(
            self.store.read_file("state/manifest.v1.json", result["commit_sha"]),
            manifest,
        )

    def test_bootstrap_state_tree_rejects_existing_content_addressed_state_objects(self):
        base = self.store.read_head()
        manifest = '{"branch":"evidence-ledger","generation":0}'
        object_content = "{}"
        object_path = "state/objects/" + hashlib.sha256(object_content.encode()).hexdigest() + ".json"
        for path, content in {
            "state/manifest.v1.json": manifest,
            object_path: object_content,
        }.items():
            blob_sha = git_blob_sha(content)
            self.transport.blobs[blob_sha] = content
            self.transport.trees["b" * 40][path] = blob_sha
        before_posts = self.transport.blob_posts

        with self.assertRaises(PolicyError):
            self.store.bootstrap_state_tree(
                base,
                {"state/manifest.v1.json": manifest},
                "must reject non-empty ledger",
            )

        self.assertEqual(self.store.read_head(), base)
        self.assertEqual(self.transport.blob_posts, before_posts)

    def test_bootstrap_state_tree_rejects_unknown_state_paths(self):
        base = self.store.read_head()
        manifest = '{"branch":"evidence-ledger","generation":0}'
        for path, content in {
            "state/manifest.v1.json": manifest,
            "state/custom.json": "{}",
        }.items():
            blob_sha = git_blob_sha(content)
            self.transport.blobs[blob_sha] = content
            self.transport.trees["b" * 40][path] = blob_sha

        with self.assertRaises(PolicyError):
            self.store.bootstrap_state_tree(
                base,
                {"state/manifest.v1.json": manifest},
                "must reject unknown state path",
            )

        self.assertEqual(self.store.read_head(), base)

    def test_bootstrap_state_tree_fails_closed_on_truncated_tree(self):
        base = self.store.read_head()
        manifest = '{"branch":"evidence-ledger","generation":0}'
        blob_sha = git_blob_sha(manifest)
        self.transport.blobs[blob_sha] = manifest
        self.transport.trees["b" * 40]["state/manifest.v1.json"] = blob_sha
        self.transport.tree_truncated = True

        with self.assertRaises(GitHubAPIError):
            self.store.bootstrap_state_tree(
                base,
                {"state/manifest.v1.json": manifest},
                "must reject truncated tree",
            )

        self.assertEqual(self.store.read_head(), base)


if __name__ == "__main__":
    unittest.main()
