package main

import (
	"math"
	"math/bits"
	"strconv"
)

// fixed is a pointer-free, two's-complement integer in units of 10^-10.
// Failed conversions and arithmetic return false for the Decimal fallback.
type fixed struct {
	hi int64
	lo uint64
}

const fixedScale uint64 = 10_000_000_000
const fixedExact = 1 << 53

var fixedPowers = func() [20]uint64 {
	p := [20]uint64{1}
	for i := 1; i < len(p); i++ {
		p[i] = p[i-1] * 10
	}
	return p
}()

func negFixed(v fixed) fixed {
	lo, borrow := bits.Sub64(0, v.lo, 0)
	hi, _ := bits.Sub64(0, uint64(v.hi), borrow)
	return fixed{int64(hi), lo}
}

func fixedMagnitude(v fixed) (uint64, uint64) {
	if v.hi < 0 {
		v = negFixed(v)
	}
	return uint64(v.hi), v.lo
}

func fixedSigned(hi, lo uint64, negative bool) (fixed, bool) {
	// The largest allowed magnitude is 2^127 only for a negative result.
	if hi >= 1<<63 && !(negative && hi == 1<<63 && lo == 0) {
		return fixed{}, false
	}
	v := fixed{int64(hi), lo}
	if negative {
		v = negFixed(v)
	}
	return v, true
}

func fromInt(v int64) fixed {
	mask := uint64(v >> 63)
	hi, lo := bits.Mul64((uint64(v)^mask)-mask, fixedScale)
	n := fixed{int64(hi), lo}
	if v < 0 {
		n = negFixed(n)
	}
	return n
}

// parseFixed uses the shortest decimal, just as Decimal(str(x)) does.
// Above 2^53 a binary integer's shortest decimal can differ from its exact value.
func parseFixed(v float64) (fixed, bool) {
	if v >= -fixedExact && v <= fixedExact && v == float64(int64(v)) {
		return fromInt(int64(v)), true
	}
	if math.IsNaN(v) || math.IsInf(v, 0) {
		return fixed{}, false
	}
	var buf [32]byte
	s := strconv.AppendFloat(buf[:0], math.Abs(v), 'g', -1, 64)
	var digits uint64 // binary64 needs at most 17 significant decimal digits.
	shift, dot := 10, false
	for i, c := range s {
		if c == 'e' {
			// AppendFloat always emits the sign of an exponent.
			e := 0
			for _, d := range s[i+2:] {
				e = 10*e + int(d-'0')
			}
			if s[i+1] == '-' {
				e = -e
			}
			shift += e
			break
		}
		if c == '.' {
			dot = true
			continue
		}
		digits = 10*digits + uint64(c-'0')
		if dot {
			shift--
		}
	}
	if shift < 0 || shift > 38 {
		return fixed{}, false
	}
	if shift > 19 {
		// A non-zero upper limb here would overflow after multiplying by 10^19
		// for every representable input (the sign bit is reserved).
		upper, lower := bits.Mul64(digits, fixedPowers[shift-19])
		if upper != 0 {
			return fixed{}, false
		}
		digits, shift = lower, 19
	}
	hi, lo := bits.Mul64(digits, fixedPowers[shift])
	return fixedSigned(hi, lo, v < 0)
}

func addFixed(a, b fixed) (fixed, bool) {
	lo, carry := bits.Add64(a.lo, b.lo, 0)
	hi, _ := bits.Add64(uint64(a.hi), uint64(b.hi), carry)
	if (a.hi^int64(hi))&(b.hi^int64(hi)) < 0 {
		return fixed{}, false
	}
	return fixed{int64(hi), lo}, true
}

func subFixed(a, b fixed) (fixed, bool) {
	lo, borrow := bits.Sub64(a.lo, b.lo, 0)
	hi, _ := bits.Sub64(uint64(a.hi), uint64(b.hi), borrow)
	if (a.hi^b.hi)&(a.hi^int64(hi)) < 0 {
		return fixed{}, false
	}
	return fixed{int64(hi), lo}, true
}

// Divide a 192-bit unsigned magnitude by a word. Truncating before applying
// the sign is equivalent to ROUND_DOWN for both positive and negative values.
func fixedQuotient(top, mid, low, denominator uint64, negative bool) (fixed, bool) {
	if denominator <= top {
		return fixed{}, false
	} // zero or >128 output bits
	hi, rem := bits.Div64(top, mid, denominator)
	lo, _ := bits.Div64(rem, low, denominator)
	return fixedSigned(hi, lo, negative)
}

func mulFixed(a, b fixed) (fixed, bool) {
	ah, al := fixedMagnitude(a)
	bh, bl := fixedMagnitude(b)
	negative := (a.hi ^ b.hi) < 0
	mid, low := bits.Mul64(al, bl)
	if ah|bh == 0 {
		hi := mid / fixedScale
		lo, _ := bits.Div64(mid%fixedScale, low, fixedScale)
		return fixedSigned(hi, lo, negative)
	}
	// Retain all three limbs until the final division. A fourth nonzero
	// limb cannot possibly fit the signed result even after rescaling.
	excess, top := bits.Mul64(ah, bh)
	if excess != 0 || top >= fixedScale {
		return fixed{}, false
	}
	xh, xl := bits.Mul64(ah, bl)
	yh, yl := bits.Mul64(bh, al)
	mid, carry := bits.Add64(mid, xl, 0)
	top, overflow := bits.Add64(top, xh, carry)
	if overflow != 0 {
		return fixed{}, false
	}
	mid, carry = bits.Add64(mid, yl, 0)
	top, overflow = bits.Add64(top, yh, carry)
	if overflow != 0 {
		return fixed{}, false
	}
	return fixedQuotient(top, mid, low, fixedScale, negative)
}

func divFixed(a, b fixed) (fixed, bool) {
	ah, al := fixedMagnitude(a)
	bh, bl := fixedMagnitude(b)
	negative := (a.hi ^ b.hi) < 0
	carry, low := bits.Mul64(al, fixedScale)
	top, mid := bits.Mul64(ah, fixedScale)
	mid, c := bits.Add64(mid, carry, 0)
	top += c // top <= 5e9
	if bh == 0 {
		return fixedQuotient(top, mid, low, bl, negative)
	}

	// Rare wide divisor. Each partial remainder < |b| <= 2^127, so the
	// left shift and incoming bit fit in two unsigned limbs without loss.
	var rh, qh, ql uint64
	rl := top
	for _, word := range [2]uint64{mid, low} {
		qh, ql = ql, 0
		for i := 63; i >= 0; i-- {
			rh, rl = rh<<1|rl>>63, rl<<1|((word>>i)&1)
			if rh > bh || (rh == bh && rl >= bl) {
				var borrow uint64
				rl, borrow = bits.Sub64(rl, bl, 0)
				rh, _ = bits.Sub64(rh, bh, borrow)
				ql |= 1 << i
			}
		}
	}
	return fixedSigned(qh, ql, negative)
}

func toDouble(v fixed) (float64, bool) {
	hi, lo := fixedMagnitude(v)
	if hi < fixedScale {
		whole, frac := bits.Div64(hi, lo, fixedScale)
		if frac == 0 && whole <= fixedExact {
			if v.hi < 0 {
				return -float64(whole), true
			}
			return float64(whole), true
		}
	}
	var candidate float64
	if hi == 0 && lo <= fixedExact {
		candidate = float64(int64(v.lo)) / float64(fixedScale)
	} else {
		var err error
		candidate, err = strconv.ParseFloat(formatFixed(v, 0), 64)
		if err != nil {
			return 0, false
		}
	}
	if check, ok := parseFixed(candidate); !ok || check != v {
		return 0, false
	}
	return candidate, true
}

func fixedPlaces(v fixed) int {
	hi, lo := fixedMagnitude(v)
	rem := bits.Rem64(hi, lo, fixedScale)
	if rem == 0 {
		return 0
	}
	places := 10
	for rem%10 == 0 {
		rem /= 10
		places--
	}
	return places
}

// Preserve all nonzero digits and pad to the requested minimum scale so a
// Python fallback receives the complete subtotal even beyond double precision.
func formatFixed(v fixed, places int) string {
	if places < 0 {
		places = 0
	} else if places > 10 {
		places = 10
	}
	var buf [48]byte
	s := buf[:0]
	if v.hi < 0 {
		s = append(s, '-')
	}
	hi, lo := fixedMagnitude(v)
	upper := hi / fixedScale
	whole, frac := bits.Div64(hi%fixedScale, lo, fixedScale)
	if upper == 0 {
		s = strconv.AppendUint(s, whole, 10)
	} else {
		prefix, suffix := bits.Div64(upper, whole, fixedPowers[19])
		s = strconv.AppendUint(s, prefix, 10)
		var tail [19]byte
		for i := 18; i >= 0; i-- {
			tail[i] = '0' + byte(suffix%10)
			suffix /= 10
		}
		s = append(s, tail[:]...)
	}
	if frac != 0 || places != 0 {
		start := len(s)
		s = strconv.AppendUint(s, fixedScale+frac, 10)
		s[start] = '.'
		for len(s) > start+1+places && s[len(s)-1] == '0' {
			s = s[:len(s)-1]
		}
	}
	return string(s)
}
