def build_units(items):
    """Agrupa mensagens consecutivas do mesmo álbum em unidades indivisíveis.

    items: iterable de (message_id, size, grouped_id|None).
    """
    units = []
    for mid, size, grouped in items:
        if grouped and units and units[-1][0] == grouped:
            units[-1][1].append((mid, size))
        else:
            units.append((grouped, [(mid, size)]))
    return units


def pack_units(units, max_msgs=100, max_bytes=1 << 30):
    """Empacota unidades em blocos respeitando limites de mensagens e bytes.

    Retorna lista de (chunk, bytes), com chunk = [(message_id, size), ...].
    Um álbum maior que max_bytes fica sozinho no bloco.
    """
    parts = []
    chunk = []
    nbytes = 0
    for _, unit in units:
        ubytes = sum(size for _, size in unit)
        if chunk and (len(chunk) + len(unit) > max_msgs or nbytes + ubytes > max_bytes):
            parts.append((chunk, nbytes))
            chunk = []
            nbytes = 0
        chunk.extend(unit)
        nbytes += ubytes
    if chunk:
        parts.append((chunk, nbytes))
    return parts
