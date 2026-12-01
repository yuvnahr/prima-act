#include "bridge.h"
#include <algorithm>
#include <array>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
void check(bool condition, const char* reason) {
    if (!condition) throw std::runtime_error(reason);
}

int scored = 0;
int score(int begin, int count, double* out) {
    if (begin != scored) return -1;
    std::fill_n(out, count, 1.);
    scored += count;
    return 0;
}

PrimaBytes view(const std::string& bytes) { return {bytes.data(), bytes.size()}; }

std::vector<std::string> observations;
int verify(PrimaBytes bytes, size_t, int final) {
    const std::string value(bytes.data, bytes.size);
    observations.push_back(value + (final ? "F" : "D"));
    if (value == "initial") return 1;
    if (value == "child") return final ? 1 : 0;
    return 0;
}

PrimaSession* session;
bool mutate;
std::vector<int> applied;
std::vector<int64_t> times;

int apply(int event, size_t, int64_t) {
    applied.push_back(event);
    return 0;
}

int query(int, size_t frontier, int64_t, char* out, size_t cap) {
    if (cap < 3 || frontier > 2) return -1;
    out[0] = 'P';
    out[1] = '\0';
    out[2] = static_cast<char>('1' + frontier);
    return 3;
}

int encoding(int, int64_t time) {
    if (mutate) {
        mutate = false;
        int64_t accepted;
        if (prima_offer(session, 7, 1, &accepted) != 1 || accepted != time) return -1;
    }
    return 0;
}

int record(int, size_t, size_t, int64_t time, int, int) {
    times.push_back(time);
    return 0;
}

void schedule(bool update, int64_t deadline, bool served, size_t frontier, int64_t checked) {
    session = prima_create();
    mutate = update;
    times.clear();
    applied.clear();
    const PrimaDemand demands[] = {{0, deadline}};
    PrimaPublication result{};
    const int status = prima_schedule(session, demands, 1, apply, query, encoding, record, &result);
    prima_destroy(session);
    check(status == 0, "native scheduling failed");
    check(result.served == served && result.frontier == frontier && result.checked_at == checked,
          "unexpected publication");
    check(!times.empty() && times.front() == 4, "missing post-encoding check");
    if (served)
        check(result.size == 3 && result.bytes[0] == 'P' && result.bytes[1] == '\0' &&
              result.bytes[2] == '1' + frontier, "owned bytes lost");
    else check(result.size == 0, "miss retained wire bytes");
}
}

int main() {
    try {
        std::array<double, 100> dense{};
        std::array<int, 100> ids{};
        for (size_t i = 0; i < ids.size(); ++i) ids[i] = 100 - static_cast<int>(i);
        for (const int cap : {0, 31, 32, 64, 68, 96, 100}) {
            scored = 0;
            PrimaPrefix out{};
            check(prima_prefix(dense.data(), ids.data(), -1, cap, score, &out) == 0, "prefix call");
            const int expected = cap >= 100 ? 100 : cap >= 96 ? 96 : cap >= 64 ? 64 : cap >= 32 ? 32 : 0;
            check(out.paid == scored && scored == expected && out.incomplete == (cap != 100) &&
                  out.pool_complete == (cap == 100), "prefix batch or completeness");
            if (scored) check(out.ids[0] == 101 - scored, "corpus-ID tie break");
        }
        scored = 0;
        PrimaPrefix prefix{};
        check(prima_prefix(dense.data(), ids.data(), 1, 100, score, &prefix) == 0 &&
              prefix.paid == 32 && !prefix.incomplete, "model stage exit");

        const std::string initial = "initial", child = "child", sibling = "sibling";
        const std::string setup = "{}", diagnostics = "\"diag\"", finals = "\"final\"";
        const std::string first = "first", second = "second";
        const PrimaProposal actions[] = {{view(first), view(child), 0}, {view(second), view(sibling), 0}};
        const PrimaBytes diag = view(diagnostics), fin = view(finals);
        PrimaConfirmation confirmation{};
        const PrimaUsage caps{100, 10, 30, 30, 10000};
        check(prima_confirm(view(initial), view(setup), actions, 2, &diag, 1, &fin, 1,
                            caps, 1, verify, &confirmation) == 0, "confirmation call");
        check(confirmation.approved && confirmation.selected == 2 &&
              observations == std::vector<std::string>{"initialD", "initialD", "childD",
                  "childF", "siblingD", "siblingF"} &&
              confirmation.used.applications == 2 && confirmation.used.work == 16, "recheck/DFS/finals");

        schedule(false, 40, true, 0, 4);
        schedule(true, 40, true, 1, 9);
        check(applied == std::vector<int>{7} && times == std::vector<int64_t>{4, 9}, "retry");
        schedule(true, 4, false, 0, 4);
        check(applied.empty(), "applied after deadline");

        session = prima_create();
        check(prima_offer(session, 7, 0, nullptr) == 1 && prima_offer(session, 8, 1, nullptr) == 2,
              "out of order acceptance");
        check(prima_deliver(session, 2) == -1 && prima_deliver(session, 1) == 0,
              "delivery accepted duplicate");
        const PrimaDemand demand{0, 50};
        PrimaPublication result{};
        check(prima_schedule(session, &demand, 1, apply, query, encoding, record, &result) == 0,
              "delivery schedule");
        prima_destroy(session);
        check(applied == std::vector<int>{7, 8} && result.served && result.frontier == 2,
              "admission skipped next delivered sequence");
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
