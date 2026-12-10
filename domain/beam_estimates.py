"""同轴织单整克分摊：穿经整轴只摊一次，核定后重试不重复摊纱。"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from runtime.errors import BusinessError
from runtime.records import expect, pick, read, require, rows

TABLE = 'beam_estimates'
LINES = 'beam_estimate_lines'
MAX_ORDERS = 500


def order_codes(body):
    if 'orders' not in body:
        raise BusinessError('orders is required', 400, code='missing_field')
    raw = body['orders']
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ORDERS:
        raise BusinessError('orders does not match list:1:500', 400, code='invalid_field')
    codes = [read({'code': item}, 'code', 'code') for item in raw]
    unique = sorted(set(codes))
    if len(unique) != len(codes):
        raise BusinessError('orders repeats an order code', 400, code='invalid_field')
    return unique


def designated(body, codes, prior):
    if 'threading_to' in body:
        chosen = read(body, 'threading_to', 'code')
        if chosen not in codes:
            raise BusinessError('threading_to must name one of the beam orders', 400, code='invalid_field')
        return chosen
    if prior is not None:
        return prior['threading_to']
    return codes[0]


def load_orders(conn, codes):
    marks = ','.join('?' for _ in codes)
    found = {row['code']: row for row in rows(conn, f'SELECT * FROM weave_orders WHERE code IN ({marks})', codes)}
    orders = []
    for code in codes:
        order = found.get(code)
        if order is None:
            raise BusinessError(f'Unknown weave_orders reference {code}', 404, code='unknown_reference')
        if order['withdrawn']:
            raise BusinessError(f'Withdrawn weave_orders reference {code}', code='withdrawn_reference')
        orders.append(order)
    return orders


def load_motifs(conn, orders):
    codes = sorted({order['motif'] for order in orders})
    marks = ','.join('?' for _ in codes)
    found = {row['code']: row for row in rows(conn, f'SELECT * FROM jacquard_motifs WHERE code IN ({marks})', codes)}
    motifs = {}
    for code in codes:
        motif = found.get(code)
        if motif is None:
            raise BusinessError(f'Unknown jacquard_motifs reference {code}', 404, code='unknown_reference')
        if motif['withdrawn']:
            raise BusinessError(f'Withdrawn jacquard_motifs reference {code}', code='withdrawn_reference')
        motifs[code] = motif
    return motifs


def allocate(orders, motifs):
    ends = {motifs[order['motif']]['ends'] for order in orders}
    if len(ends) != 1:
        raise BusinessError('One beam shares one warp: motif ends must match', code='warp_mismatch')
    threading = (ends.pop() + 11) // 12
    exact = {}
    for order in orders:
        motif = motifs[order['motif']]
        exact[order['code']] = Decimal(str(order['meters'])) * Decimal(str(motif['grams_per_m']))
    base = {code: int(value.to_integral_value(rounding=ROUND_FLOOR)) for code, value in exact.items()}
    grams = int((threading + sum(exact.values())).to_integral_value(rounding=ROUND_CEILING))
    extra = grams - threading - sum(base.values())
    ranked = sorted(exact, key=lambda code: (base[code] - exact[code], code))
    shared = set(ranked[:extra])
    fabric = {code: base[code] + (1 if code in shared else 0) for code in exact}
    return threading, grams, fabric


def report(conn, beam_row):
    lines = rows(conn, f'SELECT * FROM {LINES} WHERE beam=? ORDER BY order_code', (beam_row['code'],))
    return {
        'status': 'verified',
        'beam': beam_row['code'],
        'grams': beam_row['grams'],
        'threading_grams': beam_row['threading_grams'],
        'threading_to': beam_row['threading_to'],
        'lines': [
            {
                'order': line['order_code'],
                'class_group': line['class_group'],
                'meters': line['meters'],
                'motif': line['motif'],
                'motif_revision': line['motif_revision'],
                'grams_per_m': line['grams_per_m'],
                'grams': line['grams'],
                'threading_grams': line['threading_grams'],
            }
            for line in lines
        ],
    }


def evaluate(conn, body, role):
    expect(body, ('beam', 'orders', 'threading_to'))
    beam = read(body, 'beam', 'code')
    codes = order_codes(body)
    prior = pick(conn, TABLE, beam)
    chosen = designated(body, codes, prior)
    if prior is not None:
        stored = rows(conn, f'SELECT order_code FROM {LINES} WHERE beam=?', (beam,))
        if sorted(line['order_code'] for line in stored) != codes or chosen != prior['threading_to']:
            raise BusinessError('Beam number belongs to a different verified estimate', code='beam_conflict')
        return report(conn, prior)
    orders = load_orders(conn, codes)
    motifs = load_motifs(conn, orders)
    threading, grams, fabric = allocate(orders, motifs)
    conn.execute(
        f'INSERT INTO {TABLE}(code, grams, threading_grams, threading_to, actor_role) VALUES (?,?,?,?,?)',
        (beam, grams, threading, chosen, role),
    )
    conn.executemany(
        f'INSERT INTO {LINES}(beam, order_code, class_group, meters, motif, motif_revision, grams_per_m, grams, threading_grams) VALUES (?,?,?,?,?,?,?,?,?)',
        [
            (
                beam,
                order['code'],
                order['class_group'],
                order['meters'],
                order['motif'],
                motifs[order['motif']]['revision'],
                motifs[order['motif']]['grams_per_m'],
                fabric[order['code']] + (threading if order['code'] == chosen else 0),
                threading if order['code'] == chosen else 0,
            )
            for order in orders
        ],
    )
    return report(conn, pick(conn, TABLE, beam))


def current(conn, body, role):
    """Return the verified estimate, including the grams each order accepted."""
    return report(conn, require(conn, TABLE, read(body, 'beam', 'code')))
