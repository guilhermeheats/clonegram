from repair_payload import forward_payload as legacy_forward_payload
from repair_payload import peer as legacy_peer

from tgclone.repair import forward_payload, peer


def test_payload_uses_source():
    assert forward_payload("123", [5, 6]) == {
        "id": 123,
        "messages": [
            {"id": 5, "type": "message"},
            {"id": 6, "type": "message"},
        ],
    }


def test_peer_uses_destination():
    assert peer("999", 7) == '{Peer:"999",Thread:7}'


def test_legacy_payload_matches_package():
    assert legacy_forward_payload("123", [5, 6]) == forward_payload("123", [5, 6])


def test_legacy_peer_matches_package():
    assert legacy_peer("999", 7) == peer("999", 7)
