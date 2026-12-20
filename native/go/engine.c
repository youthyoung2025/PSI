/* PSI 2.8.0. Thin SQLite ABI. Go performs the decimal arithmetic.
   Python's legacy helpers run only after Go has returned to SQLite. */
#include <sqlite3ext.h>
#include <stdatomic.h>
#include <string.h>
#include "bridge.h"

static _Atomic(const sqlite3_api_routines *) sqlite3_api;
static atomic_flag pinned = ATOMIC_FLAG_INIT;
enum { FLAGS = SQLITE_UTF8 | SQLITE_DETERMINISTIC };

typedef struct {
    const char *name;
    const char *sql;
    int op;
} Operation;

static Operation operations[] = {
    {"jxc_add", "SELECT jxc_py_add(?1,?2)", PSI_ADD},
    {"jxc_sub", "SELECT jxc_py_sub(?1,?2)", PSI_SUB},
    {"jxc_mul", "SELECT jxc_py_mul(?1,?2)", PSI_MUL},
    {"jxc_div", "SELECT jxc_py_div(?1,?2)", PSI_DIV},
};

/* These are fixed, read-only statements. Never interpolate values. */
static void fallback(sqlite3_context *ctx, const char *sql, sqlite3_value **args,
                     const char *series) {
    sqlite3 *db = sqlite3_context_db_handle(ctx);
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, sql, -1, &stmt, NULL);
    if (rc == SQLITE_OK) {
        if (series) {
            rc = sqlite3_bind_text(stmt, 1, series, -1, SQLITE_STATIC);
        } else {
            rc = sqlite3_bind_value(stmt, 1, args[0]);
            if (rc == SQLITE_OK) rc = sqlite3_bind_value(stmt, 2, args[1]);
        }
    }
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);
    if (rc == SQLITE_ROW) {
        sqlite3_result_value(ctx, sqlite3_column_value(stmt, 0));
    } else {
        sqlite3_result_error(ctx, sqlite3_errmsg(db), -1);
        sqlite3_result_error_code(ctx, rc == SQLITE_DONE ? SQLITE_ERROR : rc);
    }
    sqlite3_finalize(stmt);
}

static uint64_t bits(sqlite3_value *arg, int type) {
    if (type == SQLITE_INTEGER) return (uint64_t)sqlite3_value_int64(arg);
    double x = sqlite3_value_double(arg);
    uint64_t n;
    memcpy(&n, &x, sizeof n);
    return n;
}

static void binary(sqlite3_context *ctx, int argc, sqlite3_value **args) {
    (void)argc;
    int a = sqlite3_value_type(args[0]), b = sqlite3_value_type(args[1]);
    if (a == SQLITE_NULL || b == SQLITE_NULL) {
        sqlite3_result_null(ctx);
        return;
    }
    const Operation *op = sqlite3_user_data(ctx);
    if ((a == SQLITE_INTEGER || a == SQLITE_FLOAT) && (b == SQLITE_INTEGER || b == SQLITE_FLOAT)) {
        unsigned integers = (a == SQLITE_INTEGER) | ((b == SQLITE_INTEGER) << 1);
        double value;
        if (psiDecimal(op->op, integers, bits(args[0], a), bits(args[1], b), &value)) {
            sqlite3_result_double(ctx, value);
            return;
        }
    }
    fallback(ctx, op->sql, args, NULL);
}

typedef struct {
    psi_batch batch;
    sqlite3_str *series;
    int failed;
} Sum;

static void sum_error(sqlite3_context *ctx, Sum *sum) {
    sum->failed = 1;
    sqlite3_result_error(ctx, "user-defined aggregate's 'step' method raised error", -1);
}

static void check_series(sqlite3_context *ctx, Sum *sum) {
    int error = sqlite3_str_errcode(sum->series);
    if (error != SQLITE_OK) {
        sum->failed = 1;
        sqlite3_result_error_code(ctx, error);
    }
}

/* One transition to Go per batch. For legacy data the first chunk begins
   with the accumulated exact subtotal; each later item starts with a comma. */
static void flush(sqlite3_context *ctx, Sum *sum, int mode, double *value) {
    if (sum->series) {
        if (!sum->batch.count) return;
        mode = PSI_CONTINUE_TEXT;
    }
    char csv[PSI_CSV_BYTES];
    int n = psiConsume(&sum->batch, mode, value, csv);
    sum->batch.count = 0;
    sum->batch.integers = 0;
    if (n < 0 || n > PSI_CSV_BYTES) {
        sum_error(ctx, sum);
    } else if (n) {
        if (!sum->series) sum->series = sqlite3_str_new(sqlite3_context_db_handle(ctx));
        sqlite3_str_append(sum->series, csv, n);
        check_series(ctx, sum);
    }
}

static void sum_step(sqlite3_context *ctx, int argc, sqlite3_value **args) {
    (void)argc;
    int type = sqlite3_value_type(args[0]);
    if (type == SQLITE_NULL) return;
    Sum *sum = sqlite3_aggregate_context(ctx, sizeof(Sum));
    if (!sum) {
        sqlite3_result_error_nomem(ctx);
        return;
    }
    double unused;
    if (type == SQLITE_INTEGER || type == SQLITE_FLOAT) {
        int i = sum->batch.count++;
        if (type == SQLITE_INTEGER) sum->batch.integers |= UINT32_C(1) << i;
        sum->batch.values[i] = bits(args[0], type);
        if (sum->batch.count == PSI_BATCH) flush(ctx, sum, PSI_MORE, &unused);
        return;
    }
    if (type == SQLITE_TEXT) {
        const char *text = (const char *)sqlite3_value_text(args[0]);
        int n = sqlite3_value_bytes(args[0]);
        if (text && n && !memchr(text, ',', n) && !memchr(text, 0, n)) {
            flush(ctx, sum, PSI_START_TEXT, &unused);
            if (sum->failed) return;
            sqlite3_str_appendchar(sum->series, 1, ',');
            sqlite3_str_append(sum->series, text, n);
            check_series(ctx, sum);
            return;
        }
    }
    sum_error(ctx, sum);
}

static void sum_final(sqlite3_context *ctx) {
    Sum *sum = sqlite3_aggregate_context(ctx, 0);
    if (!sum) {
        sqlite3_result_null(ctx);
        return;
    }
    double value = 0;
    if (!sum->failed) flush(ctx, sum, PSI_FINAL, &value);
    if (sum->series) {
        char *series = sqlite3_str_finish(sum->series);
        if (!sum->failed) {
            if (!series) sqlite3_result_error_nomem(ctx);
            else fallback(ctx, "SELECT jxc_py_total(?1)", NULL, series);
        }
        sqlite3_free(series);
    } else if (!sum->failed) {
        sqlite3_result_double(ctx, value);
    }
}

static void version(sqlite3_context *ctx, int argc, sqlite3_value **args) {
    (void)argc;
    (void)args;
    sqlite3_result_text(ctx, "2.8.0", -1, SQLITE_STATIC);
}

#if defined(_WIN32)
#define PSI_EXPORT __declspec(dllexport)
#else
#define PSI_EXPORT __attribute__((visibility("default")))
#endif

PSI_EXPORT int sqlite3_extension_init(sqlite3 *db, char **err, const sqlite3_api_routines *api) {
    /* Different connections may initialize concurrently. Never overwrite an
       API table while another connection is using it. */
    const sqlite3_api_routines *expected = NULL;
    if (!atomic_compare_exchange_strong(&sqlite3_api, &expected, api) && expected != api)
        return SQLITE_ERROR;
    if (sqlite3_libversion_number() < 3024000) return SQLITE_ERROR;

    int rc = sqlite3_create_function(db, "psi_native_version", 0, FLAGS, NULL, version, NULL, NULL);
    if (rc != SQLITE_OK) return rc;
    rc = sqlite3_create_function(db, "jxc_sum", 1, FLAGS, NULL, NULL, sum_step, sum_final);
    size_t installed = 0;
    if (rc == SQLITE_OK) {
        for (; installed < sizeof operations / sizeof *operations; ++installed) {
            Operation *op = &operations[installed];
            rc = sqlite3_create_function(db, op->name, 2, FLAGS, op, binary, NULL, NULL);
            if (rc != SQLITE_OK) break;
        }
        if (rc == SQLITE_OK) {
            /* The Go runtime must stay loaded after the first connection
               closes. Retain only one loader reference for the process. */
            return atomic_flag_test_and_set(&pinned) ? SQLITE_OK : SQLITE_OK_LOAD_PERMANENTLY;
        }
        sqlite3_create_function(db, "jxc_sum", 1, FLAGS, NULL, NULL, NULL, NULL);
    }
    if (err) *err = sqlite3_mprintf("PSI decimal registration failed (%d)", rc);
    while (installed)
        sqlite3_create_function(db, operations[--installed].name, 2, FLAGS, NULL, NULL, NULL, NULL);
    sqlite3_create_function(db, "psi_native_version", 0, FLAGS, NULL, NULL, NULL, NULL);
    return rc;
}
