package main

import "testing"

func TestDiscountAndParallel(t *testing.T) {
	for _, n := range []int{1, 15, 1024, 12001} {
		in, out := make([]float64, 3*n), make([]float64, n+1)
		for i := 0; i < n; i++ {
			in[3*i], in[3*i+1], in[3*i+2] = 0.5, 1.0000000009, 80
		}
		if !billLines(in, out) {
			t.Fatal("unrepresentable")
		}
		for _, v := range out[:n] {
			if v != 0.4000000003 {
				t.Fatal(v)
			}
		}
		if out[n] != float64(int64(n)*4000000003)/1e10 {
			t.Fatal(out[n])
		}
	}
	in := []float64{-0.5, 1.0000000009, 200, 2.0, 3.0, 100}
	out := make([]float64, 3)
	if !billLines(in, out) || out[0] != -1.0000000009 || out[2] != 4.9999999991 {
		t.Fatal(out)
	}
	if billLines([]float64{1e-11, 1, 100}, out[:2]) {
		t.Fatal("excess precision")
	}
}
