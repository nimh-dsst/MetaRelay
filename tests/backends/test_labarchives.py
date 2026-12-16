"""The LabArchives backend, run against the fake LabArchives server.

The real ``labapi`` client talks HTTP to ``FakeLabArchives``, so these tests
exercise the same code path as production. DSST's live run (R1) is the check
that the fake is right.
"""

import hashlib
import json
import urllib.error
import urllib.request
import warnings
from http import HTTPStatus
from urllib.parse import parse_qsl, urlsplit

import pytest

from metarelay import (
    ROOT,
    AuthenticationError,
    BackendUnavailableError,
    ConfigurationError,
    ConflictError,
    Container,
    DuplicateNameWarning,
    LogicalPath,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
    WriteMode,
    auth_flow,
    begin_login,
    complete_login,
    connect,
)
from metarelay.core.auth import AuthFlow
from metarelay.testing import BackendConformance
from metarelay.testing.labarchives_fake import (
    NOT_OWNER,
    FakeLabArchives,
    FakeLabArchivesError,
    serve_fake,
)

pytest.importorskip("labapi")

from metarelay.backends.labarchives import (
    FILES_PAGE,
    RECORDS_PAGE,
    LabArchivesConfig,
    LabArchivesSession,
)

AKID, AKPASS = "test-akid", "test-akpass"
EMAIL, CODE = "ada@example.org", "code-1"
CALLBACK = "http://localhost:8501/callback"
NOTEBOOK = "Lab Notebook"
STUDY = LogicalPath((NOTEBOOK, "Study"))


def follow_login(auth_url: str) -> dict[str, str]:
    """Visit the login page as a browser would; return the callback's query."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    with pytest.raises(urllib.error.HTTPError) as caught:
        urllib.request.build_opener(NoRedirect).open(auth_url)
    return dict(parse_qsl(urlsplit(caught.value.headers["Location"]).query))


def uri_for(base_url: str) -> str:
    return "labarchives://" + urlsplit(base_url).netloc


def config_for(base_url: str, **overrides) -> LabArchivesConfig:
    return LabArchivesConfig(**{"akid": AKID, "akpass": AKPASS, "api_url": base_url, **overrides})


def login(base_url: str, **overrides) -> LabArchivesSession:
    config = config_for(base_url, **overrides)
    challenge = begin_login(uri_for(base_url), CALLBACK, config)
    return complete_login(challenge, follow_login(challenge.auth_url), config)


def notebook_id(fake: FakeLabArchives) -> str:
    """The ID of the notebook every test starts with."""
    return fake._users[EMAIL].notebook_ids[0]


@pytest.fixture
def fake() -> FakeLabArchives:
    fake = FakeLabArchives(akid=AKID, akpass=AKPASS)
    fake.add_user(EMAIL, auth_code=CODE, notebooks=[NOTEBOOK])
    return fake


@pytest.fixture
def base_url(fake: FakeLabArchives):
    with serve_fake(fake) as url:
        yield url


@pytest.fixture
def relogin(base_url: str):
    """Log in again, closed at the end. A session reads the notebooks once, at login."""
    sessions: list[LabArchivesSession] = []

    def _login() -> LabArchivesSession:
        sessions.append(login(base_url))
        return sessions[-1]

    yield _login
    for session in sessions:
        session.close()


class TestLabArchivesBackend(BackendConformance):
    base = LogicalPath((NOTEBOOK,))  # MetaRelay doesn't create notebooks
    records_only_is_a_leaf = True

    @pytest.fixture
    def session(self, fake: FakeLabArchives, base_url: str):
        self.fake = fake
        session = login(base_url)
        yield session
        session.close()

    def edit_preview(self, session, path, record_id, text) -> None:
        receipt = session.read_record(path, record_id).receipt
        self.fake.edit_entry(receipt.backend_ids["preview_entry_id"], text)

    def replace_in_preview(self, session, path, record_id, old, new) -> None:
        eid = session.read_record(path, record_id).receipt.backend_ids["preview_entry_id"]
        self.fake.edit_entry(eid, self.fake.entry_data(eid).replace(old, new))


@pytest.fixture
def session(base_url: str) -> LabArchivesSession:
    session = login(base_url)
    session.ensure_container(STUDY)
    yield session
    session.close()


def records_page(fake: FakeLabArchives, receipt) -> list[dict]:
    return fake.entries_on(receipt.backend_ids["page_id"])


# Connecting and logging in


def test_uses_the_redirect_flow(base_url: str) -> None:
    assert auth_flow(uri_for(base_url)) is AuthFlow.REDIRECT
    with pytest.raises(ConfigurationError, match="browser login"):
        connect(uri_for(base_url))


def test_login_points_at_the_login_page_and_the_session_at_the_uri(base_url: str) -> None:
    config = config_for(base_url)
    challenge = begin_login(uri_for(base_url), CALLBACK, config)
    assert challenge.auth_url.startswith(f"{base_url}/api_user_login?")
    assert challenge.redirect_url == CALLBACK
    assert challenge.destination == uri_for(base_url)
    session = complete_login(challenge, follow_login(challenge.auth_url), config)
    assert session.destination == uri_for(base_url)
    session.close()


def test_default_api_url_is_https_on_the_host() -> None:
    config = LabArchivesConfig(akid=AKID, akpass=AKPASS)
    challenge = begin_login("labarchives://api.labarchives.com", CALLBACK, config)
    assert challenge.auth_url.startswith("https://api.labarchives.com/api_user_login?")


def test_config_reads_its_own_environment_variables(monkeypatch, base_url: str) -> None:
    monkeypatch.setenv("METARELAY_LABARCHIVES_AKID", AKID)
    monkeypatch.setenv("METARELAY_LABARCHIVES_AKPASS", AKPASS)
    monkeypatch.setenv("METARELAY_LABARCHIVES_API_URL", base_url)
    challenge = begin_login(uri_for(base_url), CALLBACK)
    session = complete_login(challenge, follow_login(challenge.auth_url))
    assert session.list_containers(ROOT)


def test_missing_credentials_are_a_configuration_error(monkeypatch) -> None:
    for name in ("AKID", "AKPASS", "API_URL"):
        monkeypatch.delenv(f"METARELAY_LABARCHIVES_{name}", raising=False)
    with pytest.raises(ConfigurationError):
        begin_login("labarchives://api.labarchives.com", CALLBACK)


def test_labapi_variable_names_get_a_hint_without_their_value(monkeypatch) -> None:
    monkeypatch.delenv("METARELAY_LABARCHIVES_AKID", raising=False)
    monkeypatch.setenv("ACCESS_KEYID", "old-akid-value")
    with pytest.raises(ConfigurationError) as caught:
        LabArchivesConfig()
    message = str(caught.value)
    assert "METARELAY_LABARCHIVES_AKID and METARELAY_LABARCHIVES_AKPASS" in message
    assert "old-akid-value" not in message


def test_akpass_is_never_printed() -> None:
    config = LabArchivesConfig(akid=AKID, akpass="very-secret")
    assert "very-secret" not in repr(config)


@pytest.mark.parametrize(
    "uri", ["labarchives://host/notebook", "labarchives://host?x=1", "labarchives://"]
)
def test_rejects_paths_queries_and_missing_hosts(uri: str) -> None:
    with pytest.raises(ConfigurationError):
        begin_login(uri, CALLBACK, LabArchivesConfig(akid=AKID, akpass=AKPASS))


def test_rejects_a_non_http_api_url() -> None:
    with pytest.raises(ConfigurationError):
        LabArchivesConfig(akid=AKID, akpass=AKPASS, api_url="ftp://host")


@pytest.mark.parametrize(
    "params",
    [
        {"error": "access denied"},
        {"email": EMAIL},
        {"email": EMAIL, "auth_code": "wrong"},
    ],
)
def test_failed_login_is_an_authentication_error(base_url: str, params) -> None:
    config = config_for(base_url)
    challenge = begin_login(uri_for(base_url), CALLBACK, config)
    with pytest.raises(AuthenticationError):
        complete_login(challenge, params, config)


def test_wrong_api_password_is_an_authentication_error(base_url: str) -> None:
    with pytest.raises(AuthenticationError):
        login(base_url, akpass="wrong")


def test_unreachable_server_is_unavailable_and_leaks_no_signature(fake: FakeLabArchives) -> None:
    with serve_fake(fake) as url:
        session = login(url)
        session.ensure_container(STUDY)
    # The server is gone; the session still points at it.
    with pytest.raises(BackendUnavailableError) as caught:
        session.list_containers(STUDY)
    assert "sig=" not in str(caught.value)
    assert AKPASS not in str(caught.value)


def test_not_the_owner_is_permission_denied(
    session: LabArchivesSession, fake: FakeLabArchives
) -> None:
    fake.fail_next("insert_node", NOT_OWNER, "Not the notebook owner")
    with pytest.raises(PermissionDeniedError, match="4547") as caught:
        session.ensure_container(STUDY / "Cohort A")
    assert caught.value.__cause__ is None  # labapi errors can carry the signed URL
    assert "sig=" not in str(caught.value)


def test_unrecognized_error_code_is_unavailable(
    session: LabArchivesSession, fake: FakeLabArchives
) -> None:
    fake.fail_next("insert_node", 4999, "Something went wrong", HTTPStatus.INTERNAL_SERVER_ERROR)
    with pytest.raises(BackendUnavailableError, match="4999") as caught:
        session.ensure_container(STUDY / "Cohort A")
    assert caught.value.__cause__ is None
    # The failure was one call only.
    assert session.ensure_container(STUDY / "Cohort A").path == STUDY / "Cohort A"


# How a LogicalPath maps onto the notebook


def test_root_lists_notebooks(fake: FakeLabArchives, base_url: str) -> None:
    fake.add_notebook(EMAIL, "Second")
    session = login(base_url)
    names = {container.name for container in session.list_containers(ROOT)}
    assert names == {NOTEBOOK, "Second"}
    assert all(container.native_id for container in session.list_containers(ROOT))


def test_pages_are_containers_but_the_records_and_files_pages_are_not(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    session.write_file(STUDY, "trace.csv", b"data")
    nbid = receipt.backend_ids["notebook_id"]
    study_id = session.list_containers(LogicalPath((NOTEBOOK,)))[0].native_id
    page_id = fake.add_node(nbid, study_id, "Someone's page", is_page=True)

    assert session.list_containers(STUDY) == [
        Container(path=STUDY / "Someone's page", native_id=page_id, holds_records=True)
    ]
    assert session.list_containers(STUDY / "Someone's page") == []


def test_holds_records_makes_a_page_that_holds_records_and_files(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    path = STUDY / "M1"
    container = session.ensure_container(path, holds_records=True)
    [node] = [node for node in fake._nodes.values() if node.name == "M1"]
    assert node.is_page and node.tree_id == container.native_id

    receipt = session.write_record(path, make_record())
    session.write_file(path, "trace.csv", b"data")
    assert receipt.backend_ids["page_id"] == container.native_id
    assert receipt.container == container
    captions = [entry["data"] for entry in fake.entries_on(container.native_id)]
    preview_id = receipt.backend_ids["preview_entry_id"]
    assert captions[1:] == [
        f"MetaRelay record | fiber-1 | preview {preview_id} | checksum {receipt.preview_checksum} "
        f"| record {receipt.checksum}",
        "MetaRelay file | trace.csv",
    ]
    assert not any(node.name in {RECORDS_PAGE, FILES_PAGE} for node in fake._nodes.values())


def test_a_page_made_in_labarchives_holds_records(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    # Chronoxiv's layout: records on pages someone (or an older tool) already made.
    study = session.list_containers(LogicalPath((NOTEBOOK,)))[0]
    page_id = fake.add_node(
        session.list_containers(ROOT)[0].native_id, study.native_id, "Equipment", is_page=True
    )
    record = make_record()
    receipt = session.write_record(STUDY / "Equipment", record)
    assert receipt.backend_ids["page_id"] == page_id
    assert session.read_record(STUDY / "Equipment", "fiber-1").record == record
    assert session.ensure_container(STUDY / "Equipment").native_id == page_id


def test_a_folder_and_a_page_with_the_same_name(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    # Chronoxiv can have a cohort folder named Equipment next to the Equipment page.
    folder = session.ensure_container(STUDY / "Equipment")
    study = session.list_containers(LogicalPath((NOTEBOOK,)))[0]
    notebook_id = session.list_containers(ROOT)[0].native_id
    page_id = fake.add_node(notebook_id, study.native_id, "Equipment", is_page=True)

    # Records use the page...
    receipt = session.write_record(STUDY / "Equipment", make_record())
    assert receipt.backend_ids["page_id"] == page_id
    assert session.read_record(STUDY / "Equipment", "fiber-1").receipt.container.holds_records
    assert [r.record.record_id for r in session.list_records(STUDY / "Equipment")] == ["fiber-1"]
    assert session.write_file(STUDY / "Equipment", "a.csv", b"x").container.native_id == page_id
    assert session.ensure_container(STUDY / "Equipment", holds_records=True).native_id == page_id
    # ...and container operations use the folder.
    assert session.ensure_container(STUDY / "Equipment") == folder
    cohort = session.ensure_container(STUDY / "Equipment" / "Cohort A")
    assert session.list_containers(STUDY / "Equipment") == [cohort]
    assert not any(node.name == RECORDS_PAGE for node in fake._nodes.values())


def test_a_shared_name_is_ambiguous_and_the_error_names_each_one_by_id(
    session: LabArchivesSession, fake: FakeLabArchives, relogin, make_record
) -> None:
    nbid = notebook_id(fake)
    study = session.ensure_container(STUDY).native_id
    a, b = (fake.add_node(nbid, study, "M1", is_page=True) for _ in "ab")
    with pytest.raises(ConflictError) as caught:
        session.write_record(STUDY / "M1", make_record())
    assert str(caught.value) == (
        f"'Lab Notebook/Study' has 2 pages named 'M1'. Use 'M1 (id {a})' or 'M1 (id {b})', "
        "or rename one in LabArchives."
    )

    # Three or more are listed as "one of".
    studies = [study, *(fake.add_node(nbid, "0", "Study", is_page=False) for _ in "ab")]
    with pytest.raises(ConflictError) as caught:
        session.list_containers(STUDY)
    choices = ", ".join(f"'Study (id {folder})'" for folder in studies)
    assert str(caught.value) == (
        f"'Lab Notebook' has 3 folders named 'Study'. Use one of {choices}, "
        "or rename one in LabArchives."
    )

    second = fake.add_notebook(EMAIL, NOTEBOOK)
    with pytest.raises(ConflictError) as caught:
        relogin().list_containers(LogicalPath((NOTEBOOK,)))
    # labapi, not MetaRelay, decides the order of notebooks.
    assert str(caught.value) in {
        f"You have 2 notebooks named {NOTEBOOK!r}. "
        f"Use '{NOTEBOOK} (nbid {one})' or '{NOTEBOOK} (nbid {other})', "
        "or rename one in LabArchives."
        for one, other in ((nbid, second), (second, nbid))
    }


def test_notebooks_with_the_same_name_are_found_by_id(
    fake: FakeLabArchives, relogin, make_record
) -> None:
    second = fake.add_notebook(EMAIL, NOTEBOOK)
    session = relogin()
    path = LogicalPath((f"{NOTEBOOK} (nbid {second})", "Study"))

    session.ensure_container(path)
    record = make_record()
    receipt = session.write_record(path, record)
    assert receipt.backend_ids["notebook_id"] == second
    assert session.read_record(path, "fiber-1").record == record
    # Everything went into the second notebook; the first is untouched.
    assert {node.notebook_id for node in fake._nodes.values()} == {second}
    with pytest.raises(NotFoundError, match=r"^No notebook named 'Other \(nbid "):
        session.list_containers(LogicalPath((f"Other (nbid {second})",)))  # name and ID agree
    with pytest.raises(NotFoundError, match=rf"^No notebook named '{NOTEBOOK} \(id "):
        session.list_containers(LogicalPath((f"{NOTEBOOK} (id {second})",)))  # "nbid" only


def test_folders_and_pages_with_the_same_name_are_found_by_id(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    nbid, study = notebook_id(fake), session.ensure_container(STUDY).native_id
    cohorts = [fake.add_node(nbid, study, "Cohort", is_page=False) for _ in "ab"]
    pages = [fake.add_node(nbid, cohorts[1], "M1", is_page=True) for _ in "ab"]

    cohort = STUDY / f"Cohort (id {cohorts[1]})"
    made = session.ensure_container(cohort / "Session 1")
    assert fake._nodes[made.native_id].parent_id == cohorts[1]
    receipt = session.write_record(cohort / f"M1 (id {pages[1]})", make_record())
    assert receipt.backend_ids["page_id"] == pages[1]
    assert receipt.container.path == cohort / f"M1 (id {pages[1]})"
    assert session.list_records(cohort / f"M1 (id {pages[0]})") == []


def test_an_id_finds_its_node_before_a_node_literally_named_with_it(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    nbid, study = notebook_id(fake), session.ensure_container(STUDY).native_id
    runs = [fake.add_node(nbid, study, "Run", is_page=True) for _ in "ab"]
    literal = fake.add_node(nbid, study, f"Run (id {runs[0]})", is_page=True)
    no_such_id = fake.add_node(nbid, study, "Run (id nope)", is_page=True)

    receipt = session.write_record(STUDY / f"Run (id {runs[0]})", make_record())
    assert receipt.backend_ids["page_id"] == runs[0]
    receipt = session.write_record(STUDY / "Run (id nope)", make_record())
    assert receipt.backend_ids["page_id"] == no_such_id

    # The literal page is listed with its own ID too, so no two listed names are the same.
    with pytest.warns(DuplicateNameWarning):
        names = {c.native_id: c.name for c in session.list_containers(STUDY)}
    assert names == {
        runs[0]: f"Run (id {runs[0]})",
        runs[1]: f"Run (id {runs[1]})",
        literal: f"Run (id {runs[0]}) (id {literal})",
        no_such_id: "Run (id nope)",
    }


def test_a_mistyped_id_is_not_found_and_creates_nothing(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    nbid, study = notebook_id(fake), session.ensure_container(STUDY).native_id
    a, b = (fake.add_node(nbid, study, "Cohort", is_page=False) for _ in "ab")
    m1 = fake.add_node(nbid, study, "M1", is_page=True)
    before = len(fake._nodes)

    for path in (STUDY / "Cohort (id typo)", STUDY / "Cohort (id typo)" / "Session 1"):
        with pytest.raises(NotFoundError) as caught:
            session.ensure_container(path)
        assert str(caught.value) == (
            "'Lab Notebook/Study' has no folder or page named 'Cohort' with ID 'typo'. "
            f"Use 'Cohort (id {a})' or 'Cohort (id {b})'."
        )
    with pytest.raises(NotFoundError) as caught:
        session.write_record(STUDY / "M1 (id typo)", make_record())
    assert str(caught.value) == (
        f"'Lab Notebook/Study' has no folder or page named 'M1' with ID 'typo'. Use 'M1 (id {m1})'."
    )
    with pytest.raises(NotFoundError) as caught:
        session.ensure_container(LogicalPath((f"{NOTEBOOK} (nbid typo)", "Study")))
    assert str(caught.value) == (
        f"You have no notebook named {NOTEBOOK!r} with ID 'typo'. Use '{NOTEBOOK} (nbid {nbid})'."
    )
    assert len(fake._nodes) == before


def test_a_name_ending_in_parentheses_is_an_ordinary_name(
    session: LabArchivesSession, fake: FakeLabArchives
) -> None:
    # Only "(id <ID>)" carries an ID. "Session (2)" next to "Session" is a new folder.
    sibling = session.ensure_container(STUDY / "Session")
    made = session.ensure_container(STUDY / "Session (2)")
    assert made.native_id != sibling.native_id
    assert fake._nodes[made.native_id].name == "Session (2)"
    assert session.ensure_container(STUDY / "Session (2)").native_id == made.native_id
    run = session.ensure_container(STUDY / "Run (7)", holds_records=True)
    assert fake._nodes[run.native_id].name == "Run (7)"
    # A folder marked "nbid" is not marked: only notebooks are.
    other = session.ensure_container(STUDY / "Session (nbid 2)")
    assert fake._nodes[other.native_id].name == "Session (nbid 2)"


def test_an_id_a_path_cant_hold_is_percent_encoded(
    fake: FakeLabArchives, relogin, make_record
) -> None:
    # Real LabArchives IDs look like base64, which can contain "/".
    odd = fake.add_notebook(EMAIL, NOTEBOOK, nbid="NB/1%")
    session = relogin()
    with pytest.warns(DuplicateNameWarning):
        names = [c.name for c in session.list_containers(ROOT)]
    assert sorted(names) == [
        f"{NOTEBOOK} (nbid NB%2F1%25)",
        f"{NOTEBOOK} (nbid {notebook_id(fake)})",
    ]

    notebook = LogicalPath((f"{NOTEBOOK} (nbid NB%2F1%25)",))
    folder = session.ensure_container(notebook / "Study")
    assert fake._nodes[folder.native_id].notebook_id == odd
    # A path name can't hold a control character, so DEL is encoded too.
    pages = [
        fake.add_node(odd, folder.native_id, "M1", is_page=True, tree_id=tree_id)
        for tree_id in ("T/1", "T 2(x)", "T\x7f3")
    ]
    with pytest.warns(DuplicateNameWarning):
        listed = session.list_containers(notebook / "Study")
    assert [c.name for c in listed] == ["M1 (id T%2F1)", "M1 (id T%202%28x%29)", "M1 (id T%7F3)"]
    for container, page in zip(listed, pages, strict=True):
        receipt = session.write_record(container.path, make_record())
        assert receipt.backend_ids["page_id"] == page


def test_listings_add_the_id_to_shared_names_only_and_warn(fake: FakeLabArchives, relogin) -> None:
    first = notebook_id(fake)
    second = fake.add_notebook(EMAIL, NOTEBOOK)
    fake.add_notebook(EMAIL, "Other")
    session = relogin()
    with pytest.warns(DuplicateNameWarning) as caught:
        names = [c.name for c in session.list_containers(ROOT)]
    # labapi, not MetaRelay, decides the order of notebooks.
    assert sorted(names) == [f"{NOTEBOOK} (nbid {first})", f"{NOTEBOOK} (nbid {second})", "Other"]
    shared = ", ".join(repr(name) for name in names if name != "Other")
    assert [str(w.message) for w in caught] == [
        "More than one of your notebooks has the same name, so MetaRelay lists them with "
        f"their LabArchives IDs: {shared}. Use these names to address them. "
        "Nothing was renamed in LabArchives."
    ]

    top = LogicalPath((f"{NOTEBOOK} (nbid {first})",))
    session.ensure_container(top / "Equipment")
    fake.add_node(first, "0", "Equipment", is_page=True)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # one folder and one page may share a name: no warning
        assert [c.name for c in session.list_containers(top)] == ["Equipment", "Equipment"]

    m1 = [fake.add_node(first, "0", "M1", is_page=True) for _ in "ab"]
    with pytest.warns(DuplicateNameWarning) as caught:
        listed = session.list_containers(top)
    assert [c.name for c in listed] == [
        "Equipment",
        "Equipment",
        f"M1 (id {m1[0]})",
        f"M1 (id {m1[1]})",
    ]
    assert [str(w.message) for w in caught] == [
        f"More than one folder or page in {str(top)!r} has the same name, so MetaRelay lists "
        f"them with their LabArchives IDs: 'M1 (id {m1[0]})', 'M1 (id {m1[1]})'. "
        "Use these names to address them. Nothing was renamed in LabArchives."
    ]


def test_every_listed_name_finds_what_was_listed(
    fake: FakeLabArchives, relogin, make_record
) -> None:
    first = notebook_id(fake)
    fake.add_notebook(EMAIL, NOTEBOOK)
    folders = [fake.add_node(first, "0", "Cohort", is_page=False) for _ in "ab"]
    for folder in folders:
        fake.add_node(first, folder, "M1", is_page=True)
        fake.add_node(first, folder, "M1", is_page=True)
    # A folder and two pages with one name, and a page and two folders: every
    # one of them is listed with its ID, whichever kind a lookup would prefer.
    fake.add_node(first, "0", "Equipment", is_page=False)
    for _ in "ab":
        fake.add_node(first, "0", "Equipment", is_page=True)
    fake.add_node(first, "0", "Animals", is_page=True)
    for _ in "ab":
        fake.add_node(first, "0", "Animals", is_page=False)
    # A page literally named what another page is listed as.
    runs = [fake.add_node(first, "0", "Run", is_page=True) for _ in "ab"]
    fake.add_node(first, "0", f"Run (id {runs[0]})", is_page=True)
    # One name in its two Unicode spellings is one name.
    for spelling in ("Mäuse", "Mäuse"):
        fake.add_node(first, "0", spelling, is_page=False)
    session = relogin()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DuplicateNameWarning)
        pending, seen = list(session.list_containers(ROOT)), 0
        listings = [pending[:]]
        while pending:
            container = pending.pop()
            seen += 1
            again = session.ensure_container(container.path, holds_records=container.holds_records)
            assert again.native_id == container.native_id
            # Records go on the page itself, or on the records page inside the folder.
            page_id = session.write_record(container.path, make_record()).backend_ids["page_id"]
            if container.holds_records:
                assert page_id == container.native_id
                assert session.list_containers(container.path) == []
            else:
                is_notebook = len(container.path.parts) == 1
                folder_id = "0" if is_notebook else container.native_id
                assert fake._nodes[page_id].parent_id == folder_id
                listings.append(session.list_containers(container.path))
                pending += listings[-1]
    # notebooks 2, Cohort folders 2, M1 pages 4, Equipment 3, Animals 3, Run 3, Mäuse 2
    assert seen == 19
    for listing in listings:  # one name per node (a folder and a page may share one)
        assert len({(c.name, c.holds_records) for c in listing}) == len(listing)


def test_the_records_page_is_not_a_folder_or_page_to_look_up(
    session: LabArchivesSession, make_record
) -> None:
    session.write_record(STUDY, make_record())  # makes Study's records page
    with pytest.raises(NotFoundError):
        session.list_containers(STUDY / RECORDS_PAGE)


@pytest.mark.parametrize("name", [RECORDS_PAGE, FILES_PAGE])
def test_reserved_page_names_are_refused(
    session: LabArchivesSession, fake: FakeLabArchives, name: str
) -> None:
    before = len(fake._nodes)
    with pytest.raises(ValidationError, match="Choose another name"):
        session.ensure_container(STUDY / "New folder" / name, holds_records=True)
    assert len(fake._nodes) == before


def test_nothing_is_found_inside_a_page(session: LabArchivesSession) -> None:
    session.ensure_container(STUDY / "M1", holds_records=True)
    with pytest.raises(NotFoundError, match="is a page"):
        session.list_records(STUDY / "M1" / "Session 1")
    with pytest.raises(NotFoundError, match="is a page"):
        session.list_containers(STUDY / "M1" / "Session 1")


def test_receipts_from_reads_name_the_container(session: LabArchivesSession, make_record) -> None:
    folder = session.list_containers(LogicalPath((NOTEBOOK,)))[0]
    session.write_record(STUDY, make_record())
    assert session.read_record(STUDY, "fiber-1").receipt.container == folder
    assert session.list_records(STUDY)[0].receipt.container == folder


def test_records_live_on_a_page_in_the_folder(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    record = make_record()
    receipt = session.write_record(STUDY, record)

    [preview, attachment] = records_page(fake, receipt)  # the preview is made first
    assert attachment["part_type"] == "Attachment"
    assert attachment["data"] == (
        f"MetaRelay record | fiber-1 | preview {preview['eid']} "
        f"| checksum {receipt.preview_checksum} | record {receipt.checksum}"
    )
    assert receipt.preview_checksum == hashlib.sha256(preview["data"].encode()).hexdigest()
    assert attachment["filename"] == "fiber-1.json"
    assert json.loads(attachment["content"])["record_id"] == "fiber-1"
    assert preview["part_type"] == "text entry"
    assert preview["data"].startswith("<!-- metarelay-record:fiber-1 -->")
    assert "<table" in preview["data"]
    assert receipt.backend_ids == {
        "notebook_id": receipt.backend_ids["notebook_id"],
        "page_id": receipt.backend_ids["page_id"],
        "attachment_entry_id": attachment["eid"],
        "preview_entry_id": preview["eid"],
    }


def test_ensuring_a_container_creates_no_pages(
    session: LabArchivesSession, fake: FakeLabArchives
) -> None:
    session.ensure_container(STUDY / "Cohort A")
    assert ("entries", "add_entry") not in fake.calls
    assert ("tree_tools", "insert_node") in fake.calls
    assert not any(node.is_page for node in fake._nodes.values())


def test_a_missing_notebook_is_not_created(
    session: LabArchivesSession, fake: FakeLabArchives
) -> None:
    for path in (LogicalPath(("Lab Notbook",)), LogicalPath(("Lab Notbook", "Study"))):
        with pytest.raises(NotFoundError, match="doesn't create notebooks"):
            session.ensure_container(path)
    assert {c.name for c in session.list_containers(ROOT)} == {NOTEBOOK}
    assert ("notebooks", "create_notebook") not in fake.calls


def test_names_that_look_like_path_escapes(session: LabArchivesSession, make_record) -> None:
    path = LogicalPath((NOTEBOOK, r"a\b", "c\\"))
    session.ensure_container(path)
    assert {c.name for c in session.list_containers(LogicalPath((NOTEBOOK,)))} >= {r"a\b"}
    record = make_record()
    session.write_record(path, record)
    assert session.read_record(path, "fiber-1").record == record


def test_names_a_path_cannot_hold_are_listed_with_their_ids(
    session: LabArchivesSession, fake: FakeLabArchives, base_url: str, make_record
) -> None:
    # A dated folder like "11/12/2026" is listed, and its listed name finds it.
    notebook = session.list_containers(ROOT)[0]
    nodes = {
        "Cohort A/B": fake.add_node(notebook.native_id, "0", "Cohort A/B", is_page=False),
        "11/12/2026": fake.add_node(notebook.native_id, "0", "11/12/2026", is_page=True),
        " padded ": fake.add_node(notebook.native_id, "0", " padded ", is_page=False),
        "50% done": fake.add_node(notebook.native_id, "0", "50% done", is_page=False),
    }
    dated = fake.add_notebook(EMAIL, "2026/27")
    with pytest.warns(DuplicateNameWarning) as caught:
        listed = session.list_containers(LogicalPath((NOTEBOOK,)))
    assert sorted(c.name for c in listed) == sorted(
        [
            "Study",
            "50% done",  # a path can hold it: the plain name
            f"Cohort A%2FB (id {nodes['Cohort A/B']})",
            f"11%2F12%2F2026 (id {nodes['11/12/2026']})",
            f"%20padded%20 (id {nodes[' padded ']})",
        ]
    )
    assert [str(w.message) for w in caught] == [
        "Some names can't be path names as they are, so MetaRelay lists them with their "
        f"LabArchives IDs: {', '.join(repr(c.name) for c in listed if '(id ' in c.name)}. "
        "Use these names to address them. Nothing was renamed in LabArchives."
    ]
    by_id = {c.native_id: c for c in listed}
    page = by_id[nodes["11/12/2026"]]
    assert page.holds_records
    record = make_record()
    session.write_record(page.path, record)
    assert session.read_record(page.path, "fiber-1").record == record
    folder = by_id[nodes["Cohort A/B"]]
    assert session.ensure_container(folder.path).native_id == folder.native_id
    made = session.ensure_container(folder.path / "M1")
    assert {c.native_id for c in session.list_containers(folder.path)} == {made.native_id}

    fresh = login(base_url)  # the notebook list is read at login
    with pytest.warns(DuplicateNameWarning):
        notebooks = fresh.list_containers(ROOT)
    assert sorted(c.name for c in notebooks) == sorted([NOTEBOOK, f"2026%2F27 (nbid {dated})"])
    (listed_dated,) = [c for c in notebooks if c.native_id == dated]
    made = fresh.ensure_container(listed_dated.path / "Study")
    assert fake._nodes[made.native_id].notebook_id == dated


def test_a_duplicate_name_with_a_percent_sign_decodes_back(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    # The name part of the ID form always encodes "%", so it decodes exactly.
    notebook = session.list_containers(ROOT)[0]
    pages = [fake.add_node(notebook.native_id, "0", "a%2Fb", is_page=True) for _ in "xy"]
    fake.add_node(notebook.native_id, "0", "a/b", is_page=True)
    with pytest.warns(DuplicateNameWarning):
        listed = session.list_containers(LogicalPath((NOTEBOOK,)))
    named = {c.native_id: c.name for c in listed}
    assert [named[page] for page in pages] == [f"a%252Fb (id {page})" for page in pages]
    for page in pages:
        receipt = session.write_record(LogicalPath((NOTEBOOK, named[page])), make_record())
        assert receipt.backend_ids["page_id"] == page


def test_names_match_whatever_their_unicode_spelling(
    session: LabArchivesSession, fake: FakeLabArchives, base_url: str, make_record
) -> None:
    # "Mäuse" typed on one machine and on another can arrive as two spellings.
    composed, decomposed = "M\u00e4use", "Ma\u0308use"
    notebook = session.list_containers(ROOT)[0]
    fake.add_node(notebook.native_id, "0", composed, is_page=False)
    fake.add_notebook(EMAIL, "Notizbuch f\u00fcr Ma\u0308use")
    session.ensure_container(LogicalPath((NOTEBOOK, decomposed)))
    names = [c.name for c in session.list_containers(LogicalPath((NOTEBOOK,)))]
    assert names.count(composed) == 1 and decomposed not in names
    session.write_record(LogicalPath((NOTEBOOK, decomposed)), make_record())
    assert session.read_record(LogicalPath((NOTEBOOK, composed)), "fiber-1")
    fresh = login(base_url)  # the notebook list is read at login
    fresh.ensure_container(LogicalPath(("Notizbuch fu\u0308r M\u00e4use", "Study")))


def test_a_receipt_for_another_record_is_refused(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    # Its preview ID would point the write at the other record's preview.
    first = session.write_record(STUDY, make_record("a"))
    before = records_page(fake, first)
    with pytest.raises(ValidationError, match=r"'a'.*'b'"):
        session.write_record(STUDY, make_record("b"), prior_receipt=first)
    assert records_page(fake, first) == before


def test_records_at_the_root_are_refused(session: LabArchivesSession, make_record) -> None:
    with pytest.raises(ValidationError, match="notebook"):
        session.write_record(ROOT, make_record())
    assert session.list_records(ROOT) == []


# Records next to other people's entries


def test_other_entries_on_the_page_are_left_alone(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    # Records Chronoxiv wrote before MetaRelay (Chronoxiv migrates them, #38),
    # and a note a person adds later.
    study = session.list_containers(LogicalPath((NOTEBOOK,)))[0]
    page_id = fake.add_node(
        session.list_containers(ROOT)[0].native_id, study.native_id, "Equipment", is_page=True
    )
    fake.add_text_entry(page_id, "<!-- chronoxiv-record:equipment --><p>Equipment</p>")
    for filename, caption in [
        ("equipment.json", "ChronoXIV metadata | equipment | equipment"),
        ("M1.json", "ChronoXIV metadata | implant | implant:M1"),
        ("M2.json", "ChronoXIV metadata | surgery | surgery:M2"),
    ]:
        fake.add_attachment(page_id, filename, b'{"schema_version": 3}', caption)
    old_entries = fake.entries_on(page_id)

    # Same file name as Chronoxiv's equipment attachment.
    receipt = session.write_record(STUDY / "Equipment", make_record("equipment"))
    fake.add_text_entry(page_id, "<p>Lab notes</p>")  # a person's note after ours
    updated = make_record("equipment", diameter_um=200.0)
    session.write_record(STUDY / "Equipment", updated, prior_receipt=receipt)

    assert fake.entries_on(page_id)[: len(old_entries)] == old_entries
    assert fake.entries_on(page_id)[-1]["data"] == "<p>Lab notes</p>"
    assert [stored.record for stored in session.list_records(STUDY / "Equipment")] == [updated]


def test_an_update_replaces_entries_in_place(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    first = session.write_record(STUDY, make_record())
    second = session.write_record(STUDY, make_record(diameter_um=200.0), prior_receipt=first)
    assert second.backend_ids == first.backend_ids
    assert len(records_page(fake, second)) == 2


def test_reads_are_never_stale(base_url: str, make_record) -> None:
    mine, theirs = login(base_url), login(base_url)
    mine.ensure_container(STUDY)
    mine.write_record(STUDY, make_record())
    assert theirs.read_record(STUDY, "fiber-1").record.payload["diameter_um"] == 400.0
    mine.write_record(STUDY, make_record(diameter_um=200.0), mode=WriteMode.FORCE)
    assert theirs.read_record(STUDY, "fiber-1").record.payload["diameter_um"] == 200.0
    theirs.ensure_container(STUDY / "New")
    assert {c.name for c in mine.list_containers(STUDY)} == {"New"}


def tree_reads(fake: FakeLabArchives) -> int:
    return fake.calls.count(("tree_tools", "get_tree_level"))


def test_an_operation_reads_each_folder_level_once(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    for record_id in "abc":
        session.write_record(STUDY, make_record(record_id))

    def read_all() -> int:
        before = tree_reads(fake)
        for record_id in "abc":
            session.read_record(STUDY, record_id)
        return tree_reads(fake) - before

    # The notebook and Study, read again by every call outside an operation.
    assert read_all() == 6
    with session.operation():
        assert read_all() == 2
        with session.operation():  # nested: still the same operation
            assert read_all() == 0
    assert read_all() == 6
    with pytest.raises(NotFoundError), session.operation():
        session.read_record(STUDY, "missing")
    assert read_all() == 6  # an error ends the operation too
    with session.operation():  # a new operation reads fresh once
        assert read_all() == 2


@pytest.mark.parametrize("on_a_page", [False, True])
def test_an_operation_still_reads_entries_fresh(
    session: LabArchivesSession,
    fake: FakeLabArchives,
    base_url: str,
    make_record,
    on_a_page: bool,
) -> None:
    # A folder keeps records and files on pages of its own; a page holds them itself.
    where = STUDY / "Run" if on_a_page else STUDY
    session.ensure_container(where, holds_records=on_a_page)
    theirs = login(base_url)
    session.write_record(where, make_record())
    session.write_file(where, "notes.txt", b"mine")
    with session.operation():
        receipt = session.read_record(where, "fiber-1").receipt
        session.write_file(where, "notes.txt", b"mine again")
        theirs.write_record(where, make_record("b"))
        assert [r.record.record_id for r in session.list_records(where)] == ["b", "fiber-1"]
        theirs.write_file(where, "trace.csv", b"theirs")
        file_receipt = session.write_file(where, "trace.csv", b"mine")
        fake.edit_entry(receipt.backend_ids["preview_entry_id"], "<p>edited by hand</p>")
        with pytest.raises(ConflictError):
            session.write_record(where, make_record(diameter_um=1.0), prior_receipt=receipt)
    # Their file was replaced, not written a second time beside it.
    page = fake._entries[file_receipt.native_id].page_id
    captions = [entry["data"] for entry in fake.entries_on(page)]
    assert captions.count("MetaRelay file | trace.csv") == 1


def test_an_operation_does_not_miss_a_records_page_made_during_it(
    session: LabArchivesSession, base_url: str, make_record
) -> None:
    empty = STUDY / "Empty"
    session.ensure_container(empty)
    theirs = login(base_url)
    with session.operation():
        assert session.list_records(empty) == []
        theirs.write_record(empty, make_record(diameter_um=200.0))
        # Their record is found and conflicts, instead of being written beside.
        with pytest.raises(ConflictError):
            session.write_record(empty, make_record())
    assert theirs.read_record(empty, "fiber-1").record.payload["diameter_um"] == 200.0


def test_an_operation_does_not_repeat_a_create_whose_reply_was_lost(
    session: LabArchivesSession, fake: FakeLabArchives, monkeypatch
) -> None:
    insert = fake._insert_node

    def lost_reply(user, query):
        insert(user, query)
        raise FakeLabArchivesError(0, "Gateway timeout", HTTPStatus.GATEWAY_TIMEOUT)

    with session.operation():
        session.list_containers(STUDY)
        monkeypatch.setattr(fake, "_insert_node", lost_reply)
        with pytest.raises(BackendUnavailableError):
            session.ensure_container(STUDY / "Cohort")
        monkeypatch.setattr(fake, "_insert_node", insert)
        session.ensure_container(STUDY / "Cohort")
    assert [n.name for n in fake._nodes.values()].count("Cohort") == 1


def test_an_operation_sees_what_it_creates(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    run = STUDY / "Run"
    with session.operation():
        session.ensure_container(run, holds_records=True)
        assert [c.name for c in session.list_containers(STUDY)] == ["Run"]
        session.write_record(run, make_record())
        assert session.read_record(run, "fiber-1").record.record_id == "fiber-1"
        with pytest.raises(ValidationError, match="is a page"):
            session.ensure_container(run / "Inside")
        session.ensure_container(STUDY / "Cohort")
        session.write_record(STUDY / "Cohort", make_record("b"))
        assert [r.record.record_id for r in session.list_records(STUDY / "Cohort")] == ["b"]
    nodes = [n.name for n in fake._nodes.values()]
    assert nodes.count("Run") == nodes.count("Cohort") == nodes.count(RECORDS_PAGE) == 1


def test_an_operation_still_refuses_a_shared_name(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    study = session.ensure_container(STUDY).native_id
    for _ in "ab":
        fake.add_node(notebook_id(fake), study, "M1", is_page=True)
    with session.operation():
        with pytest.warns(DuplicateNameWarning):
            session.list_containers(STUDY)
        with pytest.raises(ConflictError, match="has 2 pages named 'M1'"):
            session.write_record(STUDY / "M1", make_record())


def test_damaged_record_conflicts_and_force_repairs_it(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    fake.replace_attachment(receipt.backend_ids["attachment_entry_id"], b"{not json")

    with pytest.raises(ValidationError, match="not a valid record"):
        session.read_record(STUDY, "fiber-1")
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(), prior_receipt=receipt)
    session.write_record(STUDY, make_record(), mode=WriteMode.FORCE)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 400.0}


def test_missing_preview_is_restored(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    fake.delete_entry(receipt.backend_ids["preview_entry_id"])
    again = session.write_record(STUDY, make_record(), prior_receipt=receipt)
    new_preview = again.backend_ids["preview_entry_id"]
    assert new_preview != receipt.backend_ids["preview_entry_id"]
    assert len(records_page(fake, again)) == 2
    # The caption now names the new preview, and the record itself is unchanged.
    attachment = next(e for e in records_page(fake, again) if e["part_type"] == "Attachment")
    assert attachment["data"].endswith(
        f"| preview {new_preview} | checksum {again.preview_checksum} | record {again.checksum}"
    )
    assert again.conflict_token == receipt.conflict_token


# The attachment edited by hand (the caption holds the record checksum MetaRelay wrote)


def replace_by_hand(fake: FakeLabArchives, receipt, record) -> None:
    """Upload a new version of the record's attachment, as a person would."""
    data = record.model_dump_json(indent=2).encode()
    fake.replace_attachment(receipt.backend_ids["attachment_entry_id"], data)


def test_attachment_edited_by_hand_conflicts_after_a_read(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    replace_by_hand(fake, receipt, make_record(diameter_um=420))

    # The read's receipt matches the edited attachment; the caption doesn't.
    from_read = session.read_record(STUDY, "fiber-1").receipt
    with pytest.raises(ConflictError, match="edited directly at the destination"):
        session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=from_read)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 420.0}

    session.write_record(STUDY, make_record(diameter_um=200), mode=WriteMode.FORCE)
    assert session.read_record(STUDY, "fiber-1").record.payload == {"diameter_um": 200.0}


def test_writing_the_edited_content_takes_it_as_written(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    replace_by_hand(fake, receipt, make_record(diameter_um=420))
    from_read = session.read_record(STUDY, "fiber-1").receipt

    # Nothing to write, but the caption now holds the edited record's checksum,
    # so the next write isn't refused.
    same = session.write_record(STUDY, make_record(diameter_um=420), prior_receipt=from_read)
    assert same.conflict_token == from_read.conflict_token
    session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=same)


def test_captions_without_the_record_checksum_cant_tell_until_rewritten(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    attachment_id = receipt.backend_ids["attachment_entry_id"]
    old_caption = fake.entry_data(attachment_id).rsplit(" | record ", 1)[0]
    fake.edit_entry(attachment_id, old_caption)  # as an earlier version wrote it

    # As before: a receipt read after the edit can't tell it from MetaRelay's write.
    replace_by_hand(fake, receipt, make_record(diameter_um=420))
    from_read = session.read_record(STUDY, "fiber-1").receipt
    updated = session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=from_read)

    # That write added the record checksum, so the next hand edit is caught.
    replace_by_hand(fake, updated, make_record(diameter_um=420))
    from_read = session.read_record(STUDY, "fiber-1").receipt
    with pytest.raises(ConflictError, match="edited directly at the destination"):
        session.write_record(STUDY, make_record(diameter_um=300), prior_receipt=from_read)


# Finding the preview again (the caption names it)


def test_preview_edit_without_its_marker_conflicts(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    preview_id = receipt.backend_ids["preview_entry_id"]
    fake.edit_entry(preview_id, "<p>Diameter is really 420 um</p>")  # marker gone

    # With no preview ID in the receipt, only the caption can find the edited entry.
    ids = {k: v for k, v in receipt.backend_ids.items() if k != "preview_entry_id"}
    older = receipt.model_copy(update={"backend_ids": ids})
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=older)
    assert len(records_page(fake, receipt)) == 2

    # A read finds it by the caption alone too, and the edit still conflicts.
    from_read = session.read_record(STUDY, "fiber-1").receipt
    assert from_read.backend_ids["preview_entry_id"] == preview_id
    assert from_read.preview_checksum == receipt.preview_checksum  # as last written
    with pytest.raises(ConflictError):
        session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=from_read)
    # Forcing replaces the edited entry instead of adding a second preview.
    forced = session.write_record(STUDY, make_record(diameter_um=200), mode=WriteMode.FORCE)
    assert forced.backend_ids["preview_entry_id"] == preview_id
    assert len(records_page(fake, receipt)) == 2


def test_previews_are_found_when_labarchives_strips_comments(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    fake.strip_html_comments = True
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    assert "<!--" not in records_page(fake, receipt)[0]["data"]
    updated = session.write_record(STUDY, make_record(diameter_um=200), prior_receipt=receipt)
    session.write_record(STUDY, make_record(diameter_um=200))  # unchanged: nothing to do

    assert updated.backend_ids["preview_entry_id"] == receipt.backend_ids["preview_entry_id"]
    assert len(records_page(fake, receipt)) == 2
    stored = session.read_record(STUDY, "fiber-1")
    assert stored.receipt.preview_checksum == updated.preview_checksum
    assert [item.record.record_id for item in session.list_records(STUDY)] == ["fiber-1"]


def test_captions_from_before_they_named_the_preview_still_work(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record(diameter_um=400))
    attachment_id = receipt.backend_ids["attachment_entry_id"]
    fake.edit_entry(attachment_id, "MetaRelay record | fiber-1")  # the old caption

    stored = session.read_record(STUDY, "fiber-1")  # found by its marker
    assert stored.receipt.backend_ids["preview_entry_id"] == receipt.backend_ids["preview_entry_id"]
    assert [item.record.record_id for item in session.list_records(STUDY)] == ["fiber-1"]
    # With no checksum in the caption, the read uses the preview as it is now.
    assert stored.receipt.preview_checksum == receipt.preview_checksum
    updated = session.write_record(
        STUDY, make_record(diameter_um=200), prior_receipt=stored.receipt
    )
    attachment = next(e for e in records_page(fake, receipt) if e["eid"] == attachment_id)
    assert attachment["data"] == (
        f"MetaRelay record | fiber-1 | preview {receipt.backend_ids['preview_entry_id']} "
        f"| checksum {updated.preview_checksum} | record {updated.checksum}"
    )


def test_caption_naming_a_missing_entry_falls_back_to_the_marker(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    caption = "MetaRelay record | fiber-1 | preview E0 | checksum not-this-preview"
    fake.edit_entry(receipt.backend_ids["attachment_entry_id"], caption)
    stored = session.read_record(STUDY, "fiber-1")
    assert stored.receipt.backend_ids["preview_entry_id"] == receipt.backend_ids["preview_entry_id"]
    # The caption's checksum belongs to E0, so it isn't used for this preview.
    assert stored.receipt.preview_checksum == receipt.preview_checksum


def test_duplicate_record_entries_are_a_conflict(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    data = make_record().model_dump_json().encode()
    fake.add_attachment(
        receipt.backend_ids["page_id"], "fiber-1.json", data, "MetaRelay record | fiber-1"
    )
    with pytest.raises(ConflictError, match="more than one"):
        session.read_record(STUDY, "fiber-1")


# Files


def another_writer_makes_a_records_page(
    monkeypatch, fake: FakeLabArchives, *, before_ours: bool, with_entry: bool
) -> list[str]:
    """When MetaRelay makes a records page, another writer makes one too.

    Returns the other writer's page ID once it exists.
    """
    theirs: list[str] = []
    insert = fake._insert_node

    def racing_insert(user, query):
        def make_theirs() -> None:
            page = fake.add_node(query["nbid"], query["parent_tree_id"], RECORDS_PAGE, is_page=True)
            if with_entry:
                fake.add_text_entry(page, "<p>the other writer's preview</p>")
            theirs.append(page)

        if query.get("display_text") != RECORDS_PAGE:
            return insert(user, query)
        if before_ours:
            make_theirs()
        reply = insert(user, query)
        if not before_ours:
            make_theirs()
        return reply

    monkeypatch.setattr(fake, "_insert_node", racing_insert)
    return theirs


@pytest.mark.parametrize("before_ours", [True, False])
def test_two_writers_making_the_records_page_settle_on_one(
    session: LabArchivesSession,
    fake: FakeLabArchives,
    base_url: str,
    monkeypatch,
    make_record,
    before_ours: bool,
) -> None:
    theirs = another_writer_makes_a_records_page(
        monkeypatch, fake, before_ours=before_ours, with_entry=False
    )
    receipt = session.write_record(STUDY, make_record("a"))
    # Both pages were empty when this writer chose, so it took the lowest ID,
    # which is the one the other writer will choose too.
    [ours] = [
        n.tree_id for n in fake._nodes.values() if n.name == RECORDS_PAGE and n.tree_id != theirs[0]
    ]
    assert receipt.backend_ids["page_id"] == (theirs[0] if before_ours else ours)
    other = login(base_url)
    other.write_record(STUDY, make_record("b"))
    assert len(records_page(fake, receipt)) == 4
    assert {r.record.record_id for r in session.list_records(STUDY)} == {"a", "b"}


def test_a_records_page_made_at_the_same_time_with_entries_is_used(
    session: LabArchivesSession, fake: FakeLabArchives, monkeypatch, make_record
) -> None:
    # The other writer's page came second but already has its record on it.
    theirs = another_writer_makes_a_records_page(
        monkeypatch, fake, before_ours=False, with_entry=True
    )
    receipt = session.write_record(STUDY, make_record("a"))
    assert receipt.backend_ids["page_id"] == theirs[0]


def test_two_records_pages_with_entries_are_a_conflict(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record("a"))
    study = fake._nodes[receipt.backend_ids["page_id"]].parent_id
    extra = fake.add_node(receipt.backend_ids["notebook_id"], study, RECORDS_PAGE, is_page=True)
    fake.add_text_entry(extra, "<p>someone's notes</p>")
    with pytest.raises(ConflictError, match="has entries"):
        session.read_record(STUDY, "a")


def test_files_go_on_their_own_page(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_file(STUDY, "trace.csv", b"t,s\n", media_type="text/csv")
    assert receipt.native_id
    record_receipt = session.write_record(STUDY, make_record())
    assert len(records_page(fake, record_receipt)) == 2  # the file is not on this page

    files_page = next(
        node for node in fake._nodes.values() if node.is_page and node.name == FILES_PAGE
    )
    [entry] = fake.entries_on(files_page.tree_id)
    assert entry["data"] == "MetaRelay file | trace.csv"
    assert entry["filename"] == "trace.csv"
    assert entry["content"] == b"t,s\n"


@pytest.mark.parametrize("name", ["", "a/b", "line\nbreak"])
def test_bad_file_names_are_refused(session: LabArchivesSession, name: str) -> None:
    with pytest.raises(ValidationError):
        session.write_file(STUDY, name, b"data")


def test_preview_edit_that_keeps_the_marker_conflicts(
    session: LabArchivesSession, fake: FakeLabArchives, make_record
) -> None:
    receipt = session.write_record(STUDY, make_record())
    eid = receipt.backend_ids["preview_entry_id"]
    edited = next(e["data"] for e in records_page(fake, receipt) if e["eid"] == eid) + "<p>!</p>"
    fake.edit_entry(eid, edited)
    with pytest.raises(ConflictError, match="edited directly"):
        session.write_record(STUDY, make_record(diameter_um=200.0), prior_receipt=receipt)
