def build_units(items):
    units = []
    for mid, size, grouped in items:
        if grouped and units and units[-1][0] == grouped:
            units[-1][1].append((mid, size))
        else:
            units.append((grouped, [(mid, size)]))
    return units


def pack_sizes(units, max_bytes=1 << 30):
    """Empacota unidades indivisíveis descritas por (bytes, count)."""
    parts = []
    nbytes = 0
    count = 0
    for ubytes, ucount in units:
        if (nbytes or count) and nbytes + ubytes > max_bytes:
            parts.append((nbytes, count))
            nbytes = 0
            count = 0
        nbytes += ubytes
        count += ucount
    if nbytes or count:
        parts.append((nbytes, count))
    return parts


def pack_units(units, max_msgs=100, max_bytes=1 << 30):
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
