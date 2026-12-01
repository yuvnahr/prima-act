#include "boundary.hpp"
#include "vendor/fresh/live_controller.hpp"
#include <atomic>
#include <functional>

namespace {
struct Clock {
    std::atomic<Tick> time{0};
    Tick now() const { return time.load(); }
    void idle() { ++time; }
};
}

struct PrimaSession {
    Clock clock;
    Sequencer<int, Clock> producer{clock};
    bool started = false;
};

namespace {
struct Engine {
    PrimaSession& session;
    PrimaApply on_apply;
    PrimaQuery query;
    PrimaEncode encoding;
    PrimaCheck check;
    size_t frontier = 0;
    int demand = 0;
    struct Candidate { bool complete, terminal; std::string bytes; };
    size_t pending_bytes(const Candidate& candidate) const { return candidate.bytes.size(); }

    void apply(int event) {
        session.clock.idle();
        expect(on_apply(event, ++frontier, session.clock.now()) == 0, "apply callback failed");
    }

    Candidate query_chunk(int reader) {
        demand = reader;
        char bytes[PRIMA_WIRE_CAP];
        int size = query(reader, frontier, session.clock.now(), bytes, sizeof bytes);
        expect(size >= 0 && size <= PRIMA_WIRE_CAP, "query callback failed or exceeded wire bound");
        session.clock.time += 2;
        return {size > 0, size == 0, std::string(bytes, static_cast<size_t>(size))};
    }

    std::optional<std::string> encode(Candidate candidate, size_t,
            const std::function<bool(size_t, size_t)>& account) {
        session.clock.idle();
        expect(encoding(demand, session.clock.now()) == 0, "encoding callback failed");
        session.clock.idle();
        const auto size = candidate.bytes.size();
        if (!account(size, size)) return std::nullopt;
        return std::move(candidate.bytes);
    }

    void record_live_attempt(size_t reader, size_t applied, size_t accepted, Tick time,
                             bool approved, bool encoded, bool) {
        expect(applied == frontier, "applied frontier mismatch");
        expect(check(static_cast<int>(reader), applied, accepted, time, approved, encoded) == 0,
               "check callback failed");
    }
};
}

const char* prima_error() { return last_error; }

PrimaSession* prima_create() {
    PrimaSession* session = nullptr;
    boundary([&] { session = new PrimaSession; });
    return session;
}

void prima_destroy(PrimaSession* session) { delete session; }

int64_t prima_offer(PrimaSession* session, int event, int delivered, int64_t* accepted_at) {
    int64_t sequence = -1;
    boundary([&] {
        expect(session && event > 0, "invalid event");
        sequence = static_cast<int64_t>(session->producer.accept(event, delivered != 0, accepted_at));
    });
    return sequence;
}

int prima_deliver(PrimaSession* session, size_t sequence) {
    return boundary([&] {
        expect(session != nullptr, "missing session");
        session->producer.deliver(sequence);
    });
}

int prima_schedule(PrimaSession* session, const PrimaDemand* demands, size_t count,
                   PrimaApply apply, PrimaQuery query, PrimaEncode encode, PrimaCheck check,
                   PrimaPublication* out) {
    return boundary([&] {
        expect(session && !session->started && demands && count && count <= PRIMA_DEMAND_CAP &&
               apply && query && encode && check && out, "invalid schedule arguments");
        session->started = true;
        std::vector<Demand> ordered;
        for (size_t i = 0; i < count; ++i) {
            expect(demands[i].deadline <= 1000000, "fixture clock bound exceeded");
            ordered.push_back({static_cast<int>(i), demands[i].arrival, demands[i].deadline});
        }
        Engine engine{*session, apply, query, encode, check};
        LiveCosts costs;
        const auto results = schedule_live(session->producer, engine, ordered, session->clock,
                                           LivePolicy::strict, Encoding::complete_only, costs, 4096, 8);
        for (size_t i = 0; i < count; ++i) {
            const auto& result = results[i];
            auto& record = out[i];
            record = {result.served, result.checked_at, result.frontier, result.attempts,
                      result.bytes.size(), {}};
            std::copy(result.bytes.begin(), result.bytes.end(), record.bytes);
        }
    });
}
