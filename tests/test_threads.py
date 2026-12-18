"""Tests for subject threads.

Covers :mod:`mailing_list_ai_check.subjects` (subject normalization), the stored
``messages.thread_key`` and its upkeep (:meth:`Store.sync_thread_keys`), the
``thread`` message filter, :meth:`Store.thread_rows`,
:meth:`Store.thread_timelines`, the ``thread`` scope of
:meth:`Store.sender_rows`, and the ``GET /api/threads`` endpoints.
"""

from __future__ import annotations

import pytest

from mailing_list_ai_check import subjects
from mailing_list_ai_check.config import Config
from mailing_list_ai_check.store import (
    SETTING_THREAD_KEY_VERSION,
    MessageFilters,
    Store,
    sha256_text,
)
from mailing_list_ai_check.subjects import normalize_subject, thread_key
from mailing_list_ai_check.webapp import create_app

_DAY = "2026-04-{:02d}T10:00:00+00:00"


# --- normalization ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("Topic", "Topic"),
        ("Re: Topic", "Topic"),
        ("RE: Re: re: Topic", "Topic"),
        ("Fwd: Topic", "Topic"),
        ("FW: Topic", "Topic"),
        ("Fwd: Re: Topic", "Topic"),
        ("AW: WG: Topic", "Topic"),
        ("SV: VS: Antw: TR: RIF: Réf: Enc: Odp: Topic", "Topic"),
        ("Re[2]: Topic", "Topic"),
        ("Re(3): Topic", "Topic"),
        ("Re^2: Topic", "Topic"),
        ("Re : Topic", "Topic"),
        ("Re：Topic", "Topic"),
        ("[Web-bot-auth] Re: Topic", "Topic"),
        ("[Web-bot-auth] Re: [web-bot-auth] Topic", "Topic"),
        ("[list] [other] Fwd: Topic (fwd)", "Topic"),
        ("  Re:   Topic   with   spaces ", "Topic with spaces"),
        # Words that merely begin with a prefix are kept.
        ("Research: Topic", "Research: Topic"),
        ("Revisiting Topic", "Revisiting Topic"),
        ("Topic: Re: inner", "Topic: Re: inner"),
        # A tag after the subject text is not a leading decoration.
        ("Topic [draft-00]", "Topic [draft-00]"),
        ("", ""),
        (None, ""),
        ("[list] Re:", ""),
    ],
)
def test_normalize_subject(subject, expected):
    assert normalize_subject(subject) == expected


def test_thread_key_casefolds():
    assert thread_key("[L] RE: Some TOPIC") == thread_key("some topic") == "some topic"


# --- store fixture ------------------------------------------------------------------


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "threads.db"


@pytest.fixture()
def store(db_path):
    with Store(db_path) as s:
        yield s


def _message(
    store: Store,
    list_id: int,
    key: str,
    subject: str | None,
    date: str | None,
    *,
    address_id: int | None = None,
    label: str | None = None,
    status: str | None = None,
    auto_generated: str | None = None,
) -> int:
    message = store.upsert_message(
        message_id=f"<{key}@test>",
        list_id=list_id,
        address_id=address_id,
        subject=subject,
        date=date,
        in_reply_to=None,
        raw_body="body",
        uid=None,
        auto_generated=auto_generated,
    ).message
    if status is not None or label is not None:
        extraction = store.insert_extraction(
            message_id=message.id,
            extracted_text=f"text {key}",
            method="test",
            status=status or "ok",
        )
        if label is not None:
            store.insert_score(
                extraction_id=extraction.id,
                text_sha256=sha256_text(f"text {key}"),
                fraction_ai=0.9 if label == "AI" else 0.1,
                label=label,
                detector_version="v3",
            )
    return message.id


@pytest.fixture()
def fixture(store):
    """Two threads on two lists, plus a notification thread and a subjectless post.

    ``Charter review`` runs across ``alpha`` and ``beta``: Alice (a person with
    two addresses, both posting) opens it, Bob replies with two prefixes, a
    cross-list reply carries another tag. ``Interim`` is Bob's alone on
    ``alpha``. ``Ballot`` is auto-generated only.
    """
    alpha = store.upsert_list("alpha", "Shared Folders/alpha").id
    beta = store.upsert_list("beta", "Shared Folders/beta").id
    a1 = store.upsert_address("alice@example.org", "Alice").id
    a2 = store.upsert_address("alice@work.example", "Alice").id
    bob = store.upsert_address("bob@example.org", "Bob").id
    bot = store.upsert_address("noreply@example.org", "Bot").id
    person = store.create_person("Alice").id
    store.assign_address_to_person(a1, person)
    store.assign_address_to_person(a2, person)

    ids = {
        "c1": _message(
            store,
            alpha,
            "c1",
            "[alpha] Charter Review",
            _DAY.format(1),
            address_id=a1,
            label="Human",
        ),
        "c2": _message(
            store,
            alpha,
            "c2",
            "[alpha] Re: Re: Charter review",
            _DAY.format(2),
            address_id=bob,
            label="AI",
        ),
        "c3": _message(
            store,
            beta,
            "c3",
            "[beta] RE: [alpha] Charter review",
            _DAY.format(4),
            address_id=a2,
            label="Mixed",
        ),
        "c4": _message(
            store,
            alpha,
            "c4",
            "Fwd: Charter review",
            _DAY.format(5),
            address_id=bob,
            status="too_short",
        ),
        "i1": _message(store, alpha, "i1", "Interim", _DAY.format(3), address_id=bob, label="AI"),
        "b1": _message(
            store,
            alpha,
            "b1",
            "Ballot",
            _DAY.format(6),
            address_id=bot,
            auto_generated="ietf-notification",
        ),
        "none": _message(store, alpha, "none", None, _DAY.format(7), address_id=bob),
    }
    return {"store": store, "ids": ids, "person": person}


# --- stored key -----------------------------------------------------------------------


def _key_of(store: Store, message_pk: int) -> str | None:
    return store.conn.execute(
        "SELECT thread_key FROM messages WHERE id = ?", (message_pk,)
    ).fetchone()["thread_key"]


def test_insert_stores_the_thread_key(fixture):
    store, ids = fixture["store"], fixture["ids"]
    assert _key_of(store, ids["c2"]) == "charter review"
    assert _key_of(store, ids["none"]) == ""


def test_sync_fills_missing_keys(fixture):
    store, ids = fixture["store"], fixture["ids"]
    store.conn.execute("UPDATE messages SET thread_key = NULL WHERE id = ?", (ids["c3"],))
    store.conn.commit()
    assert store.sync_thread_keys() == 1
    assert _key_of(store, ids["c3"]) == "charter review"
    assert store.sync_thread_keys() == 0


def test_sync_recomputes_every_key_when_the_rule_version_changes(fixture, monkeypatch):
    store, ids = fixture["store"], fixture["ids"]
    store.conn.execute("UPDATE messages SET thread_key = 'stale'")
    store.conn.commit()
    assert store.sync_thread_keys() == 0  # same version: nothing NULL, nothing to do
    monkeypatch.setattr("mailing_list_ai_check.store.THREAD_KEY_VERSION", 999)
    assert store.sync_thread_keys() == len(ids)
    assert _key_of(store, ids["c1"]) == "charter review"
    assert store.get_setting(SETTING_THREAD_KEY_VERSION) == "999"


def test_reopen_backfills_a_database_without_keys(db_path, fixture):
    store, ids = fixture["store"], fixture["ids"]
    store.conn.execute("UPDATE messages SET thread_key = NULL")
    store.conn.execute("DELETE FROM app_settings WHERE key = ?", (SETTING_THREAD_KEY_VERSION,))
    store.conn.commit()
    with Store(db_path) as reopened:
        assert _key_of(reopened, ids["i1"]) == "interim"
        assert reopened.get_setting(SETTING_THREAD_KEY_VERSION) == str(subjects.THREAD_KEY_VERSION)


# --- thread filter ----------------------------------------------------------------------


def test_thread_filter_selects_the_thread_by_key_or_subject(fixture):
    store, ids = fixture["store"], fixture["ids"]
    expected = {ids[k] for k in ("c1", "c2", "c3", "c4")}
    for value in ("charter review", "Re: [x] CHARTER REVIEW"):
        rows, total = store.query_messages(MessageFilters(thread=value))
        assert total == 4
        assert {r["id"] for r in rows} == expected
    summary = store.summary(MessageFilters(thread="charter review", list_name="alpha"))
    assert summary["total"] == 3


# --- thread_rows ------------------------------------------------------------------------


def _by_key(rows):
    return {r["key"]: r for r in rows}


def test_thread_rows_groups_by_normalized_subject(fixture):
    rows, total = fixture["store"].thread_rows()
    assert total == 2  # the auto-generated ballot and the subjectless post are absent
    charter = _by_key(rows)["charter review"]
    assert charter["subject"] == "Charter Review"  # earliest message's casing
    assert charter["message_count"] == 4
    assert charter["label_counts"] == {"Human": 1, "AI": 1, "Mixed": 1}
    assert charter["too_short_count"] == 1
    assert charter["sender_count"] == 2  # Alice's two addresses count once
    assert charter["lists"] == ["alpha", "beta"]
    assert charter["first_date"] == _DAY.format(1)
    assert charter["last_date"] == _DAY.format(5)


def test_thread_rows_default_sort_is_most_recent_first(fixture):
    rows, _ = fixture["store"].thread_rows()
    assert [r["key"] for r in rows] == ["charter review", "interim"]
    rows, _ = fixture["store"].thread_rows(sort="count", order="asc")
    assert [r["key"] for r in rows] == ["interim", "charter review"]
    rows, _ = fixture["store"].thread_rows(sort="name", order="desc")
    assert [r["key"] for r in rows] == ["interim", "charter review"]


def test_thread_rows_include_excluded_shows_auto_generated_threads(fixture):
    rows, total = fixture["store"].thread_rows(include_excluded=True)
    assert total == 3
    assert _by_key(rows)["ballot"]["excluded_from_scoring"] is True


def test_thread_rows_list_scope_and_search(fixture):
    store = fixture["store"]
    rows, _ = store.thread_rows(list_name="beta")
    assert [(r["key"], r["message_count"], r["lists"]) for r in rows] == [
        ("charter review", 1, ["beta"])
    ]
    assert store.thread_rows(list_name="nope") == ([], 0)
    rows, total = store.thread_rows(q="INTER")
    assert total == 1 and rows[0]["key"] == "interim"
    rows, total = store.thread_rows(key="Re: Interim")
    assert total == 1 and rows[0]["key"] == "interim"


# --- timelines and participants -------------------------------------------------------------


def test_thread_timelines(fixture):
    store, ids = fixture["store"], fixture["ids"]
    result = store.thread_timelines(keys=["Re: Charter review"])
    entry = result["threads"]["charter review"]
    assert [p[0] for p in entry["points"]] == [ids[k] for k in ("c1", "c2", "c3", "c4")]
    scoped = store.thread_timelines(keys=["charter review"], list_name="alpha")
    assert [p[0] for p in scoped["threads"]["charter review"]["points"]] == [
        ids[k] for k in ("c1", "c2", "c4")
    ]
    assert store.thread_timelines(keys=["x"], list_name="nope") == {
        "start": None,
        "end": None,
        "threads": {},
    }


def test_sender_rows_thread_scope_lists_participants(fixture):
    rows, total = fixture["store"].sender_rows(thread="charter review")
    assert total == 2
    counts = {r["name"]: r["message_count"] for r in rows}
    assert counts == {"Alice": 2, "Bob": 2}


# --- API ------------------------------------------------------------------------------------------


@pytest.fixture()
def client(db_path, fixture):
    config = Config(
        imap_host="imap.example.org",
        imap_port=993,
        imap_username="anonymous",
        imap_password="anonymous@example.com",
        pangram_api_key="test-key",
        database_path=str(db_path),
        log_level="INFO",
        flask_host="127.0.0.1",
        flask_port=8050,
    )
    app = create_app(config, frontend_dist=None)
    app.testing = True
    return app.test_client()


def test_api_threads(client):
    body = client.get("/api/threads").get_json()
    assert body["total"] == 2
    assert body["sort"] == "recent" and body["order"] == "desc"
    assert body["threads"][0]["key"] == "charter review"
    body = client.get("/api/threads?sort=name").get_json()
    assert body["order"] == "asc"
    assert client.get("/api/threads?include_excluded=true").get_json()["total"] == 3
    assert client.get("/api/threads?key=interim").get_json()["total"] == 1
    assert client.get("/api/threads?sort=bogus").status_code == 400
    assert client.get("/api/threads?order=up").status_code == 400


def test_api_thread_timelines(client):
    resp = client.get("/api/threads/timelines?key=Charter%20review&key=interim")
    assert resp.status_code == 200
    body = resp.get_json()
    assert set(body["threads"]) == {"charter review", "interim"}
    assert client.get("/api/threads/timelines").status_code == 400


def test_api_thread_filter_on_messages_summary_and_senders(client):
    assert client.get("/api/messages?thread=charter%20review").get_json()["total"] == 4
    assert client.get("/api/summary?thread=charter%20review").get_json()["total"] == 4
    body = client.get("/api/senders?thread=interim").get_json()
    assert body["thread"] == "interim"
    assert [s["name"] for s in body["senders"]] == ["Bob"]
    assert client.get("/api/messages?thread=" + "x" * 3000).status_code == 400
