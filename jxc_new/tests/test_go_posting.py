"""Compare actual Go invoice batches against the Decimal posting rule."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random
from types import SimpleNamespace

import pytest


def test_go_sale_discount_and_bulk(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import posting
    import amounts
    if not posting._calculator():
        pytest.skip('Go library unavailable')
    rng = random.Random(280)
    lines = [SimpleNamespace(qty=rng.randint(1, 100) / 100, price=rng.randint(1, 10000000000) / 1e10,
                             discont=rng.choice([100, 90, 80.1234567891, 0, 101.01])) for _ in range(4097)]
    results = {}
    for sale in (False, True):
        entries = [amounts.line(it.qty, it.price, it.discont if sale else 100) for it in lines]
        results[sale] = (entries, amounts.money_sum(*entries))
    def no_fallback(*_):
        raise AssertionError('Unexpected fallback')
    monkeypatch.setattr(amounts, 'line', no_fallback)
    def run(sale):
        assert posting.calculate(lines, sale) == results[sale]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run, [True, False] * 3))


def test_decimal_fallback_and_unrepresentable_total(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import posting
    import amounts
    old = SimpleNamespace(qty=1, price=1.00000000019, discont=100)
    assert posting.calculate([old], True) == ([1.0000000001], 1.0000000001)
    too_large = [SimpleNamespace(qty=1, price=v) for v in (1e9, 1e-10)]
    with pytest.raises(amounts.AmountError):
        posting.calculate(too_large, False)
