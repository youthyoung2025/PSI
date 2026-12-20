package main

import (
	"math"
	"math/big"
	"math/rand"
	"strconv"
	"strings"
	"testing"
)

// The reference uses arbitrary precision only in tests.
var referenceScale = big.NewInt(10_000_000_000)
var referenceMin = new(big.Int).Neg(new(big.Int).Lsh(big.NewInt(1), 127))
var referenceMax = new(big.Int).Not(referenceMin)

func referenceRaw(f fixed) *big.Int {
	n := new(big.Int).Lsh(big.NewInt(f.hi), 64)
	return n.Add(n, new(big.Int).SetUint64(f.lo))
}

func referenceFits(n *big.Int) bool {
	return n != nil && n.Cmp(referenceMin) >= 0 && n.Cmp(referenceMax) <= 0
}

func referenceFloat(x float64) *big.Int {
	shortest := strconv.FormatFloat(x, 'e', -1, 64)
	r, ok := new(big.Rat).SetString(shortest)
	if !ok {
		return nil
	}
	r.Mul(r, new(big.Rat).SetInt(referenceScale))
	if !r.IsInt() {
		return nil
	}
	return r.Num()
}

func referenceString(n *big.Int, places int) (string, int) {
	raw := new(big.Int).Abs(n).String()
	if len(raw) < 11 {
		raw = strings.Repeat("0", 11-len(raw)) + raw
	}
	k := len(raw) - 10
	left, right := raw[:k], strings.TrimRight(raw[k:], "0")
	used := len(right)
	if n.Sign() < 0 {
		left = "-" + left
	}
	if places > used {
		right += strings.Repeat("0", places-used)
	}
	if len(right) == 0 {
		return left, used
	}
	return left + "." + right, used
}

func TestFixedInputs(t *testing.T) {
	for _, v := range []int64{0, 1, -1, math.MaxInt64, math.MinInt64, 1 << 53, 1<<53 + 1} {
		want := new(big.Int).Mul(big.NewInt(v), referenceScale)
		if referenceRaw(fromInt(v)).Cmp(want) != 0 {
			t.Fatal(v)
		}
	}
	for _, x := range []float64{math.NaN(), math.Inf(1), math.Inf(-1), math.SmallestNonzeroFloat64,
		math.MaxFloat64, 1e-11, 1.00000000001, 2e28, 1.7014118346046924e28, math.Nextafter(0.3, 1)} {
		if _, ok := parseFixed(x); ok {
			t.Fatalf("accepted %g", x)
		}
	}
	for _, x := range []float64{0, math.Copysign(0, -1), 1e-10, -1e-10, 1.005, -2.675, 123456.1234567891, 1e23,
		-1e28, math.Nextafter(1.7014118346046924e28, 0)} {
		f, ok := parseFixed(x)
		if !ok || referenceRaw(f).Cmp(referenceFloat(x)) != 0 {
			t.Fatalf("parse %g", x)
		}
		if d, ok := toDouble(f); !ok || d != x || (x == 0 && math.Signbit(d)) {
			t.Fatalf("round trip %g", x)
		}
	}
	for _, example := range []struct {
		v      fixed
		places int
		want   string
	}{
		{fixed{}, 10, "0.0000000000"},
		{fixed{lo: 1}, 0, "0.0000000001"},
		{fixed{hi: math.MinInt64}, 0, "-17014118346046923173168730371.5884105728"},
		{fixed{hi: math.MaxInt64, lo: math.MaxUint64}, 0, "17014118346046923173168730371.5884105727"},
		{negFixed(fixed{lo: 1_230_000_000}), 5, "-0.12300"},
		{fromInt(math.MinInt64), 2, "-9223372036854775808.00"},
		{fromInt(7), 25, "7.0000000000"},
		{fromInt(7), -1, "7"},
	} {
		if got := formatFixed(example.v, example.places); got != example.want {
			t.Fatalf("got %s want %s", got, example.want)
		}
	}
	if _, ok := toDouble(fromInt(1<<53 + 1)); ok {
		t.Fatal("lossy conversion")
	}
}

func TestFixedArithmetic(t *testing.T) {
	count := 0
	check := func(a, b fixed) {
		x, y := referenceRaw(a), referenceRaw(b)
		verify := func(op string, want *big.Int, fn func(fixed, fixed) (fixed, bool)) {
			count++
			got, ok := fn(a, b)
			if ok != referenceFits(want) || ok && referenceRaw(got).Cmp(want) != 0 {
				t.Fatalf("%s %s %s -> %s ok=%v want %v", x, op, y, referenceRaw(got), ok, want)
			}
		}
		verify("+", new(big.Int).Add(x, y), addFixed)
		verify("-", new(big.Int).Sub(x, y), subFixed)
		product := new(big.Int).Mul(x, y)
		verify("*", product.Quo(product, referenceScale), mulFixed)
		var ratio *big.Int
		if y.Sign() != 0 {
			ratio = new(big.Int).Mul(x, referenceScale)
			ratio.Quo(ratio, y)
		}
		verify("/", ratio, divFixed)
	}
	edges := []fixed{{}, {lo: 1}, {lo: fixedScale - 1}, fromInt(1), {lo: fixedScale + 1}, {lo: math.MaxUint64},
		{hi: 1}, {hi: math.MaxInt64, lo: math.MaxUint64}, {hi: math.MinInt64}, fromInt(math.MinInt64), fromInt(math.MaxInt64)}
	for _, v := range edges {
		edges = append(edges, negFixed(v))
	}
	for _, a := range edges {
		for _, b := range edges {
			check(a, b)
		}
	}
	rng := rand.New(rand.NewSource(280))
	for i := 0; i < 10000; i++ {
		a, b := fixed{int64(rng.Uint64()), rng.Uint64()}, fixed{int64(rng.Uint64()), rng.Uint64()}
		check(a, b)
		check(a, fixed{lo: rng.Uint64() % (2 * fixedScale)})
		check(fixed{lo: a.lo}, fixed{lo: b.lo})
		check(fixed{int64(i%2000) - 1000, a.lo}, fixed{int64(i%2001) - 1000, b.lo})
	}
	t.Logf("%d exact arithmetic comparisons", count)
}

func TestFixedConversions(t *testing.T) {
	rng := rand.New(rand.NewSource(281))
	for i := 0; i < 10000; i++ {
		for _, x := range []float64{math.Float64frombits(rng.Uint64()), float64(int64(rng.Uint64())) * math.Pow10(i%29-19)} {
			want := referenceFloat(x)
			got, ok := parseFixed(x)
			if ok != referenceFits(want) || ok && referenceRaw(got).Cmp(want) != 0 {
				t.Fatalf("parse %g -> %v ok=%v want %v", x, got, ok, want)
			}
		}
		for _, v := range []fixed{{int64(rng.Uint64()), rng.Uint64()}, {lo: rng.Uint64() % 1_000_000_000_000_000}, fromInt(int64(rng.Uint64()))} {
			n := referenceRaw(v)
			wanted, _ := new(big.Rat).SetFrac(n, referenceScale).Float64()
			roundTrip := referenceFloat(wanted)
			got, ok := toDouble(v)
			if ok != (roundTrip != nil && roundTrip.Cmp(n) == 0) || (ok && got != wanted) {
				t.Fatalf("convert %s -> %g ok=%v want %g", n, got, ok, wanted)
			}
			expected, used := referenceString(n, i%11)
			if s := formatFixed(v, i%11); s != expected || fixedPlaces(v) != used {
				t.Fatalf("format %s -> %s (%d) want %s (%d)", n, s, fixedPlaces(v), expected, used)
			}
		}
	}
	t.Log("20000 parse, 30000 double, 30000 format and 30000 scale comparisons")
}
