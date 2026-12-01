from repair_payload import forward_payload, peer


def test_forward_payload_uses_source_id():
    assert forward_payload("123", [5, 6]) == {
        "id": 123,
        "messages": [
            {"id": 5, "type": "message"},
            {"id": 6, "type": "message"},
        ],
    }


def test_peer_uses_destination_and_thread():
    assert peer("999", 7) == '{Peer:"999",Thread:7}'
