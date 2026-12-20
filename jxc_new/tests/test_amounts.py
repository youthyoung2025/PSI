# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""金额精度回归。存在 Node.js 时一并执行浏览器脚本与 Python 的交叉测试。"""
import json
import random
import shutil
import subprocess
import sys
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import amounts


@pytest.mark.parametrize("args,expected", [
    ((1, 1.005), 1.005), ((1, 2.675), 2.675), ((-1, 1.005), -1.005),
    ((-1, 2.675), -2.675), (("1.015", 1), 1.015), (("1.025", 1), 1.025),
    (("0.123456789", "1000000", "87.654321"), 108215.2101263526),
    (("2.675e-8", "1e8", 100), 2.675), (("-.125", "10.", 50), -0.625),
    (("1.23456789019", 1000), 1234.56789019), (("1.23456789019", -1), -1.2345678901),
    ((1e-10, 1), 1e-10), ((1e-10, "0.9999999999"), 0),
    (("1e+324", "1e-324"), 1.00), ((None, 2), 0), ((1, "  "), 0), ((1, 9, 0), 0),
])
def test_line(args, expected):
    assert amounts.line(*args) == expected


def test_sum_and_net():
    assert amounts.money_sum() == 0.0
    assert amounts.money_sum(0.1, 0.2, None, " ") == 0.3
    assert amounts.money_sum(*(["0.000001"] * 10000)) == 0.01
    assert amounts.money_sum("1e300", "0.015", "-1e300") == 0.015
    assert amounts.net("1.015", ".005", "0.2", "0.205") == 1.015
    assert amounts.net(0, 0, 0, "2.675") == -2.675
    assert amounts.net(1) == 1
    with localcontext() as ctx:
        ctx.prec = 3
        assert amounts.line(100, Decimal("2.675")) == 267.50


def test_input_and_result_are_distinct():
    assert amounts.check("123456.123456789100") == 123456.1234567891
    assert amounts.check(Decimal("1E-10")) == 1e-10
    assert amounts.check("-0.0000000000") == 0.0
    assert amounts.cut("0.00000000019") == 1e-10
    assert amounts.cut("-0.00000000019") == -1e-10
    assert amounts.cut("1.99999999999") == 1.9999999999
    assert amounts.cut(0.1 + 0.2) == 0.3
    assert amounts.ratio(-2, 3) == amounts.ratio(2, -3) == -0.6666666666
    assert amounts.ratio(1, 10**10) == 1e-10
    assert amounts.money_sum("0.00000000009", "0.00000000009") == 1e-10
    for value in ("1e-11", "1.12345678901", "9007199254740993", "1e309"):
        with pytest.raises(amounts.AmountError):
            amounts.check(value)
    with pytest.raises(amounts.AmountError):
        amounts.ratio(1, 0)
    with pytest.raises(amounts.AmountError):
        amounts.cut("1234567890.1234567891")
    with pytest.raises(amounts.AmountError):
        amounts.line("1e324", "1e324", "1e324")


INVALID = ["NaN", "Infinity", "-Infinity", "1e325", "1e-325", "1e999999999", "2"*129,
           "9_999", ".", "-", "1e", "1 2", "0x10", True, [], {}, "9007199254740993", "80000000000000.01"]


@pytest.mark.parametrize("value", INVALID + [float("nan"), float("inf"), Decimal("-Infinity")])
def test_fail_closed(value):
    with pytest.raises(amounts.AmountError):
        amounts.money_sum(value)


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js 交叉验证浏览器算法")
def test_browser_matches_backend():
    rng = random.Random(2712)
    samples = [[op, [v]] for v in INVALID for op in ("moneySum", "check", "cut")]
    samples.extend([["check", ["123456.1234567891"]], ["check", ["1e-11"]], ["ratio", [-2, 3]],
                    ["ratio", [1, 0]], ["ratio", ["1e-324", "1e+324"]], ["ratio", ["1e+324", "1e-324"]]])
    samples.extend([
        ["line",[1,1.005]], ["line",[-1,2.675]], ["line",["1e+324","1e-324"]],
        ["line",["1e324","1e324","1e324"]], ["line",["5e-324","1e-324"]],
        ["moneySum",["1e300","0.015","-1e300"]], ["moneySum", [0.1,0.2]],
        ["net",[None,"", "  ", ".005"]], ["moneySum",[]],
    ])
    def sample():
        return str(rng.randint(-10**10,10**10)) + "e" + str(rng.randint(-16,2))

    for _ in range(2000):
        samples.append(["check", [sample()]])
        samples.append(["cut", [sample()]])
        samples.append(["ratio", [sample(), sample()]])
        samples.append(["line",[sample(),sample(),str(rng.randint(-120000,120000))+"e-3"]])
        samples.append(["moneySum",[sample() for _ in range(rng.randint(1,8))]])
        samples.append(["net",[sample() for _ in range(4)]])
        samples.append(["line",[rng.randint(-50000,50000),rng.randint(-30000,30000)/1000]])
        samples.append(["moneySum",[str(rng.randint(7000000000000000,9010000000000000))+"e-2"]])
    program = """
        const fs = require('fs');
        global.window = {};
        require(process.argv[1]);
        const api = window.jxcAmount;
        const assert = require('assert');
        assert.strictEqual(api.fmt(1e-10), '0.0000000001');
        assert.strictEqual(api.fmt('-1.234567890199'), '-1.2345678901');
        assert.strictEqual(api.fmt('-1e-11'), '0');
        assert.strictEqual(api.fmt('12.34000'), '12.34');
        assert.strictEqual(api.fmt('1e21'), '1000000000000000000000');
        assert.strictEqual(api.moneySumArray(new Array(150000).fill('1e-10')), 0.000015);
        const large = [9007199254740991, 2, '1e-10'];
        assert.strictEqual(api.sumText(large), '9007199254740993.0000000001');
        assert.throws(() => api.moneySumArray(large), api.AmountError);
        assert.strictEqual(api.sumText(['-1.00000000009', '-.00000000009']), '-1.0000000001');
        assert.strictEqual(api.sumText([]), '0');
        assert.throws(() => api.sumText([NaN]), api.AmountError);
        assert.throws(() => api.sumText('1'), api.AmountError);
        assert.throws(() => api.check('1.00000000001'), api.AmountError);
        for (const value of [Infinity, -Infinity, NaN]) {
          require('assert').throws(() => api.moneySum(value), RangeError);
        }
        const cases = JSON.parse(fs.readFileSync(0,'utf8'));
        console.log(JSON.stringify(cases.map(([op, args]) => {
          try {
            const result = api[op](...args);
            if (!Number.isFinite(result)) throw new Error('non-finite result');
            return result;
          } catch(error) {
            if (error instanceof RangeError) return 'invalid';
            throw error;
          }
        })));
    """
    got = json.loads(subprocess.check_output(
        ["node", "-e", program, str(ROOT / "static" / "amounts.js")],
        input=json.dumps(samples), text=True, timeout=30,
    ))
    functions = {"line": amounts.line, "moneySum": amounts.money_sum, "net": amounts.net,
                 "cut": amounts.cut, "check": amounts.check, "ratio": amounts.ratio}
    for (name, args), result in zip(samples, got, strict=True):
        try:
            expected = functions[name](*args)
        except amounts.AmountError:
            expected = "invalid"
        assert result == expected, (name, args, result, expected)
