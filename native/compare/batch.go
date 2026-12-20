// Fixed-point sales batch. Input and verify streams are little-endian.
package main

import (
	"bufio"
	"encoding/binary"
	"fmt"
	"math/bits"
	"os"
	"runtime"
	"strconv"
	"sync"
	"time"
)

const scale uint64 = 10_000_000_000

type item struct{ qty, price int64 }
type int128 struct{ hi, lo uint64 }
type total struct{ qty, amount int128 }

func magnitude(n int64) uint64 {
	mask := uint64(n >> 63)
	return (uint64(n) ^ mask) - mask
}

func line(row item) int128 {
	hi, lo := bits.Mul64(magnitude(row.qty), magnitude(row.price))
	// Divide the unsigned 128-bit product by scale. The second division
	// always has a high word < scale, even at the signed 64-bit limits.
	upper := hi / scale
	lower, _ := bits.Div64(hi%scale, lo, scale)
	mask := uint64((row.qty ^ row.price) >> 63)
	lower, carry := bits.Add64(lower^mask, mask&1, 0)
	upper, _ = bits.Add64(upper^mask, 0, carry)
	return int128{upper, lower}
}

func add(a, b int128) int128 {
	lo, carry := bits.Add64(a.lo, b.lo, 0)
	hi, _ := bits.Add64(a.hi, b.hi, carry)
	if int64((a.hi^hi)&(b.hi^hi)) < 0 {
		panic("fixed-point overflow")
	}
	return int128{hi, lo}
}

func part(rows []item) total {
	var local total
	for _, row := range rows {
		local.qty = add(local.qty, int128{uint64(row.qty >> 63), uint64(row.qty)})
		local.amount = add(local.amount, line(row))
	}
	return local
}

func batch(rows []item, workers int) total {
	if workers == 1 {
		return part(rows)
	}
	var totals [4]total
	var wg sync.WaitGroup
	wg.Add(workers - 1)
	for i := 1; i < workers; i++ {
		go func(k int) {
			defer wg.Done()
			totals[k] = part(rows[len(rows)*k/workers : len(rows)*(k+1)/workers])
		}(i)
	}
	totals[0] = part(rows[:len(rows)/workers])
	wg.Wait()
	for i := 1; i < workers; i++ {
		totals[0].qty = add(totals[0].qty, totals[i].qty)
		totals[0].amount = add(totals[0].amount, totals[i].amount)
	}
	return totals[0]
}

func main() {
	if len(os.Args) != 4 {
		os.Exit(2)
	}
	workers, e1 := strconv.Atoi(os.Args[2])
	rounds, e2 := strconv.Atoi(os.Args[3])
	if e1 != nil || e2 != nil || (workers != 1 && workers != 4) || rounds < 0 || rounds > 1000 {
		os.Exit(2)
	}
	runtime.GOMAXPROCS(workers)
	info, err := os.Stat(os.Args[1])
	if err != nil || info.Size() <= 0 || info.Size()%16 != 0 || info.Size() > 16*10_000_000 {
		os.Exit(2)
	}
	raw, err := os.ReadFile(os.Args[1])
	if err != nil || int64(len(raw)) != info.Size() {
		os.Exit(2)
	}
	rows := make([]item, len(raw)/16)
	for i := range rows {
		rows[i] = item{int64(binary.LittleEndian.Uint64(raw[16*i:])), int64(binary.LittleEndian.Uint64(raw[16*i+8:]))}
	}
	if rounds == 0 {
		out := bufio.NewWriter(os.Stdout)
		var b [16]byte
		for _, row := range rows {
			x := line(row)
			binary.LittleEndian.PutUint64(b[:], x.lo)
			binary.LittleEndian.PutUint64(b[8:], x.hi)
			if _, err := out.Write(b[:]); err != nil {
				os.Exit(2)
			}
		}
		if out.Flush() != nil {
			os.Exit(2)
		}
		return
	}
	for i := -2; i < rounds; i++ {
		start := time.Now()
		answer := batch(rows, workers)
		elapsed := time.Since(start).Nanoseconds()
		fmt.Printf("%d %016x%016x %016x%016x\n", elapsed, answer.qty.hi, answer.qty.lo, answer.amount.hi, answer.amount.lo)
	}
}
