"""Lookup and posting share inclusive thresholds and the oldest tie-breaker for old imports."""
from contextlib import closing
from datetime import date


def test_tier_lookup_is_same_as_posting(app):
    client, server = app
    with closing(server.db()) as conn:
        conn.executemany('INSERT INTO price_tiers(pid,min_qty,price) VALUES(?,?,?)',
                         [(1, 1, 8.3), (1, 3, 7.0000000001), (1, 3, 6), (1, 5, 4)])
        conn.commit()
    for qty, expected in [('2.9999999999', 8.3), ('3', 7.0000000001), ('5', 4)]:
        assert client.get('/api/price_lookup', params=dict(pid=1, qty=qty)).json()['price'] == expected
    result = client.post('/api/sale', json=dict(customer='X', mdate=date.today().isoformat(), wid=1,
                                                items=[dict(pid=1, qty=3, price=0)]))
    assert result.status_code == 200 and result.json()['total'] == 21.0000000003
