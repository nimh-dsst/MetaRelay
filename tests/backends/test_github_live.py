"""The conformance suite against real GitHub. Skipped unless configured.

Set both variables to run it::

    METARELAY_GITHUB_TOKEN=github_pat_...                       # Contents: read and write
    METARELAY_GITHUB_LIVE_DESTINATION=github://my-lab/sandbox@metarelay-ci/live

Use a sandbox repository or branch: every run commits under the prefix, in a
new folder per test, and nothing is deleted afterwards. A run makes a few
hundred commits and API calls.
"""

import os
import uuid

import pytest

from metarelay import LogicalPath, connect
from metarelay.testing import BackendConformance

pytest.importorskip("httpx")

from metarelay.backends.github import GitHubConfig

DESTINATION = os.environ.get("METARELAY_GITHUB_LIVE_DESTINATION")
RUN = uuid.uuid4().hex[:8]

pytestmark = pytest.mark.skipif(
    not (DESTINATION and os.environ.get("METARELAY_GITHUB_TOKEN")),
    reason="Set METARELAY_GITHUB_TOKEN and METARELAY_GITHUB_LIVE_DESTINATION to run.",
)


class TestGitHubLive(BackendConformance):
    @pytest.fixture
    def session(self):
        # A fresh base per test, so the exact listings the suite checks
        # aren't disturbed by earlier tests or runs.
        self.base = LogicalPath((f"run-{RUN}", uuid.uuid4().hex[:12]))
        session = connect(DESTINATION, GitHubConfig())
        session.ensure_container(self.base)
        yield session
        session.close()

    def edit_preview(self, session, path, record_id, text) -> None:
        receipt = session.read_record(path, record_id).receipt
        md_path = receipt.backend_ids["path"].removesuffix(".json") + ".md"
        session._commit(
            session._head(),
            {md_path: text.encode()},
            "Edit the preview by hand (MetaRelay live test)",
            "edit the preview",
        )

    def replace_in_preview(self, session, path, record_id, old, new) -> None:
        receipt = session.read_record(path, record_id).receipt
        md_path = receipt.backend_ids["path"].removesuffix(".json") + ".md"
        snapshot = session._head()
        md_entry = session._folder(snapshot, path)[f"{record_id}.md"]
        text = session._blob(md_entry.sha, "read the preview").decode()
        session._commit(
            snapshot,
            {md_path: text.replace(old, new).encode()},
            "Edit a preview value by hand (MetaRelay live test)",
            "edit the preview",
        )

    def edit_record(self, session, path, record) -> None:
        receipt = session.read_record(path, record.record_id).receipt
        session._commit(
            session._head(),
            {receipt.backend_ids["path"]: record.model_dump_json(indent=2).encode()},
            "Edit the record by hand (MetaRelay live test)",
            "edit the record",
        )
