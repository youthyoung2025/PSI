// Streaming worksheet XML for fast_sheet.py. No database or document state.
package main

/*
#include <stdint.h>
#include <stdlib.h>
*/
import "C"

import (
	"bytes"
	"strconv"
	"unicode/utf8"
	"unsafe"
)

const (
	sheetMaxBytes = 4 << 20
	sheetMaxCells = 16384
	sheetMaxRows  = 1048576
)

// Excel column identifiers are bijective base 26, from A through XFD.
func sheetColumn(out []byte, column int) []byte {
	var name [3]byte
	start := len(name)
	for column > 0 {
		column--
		start--
		name[start] = 'A' + byte(column%26)
		column /= 26
	}
	return append(out, name[start:]...)
}

// Only decimal literals can be emitted as unescaped XML numbers.
func sheetNumeric(v []byte) bool {
	i := 0
	if len(v) > 0 && v[0] == '-' {
		i++
	}
	digits := func() bool {
		start := i
		for i < len(v) && v[i] >= '0' && v[i] <= '9' {
			i++
		}
		return i != start
	}
	if !digits() {
		return false
	}
	if i < len(v) && v[i] == '.' {
		i++
		if !digits() {
			return false
		}
	}
	if i < len(v) && (v[i] == 'e' || v[i] == 'E') {
		i++
		if i < len(v) && (v[i] == '+' || v[i] == '-') {
			i++
		}
		if !digits() {
			return false
		}
	}
	return i == len(v)
}

// Split a literal _xHHHH_ across runs so it is not interpreted as an Excel escape.
func sheetEscape(v []byte) bool {
	if len(v) < 7 || v[1] != 'x' || v[6] != '_' {
		return false
	}
	for _, c := range v[2:6] {
		if !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F') {
			return false
		}
	}
	return true
}

func sheetText(out, v []byte) []byte {
	if !utf8.Valid(v) {
		return nil
	}
	rich := bytes.Contains(v, []byte("_x"))
	out = append(out, `" t="inlineStr"><is>`...)
	if rich {
		out = append(out, "<r>"...)
	}
	if rich || len(v) != 0 && (v[0] <= ' ' || v[len(v)-1] <= ' ') {
		out = append(out, `<t xml:space="preserve">`...)
	} else {
		out = append(out, "<t>"...)
	}
	start := 0
	for i, c := range v {
		var replacement string
		switch c {
		case '&':
			replacement = "&amp;"
		case '<':
			replacement = "&lt;"
		case '>':
			replacement = "&gt;"
		case '\r':
			replacement = "&#13;"
		case '_':
			if !rich || !sheetEscape(v[i:]) {
				continue
			}
			replacement = `_</t></r><r><t xml:space="preserve">`
		default:
			if c < 32 && c != '\t' && c != '\n' {
				return nil
			}
			if c == 0xef && i+2 < len(v) && v[i+1] == 0xbf && (v[i+2] == 0xbe || v[i+2] == 0xbf) {
				return nil
			}
			continue
		}
		out = append(out, v[start:i]...)
		out = append(out, replacement...)
		start = i + 1
	}
	out = append(out, v[start:]...)
	if rich {
		return append(out, "</t></r></is></c>"...)
	}
	return append(out, "</t></is></c>"...)
}

// NUL terminates a field. No tag means a blank cell; otherwise the first
// byte identifies text, a numeric literal, or a Boolean. Python checks the
// UTF-16 cell size before packing the rows.
func sheetEncode(fields []byte, first, count, width int) []byte {
	out := make([]byte, 0, len(fields)+count*width*52)
	var digits [10]byte
	for row := first; row < first+count; row++ {
		number := strconv.AppendInt(digits[:0], int64(row), 10)
		out = append(out, `<row r="`...)
		out = append(out, number...)
		out = append(out, `">`...)
		for col := 1; col <= width; col++ {
			end := bytes.IndexByte(fields, 0)
			if end < 0 {
				return nil
			}
			field := fields[:end]
			fields = fields[end+1:]
			out = append(out, `<c r="`...)
			out = sheetColumn(out, col)
			out = append(out, number...)
			if len(field) == 0 {
				out = append(out, `"/>`...)
				continue
			}
			switch field[0] {
			case 's':
				out = sheetText(out, field[1:])
				if out == nil {
					return nil
				}
			case 'n':
				if !sheetNumeric(field[1:]) {
					return nil
				}
				out = append(out, `"><v>`...)
				out = append(out, field[1:]...)
				out = append(out, "</v></c>"...)
			case 'b':
				if len(field) != 2 || field[1] != '0' && field[1] != '1' {
					return nil
				}
				out = append(out, `" t="b"><v>`...)
				out = append(out, field[1])
				out = append(out, "</v></c>"...)
			default:
				return nil
			}
		}
		out = append(out, "</row>"...)
	}
	if len(fields) != 0 {
		return nil
	}
	return out
}

// Borrow the Python packet for this call only. The returned handle and XML
// pointer refer to the same C allocation, never to a Go buffer.
//
//export psi_sheet_rows
func psi_sheet_rows(data *C.char, size C.size_t, first, count, width C.uint32_t, xml **C.char, length *C.size_t) unsafe.Pointer {
	if xml == nil || length == nil {
		return nil
	}
	*xml = nil
	*length = 0
	if data == nil || size == 0 || size > sheetMaxBytes || first == 0 || first > sheetMaxRows ||
		count == 0 || count > sheetMaxRows+1-first || width == 0 || width > sheetMaxCells ||
		count > sheetMaxCells/width {
		return nil
	}
	packet := unsafe.Slice((*byte)(unsafe.Pointer(data)), int(size))
	result := sheetEncode(packet, int(first), int(count), int(width))
	if len(result) == 0 {
		return nil
	}
	handle := C.CBytes(result)
	*xml = (*C.char)(handle)
	*length = C.size_t(len(result))
	return handle
}

//export psi_sheet_free
func psi_sheet_free(handle unsafe.Pointer) {
	C.free(handle)
}
