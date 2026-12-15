import pytest

from common.access_guard import AccessGuard, Forbidden, Unauthenticated, parse_groups
from tests.unit.fakes import api_event

G = AccessGuard()


@pytest.mark.parametrize("raw,expected", [
    ("responders", {"responders"}), ("[responders viewers]", {"responders", "viewers"}),
    ("responders,viewers", {"responders", "viewers"}), ('["responders", "viewers"]', {"responders", "viewers"}),
    (["viewers"], {"viewers"}), ("[viewers]", {"viewers"}), ("", set()), (None, set()), ("  ", set()),
    ("viewers responders", {"viewers", "responders"}),
])
def test_every_claim_shape_is_understood(raw, expected):
    assert parse_groups(raw) == frozenset(expected)


def test_groups_are_matched_as_exact_names_never_substrings():
    for raw in ("superresponders", "responders-old", "not_viewers", "viewersX"):
        with pytest.raises(Forbidden):
            G.require(api_event("GET", "/threshold", groups=raw), "read")


def test_responders_can_read_and_write():
    assert G.require(api_event("PUT", "/threshold", groups="responders"), "write").sub == "sub-123"
    assert G.require(api_event("GET", "/threshold", groups="responders"), "read")


def test_viewers_can_read_but_not_write():
    assert G.require(api_event("GET", "/threshold", groups="viewers"), "read")
    with pytest.raises(Forbidden):
        G.require(api_event("PUT", "/threshold", groups="viewers"), "write")


def test_user_in_both_groups_gets_the_write_right():
    assert G.require(api_event("PUT", "/threshold", groups="[viewers responders]"), "write")


@pytest.mark.parametrize("groups", [None, "", "admins", "[]"])
def test_no_group_or_unknown_group_gets_nothing(groups):
    for action in ("read", "write"):
        with pytest.raises(Forbidden):
            G.require(api_event("GET", "/threshold", groups=groups), action)


def test_missing_identity_is_unauthenticated():
    with pytest.raises(Unauthenticated):
        G.require(api_event("GET", "/threshold", claims=False), "read")
    for event in ({}, {"requestContext": {"authorizer": {"claims": {}}}}, {"requestContext": {"authorizer": {"claims": {"sub": ""}}}}):
        with pytest.raises(Unauthenticated):
            G.require(event, "read")
