// Fixed-point sales batch. Input and verify streams are little-endian.
#include "decimal.hpp"
#include <array>
#include <bit>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <vector>

using I = __int128;
struct Item { std::int64_t qty, price; };
struct Total { I qty = 0, amount = 0; };
static_assert(std::endian::native == std::endian::little && sizeof(Item) == 16);

inline I line(const Item& item) {
    I amount = 0;
    if (!psi::mul(item.qty, item.price, amount)) std::abort();
    return amount;
}

inline void add(Total& total, I qty, I amount) {
    if (!psi::add(total.qty, qty, total.qty) || !psi::add(total.amount, amount, total.amount)) std::abort();
}

Total batch(const std::vector<Item>& rows, unsigned workers) {
    std::array<Total, 4> totals{};
    std::array<std::thread, 3> threads;
    auto process = [&](unsigned k) {
        Total local;
        const auto end = rows.size() * (k + 1) / workers;
        for (auto i = rows.size() * k / workers; i < end; ++i)
            add(local, rows[i].qty, line(rows[i]));
        totals[k] = local;
    };
    for (unsigned k = 1; k < workers; ++k) threads[k - 1] = std::thread(process, k);
    process(0);
    for (unsigned k = 1; k < workers; ++k) {
        threads[k - 1].join();
        add(totals[0], totals[k].qty, totals[k].amount);
    }
    return totals[0];
}

void print(I value) {
    std::printf(" %016llx%016llx", static_cast<unsigned long long>(value >> 64),
                 static_cast<unsigned long long>(value));
}

int main(int argc, char** argv) {
    if (argc != 4) return 2;
    const unsigned workers = std::atoi(argv[2]);
    const int rounds = std::atoi(argv[3]);
    if ((workers != 1 && workers != 4) || rounds < 0 || rounds > 1000) return 2;
    auto* f = std::fopen(argv[1], "rb");
    if (!f || std::fseek(f, 0, SEEK_END)) return 2;
    const long size = std::ftell(f);
    if (size <= 0 || size % 16 || size > 16 * 10'000'000) return 2;
    std::rewind(f);
    std::vector<Item> rows(size / 16);
    if (std::fread(rows.data(), 16, rows.size(), f) != rows.size()) return 2;
    std::fclose(f);

    if (!rounds) {
        for (const auto& row : rows) {
            const I result = line(row);
            if (std::fwrite(&result, sizeof result, 1, stdout) != 1) return 2;
        }
        return 0;
    }
    using Clock = std::chrono::steady_clock;
    for (int i = -2; i < rounds; ++i) {
        const auto start = Clock::now();
        const auto answer = batch(rows, workers);
        const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
        std::printf("%lld", static_cast<long long>(ns.count()));
        print(answer.qty);
        print(answer.amount);
        std::puts("");
    }
}
