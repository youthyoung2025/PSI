// PSI 2.8.0. SQLite owns every buffer used across the cgo boundary.
package main

/*
#cgo CFLAGS: -I${SRCDIR}/../include
#include "bridge.h"
*/
import "C"

import (
	"math"
	"strconv"
	"unsafe"
)

func main() {}

func operand(bits C.uint64_t, integer bool) (fixed, bool) {
	if integer {
		return fromInt(int64(bits)), true
	}
	return parseFixed(math.Float64frombits(uint64(bits)))
}

//export psiDecimal
func psiDecimal(op C.int, integers C.uint, x, y C.uint64_t, out *C.double) (status C.int) {
	// A scalar failure is retried by SQLite with the original arguments in Python.
	defer func() {
		if recover() != nil {
			status = 0
		}
	}()
	a, ok := operand(x, integers&1 != 0)
	if !ok || out == nil {
		return 0
	}
	b, ok := operand(y, integers&2 != 0)
	if !ok {
		return 0
	}
	var result fixed
	switch op {
	case C.PSI_ADD:
		result, ok = addFixed(a, b)
	case C.PSI_SUB:
		result, ok = subFixed(a, b)
	case C.PSI_MUL:
		result, ok = mulFixed(a, b)
	case C.PSI_DIV:
		result, ok = divFixed(a, b)
	default:
		return 0
	}
	if !ok {
		return 0
	}
	value, ok := toDouble(result)
	if !ok {
		return 0
	}
	*out = C.double(value)
	return 1
}

func appendOriginal(dst []byte, bits C.uint64_t, integer bool) []byte {
	dst = append(dst, ',')
	if integer {
		return strconv.AppendInt(dst, int64(bits), 10)
	}
	x := math.Float64frombits(uint64(bits))
	// str(float) keeps this trailing zero in Python's Decimal mode.
	if math.Abs(x) < 1e16 && math.Trunc(x) == x {
		dst = strconv.AppendInt(dst, int64(x), 10)
		return append(dst, '.', '0')
	}
	return strconv.AppendFloat(dst, x, 'g', -1, 64)
}

// Return 0 for a fixed-point result, a positive CSV byte count for the
// legacy accumulator, or -1 on bridge failure. A partial subtotal may be
// exact in fixed point without being representable by a double.
//
//export psiConsume
func psiConsume(batch *C.psi_batch, mode C.int, out *C.double, csv *C.char) (status C.int) {
	defer func() {
		if recover() != nil {
			status = -1
		}
	}()
	if batch == nil || batch.count < 0 || batch.count > C.PSI_BATCH || out == nil || csv == nil {
		return -1
	}
	n := int(batch.count)
	sum := fixed{hi: int64(batch.hi), lo: uint64(batch.lo)}
	places := int(batch.places)
	i := 0
	if mode != C.PSI_CONTINUE_TEXT {
		for ; i < n; i++ {
			bits := batch.values[i]
			integer := batch.integers&(1<<i) != 0
			v, ok := operand(bits, integer)
			if !ok {
				break
			}
			next, ok := addFixed(sum, v)
			if !ok {
				break
			}
			sum = next
			// Match the finest input exponent retained by Decimal, even
			// when earlier terms cancel and a later term forces a retry.
			if !integer && places < 10 {
				p := fixedPlaces(v)
				if p == 0 && places == 0 {
					x := math.Abs(math.Float64frombits(uint64(bits)))
					if x >= 1<<53 && x < 1e16 {
						p = 1
					}
				}
				if p > places {
					places = p
				}
			}
		}
		if i == n {
			if mode == C.PSI_MORE {
				batch.hi, batch.lo, batch.places = C.int64_t(sum.hi), C.uint64_t(sum.lo), C.int(places)
				return 0
			}
			if mode == C.PSI_FINAL {
				if result, ok := toDouble(sum); ok {
					*out = C.double(result)
					return 0
				}
			}
		}
	}
	// Maximal fixed-point text fits 42 bytes; each following input fits
	// 25 bytes with delimiter. This buffer is borrowed only for this call.
	buf := unsafe.Slice((*byte)(unsafe.Pointer(csv)), int(C.PSI_CSV_BYTES))
	dst := buf[:0]
	if mode != C.PSI_CONTINUE_TEXT {
		dst = append(dst, formatFixed(sum, places)...)
	}
	for ; i < n; i++ {
		dst = appendOriginal(dst, batch.values[i], batch.integers&(1<<i) != 0)
	}
	if len(dst) > len(buf) {
		return -1
	}
	return C.int(len(dst))
}
