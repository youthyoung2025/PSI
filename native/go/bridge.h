#ifndef PSI_DECIMAL_BRIDGE_H
#define PSI_DECIMAL_BRIDGE_H

#include <stdint.h>

enum { PSI_ADD, PSI_SUB, PSI_MUL, PSI_DIV };
enum { PSI_MORE, PSI_FINAL, PSI_START_TEXT, PSI_CONTINUE_TEXT };
enum { PSI_BATCH = 32, PSI_CSV_BYTES = 64 + 32 * PSI_BATCH };

/* SQLite owns this memory. An integer bit preserves an exact signed int64,
   otherwise a value holds the binary64 bits of a REAL. Never store Go pointers. */
typedef struct {
    int64_t hi;
    uint64_t lo;
    int places;
    int count;
    uint32_t integers;
    uint64_t values[PSI_BATCH];
} psi_batch;

int psiDecimal(int op, unsigned int integers, uint64_t a, uint64_t b, double *out);
int psiConsume(psi_batch *batch, int mode, double *out, char *csv);

#endif
