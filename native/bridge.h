#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#  ifdef PRIMA_BUILD
#    define PRIMA_API __declspec(dllexport)
#  else
#    define PRIMA_API __declspec(dllimport)
#  endif
#elif defined(__GNUC__)
#  define PRIMA_API __attribute__((visibility("default")))
#else
#  define PRIMA_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* ABI v1. Caller owns arrays, output structs and callback storage.
   Callback pointers and borrowed byte views are valid only during the call.
   Operations return 0 on success and -1 on error unless documented otherwise.
   Copy prima_error() before the next call on the same thread. */
enum { PRIMA_WIRE_CAP = 4096, PRIMA_SUITE_CAP = 16, PRIMA_DEMAND_CAP = 64 };
typedef struct { const char* data; size_t size; } PrimaBytes;
typedef struct {
    int paid, target, incomplete, pool_complete, ranked;
    int ids[10];
} PrimaPrefix;
typedef int (*PrimaScorer)(int begin, int count, double* logits);
PRIMA_API const char* prima_error(void);
PRIMA_API int prima_prefix(const double dense[100], const int ids[100], double threshold,
                           int max_pairs, PrimaScorer scorer, PrimaPrefix* out);

typedef struct { uint64_t work, applications, verifications, primitives, bytes; } PrimaUsage;
typedef struct { PrimaBytes name, candidate; size_t target; } PrimaProposal;
typedef struct {
    int approved, exhausted;
    size_t selected; /* zero is incumbent, otherwise one-based proposal index */
    PrimaUsage used;
    char reason[32];
} PrimaConfirmation;
/* Verifier returns 0=Pass, 1=Fail, 2=Blocked, -1=callback error. */
typedef int (*PrimaVerifier)(PrimaBytes candidate, size_t test, int final);
PRIMA_API int prima_confirm(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                            size_t nproposals, const PrimaBytes* tests, size_t ntests,
                            const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                            int recheck, PrimaVerifier verifier, PrimaConfirmation* out);
/* Optional paid proposal callback, with the same candidate indices as PrimaConfirmation. */
typedef int (*PrimaApplication)(size_t parent, size_t candidate);
PRIMA_API int prima_confirm_trace(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                                  size_t nproposals, const PrimaBytes* tests, size_t ntests,
                                  const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                                  int recheck, PrimaVerifier verifier, PrimaApplication applied,
                                  PrimaConfirmation* out);
/* V2 supplies at most one proposal after rejecting the incumbent. Return 0 for
   no proposal, 1 with a borrowed byte view, or -1 for a callback error. */
typedef int (*PrimaSupply)(PrimaUsage spent, PrimaBytes* candidate);
PRIMA_API int prima_confirm_lazy_v2(PrimaBytes initial, PrimaBytes setup, const PrimaBytes* tests,
                                   size_t ntests, const PrimaBytes* finals, size_t nfinals,
                                   PrimaUsage caps, int recheck, PrimaVerifier verifier,
                                   PrimaApplication applied, PrimaSupply supply, PrimaConfirmation* out);

typedef struct PrimaSession PrimaSession;
typedef struct { int64_t arrival, deadline; } PrimaDemand;
typedef struct {
    int served;
    int64_t checked_at;
    size_t frontier, attempts, size;
    char bytes[PRIMA_WIRE_CAP];
} PrimaPublication;
/* A session owns its event queue, accepts events before or during its one run,
   and must be destroyed after all users have returned. Only offer/deliver may
   run concurrently with scheduling. Event IDs are caller-owned identity keys. */
PRIMA_API PrimaSession* prima_create(void);
PRIMA_API void prima_destroy(PrimaSession*);
PRIMA_API int64_t prima_offer(PrimaSession*, int event, int delivered, int64_t* accepted_at);
PRIMA_API int prima_deliver(PrimaSession*, size_t sequence);
/* Query returns approved bytes (>0), a terminal failure (0), or an error (-1).
   Encoding hook runs after bytes are owned and before the strict check.
   Every callback except query returns 0 on success. No callback runs locked. */
typedef int (*PrimaApply)(int event, size_t frontier, int64_t time);
typedef int (*PrimaQuery)(int demand, size_t frontier, int64_t time, char* out, size_t cap);
typedef int (*PrimaEncode)(int demand, int64_t time);
typedef int (*PrimaCheck)(int demand, size_t applied, size_t accepted, int64_t time,
                          int approved, int encoded);
PRIMA_API int prima_schedule(PrimaSession*, const PrimaDemand*, size_t count,
                             PrimaApply, PrimaQuery, PrimaEncode, PrimaCheck, PrimaPublication*);
#ifdef __cplusplus
}
#endif
