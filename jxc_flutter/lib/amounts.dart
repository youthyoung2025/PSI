// Mirror amounts.py: 10 decimal places, truncate only after multiplying
// quantity, price and the percentage. Never round each line to cents.
final _scale = BigInt.from(10).pow(10);
final _lineDivisor = _scale * _scale * BigInt.from(100);
final _literal = RegExp(
  r'^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$',
);

BigInt _units(Object? value) {
  final text = value?.toString().trim() ?? '';
  if (text.isEmpty) return BigInt.zero;
  final m = text.length <= 128 ? _literal.firstMatch(text) : null;
  if (m == null) throw const FormatException();
  final exponent = int.tryParse(m[5] ?? '0');
  if (exponent == null || exponent.abs() > 324) throw const FormatException();
  final fraction = m[3] ?? m[4] ?? '';
  final digits = BigInt.parse('${m[2] ?? ''}$fraction', radix: 10);
  final n = m[1] == '-' ? -digits : digits;
  final shift = exponent + 10 - fraction.length;
  final power = BigInt.from(10).pow(shift.abs());
  if (shift >= 0) return n * power;
  if (n.remainder(power) != BigInt.zero) throw const FormatException();
  return n ~/ power;
}

double _number(BigInt units) {
  final n = double.parse('${units}e-10');
  if (!n.isFinite || _units(n) != units) throw const FormatException();
  return n;
}

bool exactInput(Object? raw, num parsed, {int decimals = 10}) {
  try {
    final units = _units(raw);
    return units == _units(parsed.toDouble()) &&
        (decimals == 10 ||
            units.remainder(BigInt.from(10).pow(10 - decimals)) == BigInt.zero);
  } on FormatException {
    return false;
  }
}

// A draft can contain a partially typed value. Only valid results may be saved.
double _preview(BigInt Function() calculate) {
  try {
    return _number(calculate());
  } on FormatException {
    return double.nan;
  }
}

double lineAmount(Object? qty, Object? price, [Object? percent = 100]) =>
    _preview(
      () => _units(qty) * _units(price) * _units(percent) ~/ _lineDivisor,
    );

double sumAmounts(Iterable<Object?> values, {Object? subtract}) =>
    _preview(() => _sum(values) - _units(subtract));

BigInt _sum(Iterable<Object?> values) =>
    values.fold<BigInt>(BigInt.zero, (n, v) => n + _units(v));

// Formatting a double with ten fraction digits can invent extra trailing digits.
final _groups = RegExp(r'\B(?=(\d{3})+(?!\d))');
final _zeros = RegExp(r'0+$');

String decimalText(Iterable<Object?> values, {bool currency = false}) {
  try {
    final units = _sum(values);
    final digits = units.abs().toString().padLeft(11, '0');
    final split = digits.length - 10;
    var whole = digits.substring(0, split);
    var fraction = digits.substring(split).replaceFirst(_zeros, '');
    if (currency) {
      whole = whole.replaceAll(_groups, ',');
      fraction = fraction.padRight(2, '0');
    }
    final sign = units.isNegative ? '-' : '';
    final tail = fraction.isEmpty ? '' : '.$fraction';
    return '${currency ? '¥' : ''}$sign$whole$tail';
  } on FormatException {
    return '请核对数值';
  }
}
