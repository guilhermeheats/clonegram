from clonegram.repair import forward_payload, peer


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
