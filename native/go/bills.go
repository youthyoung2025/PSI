// Package main implements the native part of PSI. No database handles or
// references to Python memory survive a call.
package main

/*
#include <stdint.h>
*/
import "C"

import (
	"math/big"
	"runtime"
	"sync"
	"unsafe"
)

// 10^10 units for each of three operands, divided back to one scale and
// divided by 100 for a discount expressed as a percentage.
var discountDenom = new(big.Int).Exp(big.NewInt(10), big.NewInt(22), nil)

func bigFixed(value fixed) *big.Int {
	n := new(big.Int).Lsh(big.NewInt(value.hi), 64)
	return n.Add(n, new(big.Int).SetUint64(value.lo))
}

func lineAmount(qty, price, discount float64) (fixed, bool) {
	q, ok := parseFixed(qty)
	if !ok {
		return fixed{}, false
	}
	p, ok := parseFixed(price)
	if !ok {
		return fixed{}, false
	}
	if discount == 100 {
		return mulFixed(q, p)
	}
	d, ok := parseFixed(discount)
	if !ok {
		return fixed{}, false
	}
	// One truncation after applying the discount. Never round a partial product.
	n := bigFixed(q)
	n.Mul(n, bigFixed(p))
	n.Mul(n, bigFixed(d))
	n.Quo(n, discountDenom)
	if n.BitLen() > 128 {
		return fixed{}, false
	}
	negative := n.Sign() < 0
	n.Abs(n)
	low := n.Uint64()
	return fixedSigned(n.Rsh(n, 64).Uint64(), low, negative)
}

func billPart(in, out []float64) (fixed, bool) {
	var total fixed
	for i := range out {
		off := 3 * i
		line, ok := lineAmount(in[off], in[off+1], in[off+2])
		if !ok {
			return fixed{}, false
		}
		out[i], ok = toDouble(line)
		if !ok {
			return fixed{}, false
		}
		total, ok = addFixed(total, line)
		if !ok {
			return fixed{}, false
		}
	}
	return total, true
}

func billLines(in, out []float64) bool {
	n := len(out) - 1
	if n < 1 || len(in) != 3*n {
		return false
	}
	// Small invoices stay in the caller. Large invoices are split into disjoint
	// ranges, joined in row order, and returned before any write is attempted.
	jobs := min(8, runtime.GOMAXPROCS(0), max(1, n/512))
	var pieces [8]fixed
	var valid [8]bool
	var wg sync.WaitGroup
	process := func(j int) {
		a, b := n*j/jobs, n*(j+1)/jobs
		pieces[j], valid[j] = billPart(in[3*a:3*b], out[a:b])
	}
	for j := 1; j < jobs; j++ {
		wg.Add(1)
		go func(j int) { defer wg.Done(); process(j) }(j)
	}
	process(0)
	wg.Wait()
	var total fixed
	for j := 0; j < jobs; j++ {
		if !valid[j] {
			return false
		}
		var ok bool
		total, ok = addFixed(total, pieces[j])
		if !ok {
			return false
		}
	}
	var ok bool
	out[n], ok = toDouble(total)
	return ok
}

//export psi_bill_totals
func psi_bill_totals(input *C.double, output *C.double, count C.uint32_t) C.int {
	n := int(count)
	if input == nil || output == nil || n < 1 || n > 100000 {
		return 0
	}
	if billLines(unsafe.Slice((*float64)(unsafe.Pointer(input)), 3*n),
		unsafe.Slice((*float64)(unsafe.Pointer(output)), n+1)) {
		return 1
	}
	return 0
}

//export psi_go_parallelism
func psi_go_parallelism() C.int { return C.int(runtime.GOMAXPROCS(0)) }
