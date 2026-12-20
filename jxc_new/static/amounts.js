/* Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md. */
/* Fixed-point decimal operations paired with amounts.py. Only the final result is truncated. */
(function () {
  'use strict';
  const literal = /^([+-]?)(?:([0-9]+)(?:\.([0-9]*))?|\.([0-9]+))(?:[eE]([+-]?[0-9]+))?$/;
  const digits = 10;
  class AmountError extends RangeError {
    constructor(message) { super(message); this.name = 'AmountError'; }
  }

  // Coefficient and base-10 exponent. Bound untrusted exponents before constructing powers.
  function decimal(value) {
    if (value == null) return [0n, 0];
    if (typeof value !== 'number' && typeof value !== 'string' && typeof value !== 'bigint') {
      throw new AmountError('金额参数必须是有限十进制数');
    }
    const text = String(value).trim();
    if (!text) return [0n, 0];
    const m = text.length <= 128 && literal.exec(text);
    if (!m || Math.abs(Number(m[5] || 0)) > 324) throw new AmountError('金额参数格式或指数超出范围');
    const fraction = m[3] || m[4] || '';
    const n = BigInt((m[2] || '') + fraction);
    return [m[1] === '-' ? -n : n, Number(m[5] || 0) - fraction.length];
  }

  function units(n, exponent, strict = false) {
    if (!n) return 0n;
    const shift = exponent + digits;
    if (shift >= 0) return n * 10n ** BigInt(shift);
    const divisor = 10n ** BigInt(-shift);
    if (strict && n % divisor !== 0n) throw new AmountError('小数最多支持 10 位');
    return n / divisor;  // BigInt division truncates towards zero, including negative values.
  }

  function plain(value) {
    if (!value) return '0';
    const text = String(value < 0n ? -value : value).padStart(digits + 1, '0');
    const fraction = text.slice(-digits).replace(/0+$/, '');
    return (value < 0n ? '-' : '') + text.slice(0, -digits) + (fraction ? '.' + fraction : '');
  }

  function asNumber(value) {
    const result = Number(plain(value));
    if (!Number.isFinite(result) || units(...decimal(result), true) !== value) {
      throw new AmountError('数值无法无损保存，请减少整数位或小数位');
    }
    return result;
  }

  function check(value) { return asNumber(units(...decimal(value), true)); }
  function cut(value) { return asNumber(units(...decimal(value))); }
  function fmt(value) { return plain(units(...decimal(value))); }

  function ratio(a, b) {
    const [n, ne] = decimal(a), [d, de] = decimal(b);
    if (!d) throw new AmountError('除数不能为零');
    const shift = ne - de + digits;
    return asNumber(shift >= 0 ? n * 10n ** BigInt(shift) / d : n / (d * 10n ** BigInt(-shift)));
  }

  function line(qty, price, discount = 100) {
    const [q, qe] = decimal(qty), [p, pe] = decimal(price), [d, de] = decimal(discount);
    return asNumber(units(q * p * d, qe + pe + de - 2));
  }

  function sumUnits(values, subtractAt = -1) {
    if (!Array.isArray(values)) throw new AmountError('合计需要数值数组');
    let n = 0n, exponent = 0;
    for (let i = 0; i < values.length; i++) {
      const [part, e] = decimal(values[i]);
      if (!part) continue;
      if (e < exponent) {
        n *= 10n ** BigInt(exponent - e);
        exponent = e;
      }
      n += (i === subtractAt ? -part : part) * 10n ** BigInt(e - exponent);
    }
    return units(n, exponent);
  }

  // Display-only totals can exceed the precision of a JavaScript Number.
  function sumText(values) { return plain(sumUnits(values)); }
  function moneySumArray(values) { return asNumber(sumUnits(values)); }
  function moneySum(...values) { return moneySumArray(values); }
  function net(total, freight = 0, miscFee = 0, discount = 0) {
    return asNumber(sumUnits([total, freight, miscFee, discount], 3));
  }

  window.jxcAmount = Object.freeze({AmountError, check, cut, fmt, ratio, line, moneySum, moneySumArray, sumText, net});
})();
