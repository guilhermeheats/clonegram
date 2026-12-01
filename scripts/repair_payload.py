def forward_payload(source_id, ids):
    """JSON que o tdl lê como origem (peer dos IDs a reenviar)."""
    return {
        "id": int(source_id),
        "messages": [{"id": mid, "type": "message"} for mid in ids],
    }


def peer(dest_id, thread):
    """Destino do forward: destino + tópico."""
    return f'{{Peer:"{dest_id}",Thread:{thread}}}'
