from collections import defaultdict


def pair(expected, found):
    """Pareia assinaturas e devolve (mensagens faltantes, extras/duplicadas).

    expected/found: listas de (assinatura, id). Assinaturas iguais são
    consumidas em pares; o que sobra de um lado é faltante ou extra.
    """
    exp = defaultdict(list)
    for sig, mid in expected:
        exp[sig].append(mid)

    fou = defaultdict(list)
    for sig, did in found:
        fou[sig].append(did)

    missing = []
    for sig, ids in exp.items():
        used = min(len(ids), len(fou.get(sig, [])))
        missing.extend(ids[used:])

    extra = []
    for sig, ids in fou.items():
        used = min(len(ids), len(exp.get(sig, [])))
        extra.extend(ids[used:])

    return sorted(missing), sorted(extra)
