# SPDX-License-Identifier: MIT
# Copyright (C) 2026 Aaron Fincher. See LICENSE.
"""A book already in the library isn't added twice; another copy is counted instead."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from conftest import log_in_as_owner

HB, HB_10 = "9780618260300", "0618260307"  # one book, both forms of its ISBN
PB = "9780547928227"                       # another edition


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(str(tmp_path / "library.db"))) as client:
        yield log_in_as_owner(client)


def add(c, **book):
    shelf = c.get("/api/shelves").json()[0]["id"]
    return c.post("/api/books", json={"title": "The Hobbit", "shelf_id": shelf, **book})


def test_same_isbn_is_refused(c):
    bid = add(c, isbn="978-0-618-26030-0").json()["id"]
    for isbn in (HB, HB_10):
        assert c.get(f"/api/books/duplicate?isbn={isbn}").json()["duplicate"]["id"] == bid
        r = add(c, title="Another title", isbn=isbn)
        assert r.status_code == 409 and r.json()["duplicate"]["id"] == bid
        assert "already in this library" in r.json()["detail"]
    assert len(c.get("/api/books").json()) == 1
    # Another edition is a different book.
    assert c.get(f"/api/books/duplicate?isbn={PB}").json()["duplicate"] is None
    assert add(c, isbn=PB).status_code == 200


def test_without_an_isbn_title_and_author_are_compared(c):
    add(c, authors="J.R.R. Tolkien")
    assert add(c, title="the hobbit ", authors="j.r.r. tolkien").status_code == 409
    assert add(c, authors="Someone Else").status_code == 200
    assert add(c, title="Untitled").status_code == add(c, title="Untitled").status_code == 200  # too little to go on


def test_counting_copies(c):
    bid = add(c, isbn=HB).json()["id"]
    assert c.get(f"/api/books/{bid}").json()["copies"] == 1
    assert c.patch(f"/api/books/{bid}", json={"copies": 2}).status_code == 200
    assert c.patch(f"/api/books/{bid}", json={"copies": 0}).status_code == 422
    assert c.patch(f"/api/books/{bid}", json={"copies": None}).status_code == 200  # left blank: unchanged
    assert c.get(f"/api/books/{bid}").json()["copies"] == 2
    assert "number of copies from 1 to 2" in str(c.get("/api/changes").json())
    # Copies survive a backup and restore.
    backup = c.get("/api/export.json").json()
    assert c.post("/api/import", json=backup).status_code == 200
    assert c.get("/api/books").json()[0]["copies"] == 2


def test_an_isbn_cannot_be_changed_into_a_repeat(c):
    add(c, isbn=HB)
    other = add(c, isbn=PB).json()["id"]
    assert c.patch(f"/api/books/{other}", json={"isbn": HB_10}).status_code == 409
    assert c.patch(f"/api/books/{other}", json={"isbn": PB, "rating": 4}).status_code == 200


def test_a_shelved_copy_is_reported_before_a_wished_for_one(c):
    c.post("/api/books", json={"title": "The Hobbit", "isbn": HB, "wishlist": True})
    assert c.get(f"/api/books/duplicate?isbn={HB}").json()["duplicate"]["wishlist"] == 1


def test_restricted_books_are_not_given_away(c):
    bid = add(c, isbn=HB).json()["id"]
    h = {"X-Unlock": c.post("/api/pin", json={"pin": "2468"}).json()["token"]}
    c.patch(f"/api/books/{bid}", json={"restricted": True}, headers=h)
    assert c.get(f"/api/books/duplicate?isbn={HB}").json()["duplicate"] is None
    assert c.get(f"/api/books/duplicate?isbn={HB}", headers=h).json()["duplicate"]["id"] == bid


def test_other_libraries_do_not_count(c):
    add(c, isbn=HB)
    lib = c.post("/api/libraries", json={"name": "Classroom"}).json()
    c.post(f"/api/libraries/{lib['id']}/switch")
    c.post("/api/shelves", json={"name": "Extra"})
    if c.get("/api/auth/status").json()["user"]["library"]["name"] == "Classroom":
        assert add(c, isbn=HB).status_code == 200
    else:
        pytest.fail("didn't switch library")


@pytest.mark.parametrize("sort", ["author", "genre", "rating", "spice"])
def test_shelves_remember_the_new_sorts(c, sort):
    sid = c.get("/api/shelves").json()[0]["id"]
    assert c.put(f"/api/shelves/{sid}/sort", json={"sort": sort}).status_code == 200
    assert c.get("/api/shelves").json()[0]["sort"] == sort
