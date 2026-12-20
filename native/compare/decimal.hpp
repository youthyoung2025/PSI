#pragma once

// C++20, GCC/Clang. Signed 128-bit fixed point, one unit = 10^-10.
// Each operation is exact up to the final truncation toward zero. On failure
// the output is unchanged, so the caller can retry with Python Decimal.
#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <string_view>

namespace psi {
namespace decimal_detail {
using I = __int128;
using U = unsigned __int128;
inline constexpr U scale = 10'000'000'000ULL;
inline constexpr U sign_bit = U{1} << 127;
inline constexpr U max_exact = U{1} << 53;

inline constexpr auto powers = [] {
    std::array<U, 39> t{1};
    for (unsigned i = 1; i < t.size(); ++i) t[i] = t[i - 1] * 10;
    return t;
}();

constexpr U magnitude(I n) noexcept {
    return n < 0 ? U{0} - U(n) : U(n);  // Also defined for INT128_MIN.
}

constexpr bool store(U n, bool negative, I &out) noexcept {
    if (n > sign_bit - unsigned(!negative)) return false;
    out = static_cast<I>(negative ? U{0} - n : n);
    return true;
}

// floor(a*b/d) for magnitudes <= 2^127. Split each argument into
// quotient and remainder only when the ordinary product would overflow.
inline bool product_ratio(U a, U b, U d, bool negative, I &out) noexcept {
    U product;
    if (!__builtin_mul_overflow(a, b, &product))
        return store(product / d, negative, out);

    U whole, extra;
    if (__builtin_mul_overflow(a / d, b, &whole) ||
        __builtin_mul_overflow(a % d, b / d, &extra) ||
        __builtin_add_overflow(whole, extra, &whole)) return false;

    const U x = a % d, y = b % d;
    U fraction;
    if (!__builtin_mul_overflow(x, y, &product)) {
        fraction = product / d;
    } else {
        // A very large divisor can make the fractional product exceed 128
        // bits. Process the bits of y, keeping each remainder strictly < d.
        // Both 2*r and r+x then fit unsigned 128 bits (d <= 2^127).
        fraction = 0;
        U r = 0;
        for (U bit = sign_bit; bit; bit >>= 1) {
            fraction *= 2;
            r *= 2;
            if (r >= d) { r -= d; ++fraction; }
            if (y & bit) {
                r += x;
                if (r >= d) { r -= d; ++fraction; }
            }
        }
    }
    return !__builtin_add_overflow(whole, fraction, &whole) && store(whole, negative, out);
}
}  // namespace decimal_detail

// Parse a decimal literal without converting through binary floating point.
// Extra fractional zeroes are accepted. Nonzero digits beyond place 10 are not.
inline bool from_text(std::string_view s, __int128 &out) noexcept {
    using namespace decimal_detail;
    if (s.empty() || s.size() > 128) return false;
    const bool negative = s.front() == '-';
    if (negative || s.front() == '+') s.remove_prefix(1);
    U coefficient = 0;
    int shift = 10, trailing = 0;
    bool dot = false, digit = false;
    for (; !s.empty(); s.remove_prefix(1)) {
        const char c = s.front();
        if (c == 'e' || c == 'E') break;
        if (!dot && c == '.') { dot = true; continue; }
        if (c < '0' || c > '9') return false;
        digit = true;
        if (dot) --shift;
        if (c == '0') { ++trailing; continue; }
        if (coefficient && trailing) {
            if (trailing >= int(powers.size()) ||
                __builtin_mul_overflow(coefficient, powers[trailing], &coefficient)) return false;
        }
        trailing = 0;
        if (coefficient > sign_bit / 10) return false;
        coefficient = coefficient * 10 + unsigned(c - '0');
    }
    if (!digit) return false;
    if (!s.empty()) {
        s.remove_prefix(1);
        const bool minus = s.starts_with('-');
        if (minus || s.starts_with('+')) s.remove_prefix(1);
        if (s.empty()) return false;
        int exponent = 0;
        for (char c : s) {
            if (c < '0' || c > '9') return false;
            exponent = exponent * 10 + (c - '0');
            if (exponent > 324) return false;
        }
        shift += minus ? -exponent : exponent;
    }
    if (!coefficient) { out = 0; return true; }
    shift += trailing;
    if (shift < 0 || shift >= int(powers.size()) ||
        __builtin_mul_overflow(coefficient, powers[shift], &coefficient)) return false;
    return store(coefficient, negative, out);
}

inline bool from_double(double x, __int128 &scaled) noexcept {
    using namespace decimal_detail;
    // Only cast within the exact consecutive-integer range. Larger binary
    // integers may have a different shortest decimal (e.g. 1e23).
    if (x >= -0x1p53 && x <= 0x1p53) {
        const auto n = static_cast<std::int64_t>(x);
        if (double(n) == x) {
            scaled = I(n) * I(scale);
            return true;
        }
    }
    if (!std::isfinite(x)) return false;
    char buf[32];
    const auto result = std::to_chars(buf, buf + sizeof buf, x, std::chars_format::general);
    return result.ec == std::errc{} && from_text({buf, std::size_t(result.ptr - buf)}, scaled);
}

inline bool to_double(__int128 scaled, double &out) noexcept {
    using namespace decimal_detail;
    U n = magnitude(scaled);
    if (n <= max_exact * scale && n % scale == 0) {
        out = static_cast<double>(static_cast<std::int64_t>(scaled / I(scale)));
        return true;
    }
    double candidate;
    if (n <= max_exact) {
        // Both operands are exact binary64 integers. No double rounding.
        candidate = static_cast<double>(static_cast<std::int64_t>(scaled)) / 1e10;
    } else {
        // Convert the full coefficient in one step, avoiding a rounded
        // intermediate double for values with more than 53 significant bits.
        char buf[44];
        char *p = buf + sizeof buf;
        *--p = '0'; *--p = '1'; *--p = '-'; *--p = 'e';
        while (n) {
            *--p = static_cast<char>('0' + n % 10);
            n /= 10;
        }
        if (scaled < 0) *--p = '-';
        const auto result = std::from_chars(p, buf + sizeof buf, candidate, std::chars_format::general);
        if (result.ec != std::errc{} || result.ptr != buf + sizeof buf) return false;
    }
    I check = 0;
    if (!from_double(candidate, check) || check != scaled) return false;
    out = candidate;
    return true;
}

inline bool add(__int128 a, __int128 b, __int128 &out) noexcept {
    __int128 result;
    if (__builtin_add_overflow(a, b, &result)) return false;
    out = result;
    return true;
}

inline bool sub(__int128 a, __int128 b, __int128 &out) noexcept {
    __int128 result;
    if (__builtin_sub_overflow(a, b, &result)) return false;
    out = result;
    return true;
}

inline bool mul(__int128 a, __int128 b, __int128 &out) noexcept {
    using namespace decimal_detail;
    return product_ratio(magnitude(a), magnitude(b), scale, (a < 0) != (b < 0), out);
}

inline bool div(__int128 a, __int128 b, __int128 &out) noexcept {
    using namespace decimal_detail;
    return b != 0 && product_ratio(magnitude(a), scale, magnitude(b), (a < 0) != (b < 0), out);
}
}  // namespace psi
