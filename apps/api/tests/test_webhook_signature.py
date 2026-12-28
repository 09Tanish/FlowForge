import pytest

from flowforge_api.webhooks import is_signed, signature

BODY = b'{"order": 1}'
NOW = 1_800_000_000


def signed(**changed: object) -> bool:
    parts: dict[str, object] = {"secret": "key", "timestamp": str(NOW), "delivery": "d-1"}
    parts |= {"body": BODY} | changed
    given = parts.pop("given", signature("key", str(NOW), "d-1", BODY))
    now = parts.pop("now", NOW)
    return is_signed(**parts, given=given, now=now)  # type: ignore[arg-type]


def test_a_correct_signature() -> None:
    assert signed()
    assert signed(now=NOW + 300)
    assert signed(now=NOW - 300)


@pytest.mark.parametrize(
    "changed",
    [
        {"secret": "other"},
        {"delivery": "d-2"},
        {"body": BODY + b" "},
        {"timestamp": str(NOW + 1)},
        {"given": ""},
        {"given": "v1=" + "0" * 64},
        {"given": "v1=ü"},
        {"now": NOW + 301},
        {"now": NOW - 301},
    ],
)
def test_what_is_refused(changed: dict[str, object]) -> None:
    assert not signed(**changed)


def test_a_time_that_is_no_number_is_refused() -> None:
    for timestamp in ("", "soon", "-1", "1e9", "9" * 5000):
        given = signature("key", timestamp, "d-1", BODY)
        assert not signed(timestamp=timestamp, given=given)
