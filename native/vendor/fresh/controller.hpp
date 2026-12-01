#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using Tick = std::int64_t;
enum class Contract { release_fresh, admitted_prefix };
enum class Encoding { always, complete_only };
struct Demand { int anchor; Tick release, deadline; };
struct Publication {
    bool served = false;
    Tick checked_at = 0;
    std::size_t frontier = 0, attempts = 0;
    std::string bytes;
    bool finished = false;
    Tick overshoot = 0;
};

// Event.release is a Tick; immutable ordered events extend engine initial state by [0, frontier).
// Engine: apply(event), query_chunk(anchor), encode(candidate), record_attempt(candidate, bytes, demand).
// Clock: now(), wait_until(t); all engine work is serial and advances this same clock.
// The engine must return prefix-correct candidates and eventually advance time or finish.
// Freshness ends at the post-encoding read, before any subsequent transport.
// One nonpreemptive query+encoding attempt per turn; updates have priority between turns.
// O(n + m + m*operations + engine work), O(m) results, excluding candidates/output.
template<class Event, class Engine, class Clock>
std::vector<Publication> schedule(const std::vector<Event>& events, std::size_t& frontier,
                                  Engine& engine, const std::vector<Demand>& demands, Clock& clock,
                                  Contract contract = Contract::release_fresh,
                                  Encoding encoding = Encoding::always) {
    if (frontier > events.size())
        throw std::invalid_argument("invalid frontier");
    for (const auto& demand : demands)
        if (demand.release < 0 || demand.deadline < demand.release)
            throw std::invalid_argument("invalid demand");
    Tick previous = -1;
    for (const auto& event : events) {
        if (event.release < 0 || event.release < previous)
            throw std::invalid_argument("events must have ordered nonnegative releases");
        previous = event.release;
    }
    Tick time = clock.now();
    if (time < 0 || (frontier && events[frontier - 1].release > time))
        throw std::invalid_argument("negative clock or future admitted event");
    auto read_clock = [&] {
        Tick next = clock.now();
        if (next < time)
            throw std::invalid_argument("clock moved backward");
        time = next;
    };
    std::vector<Publication> results(demands.size());
    std::size_t remaining = demands.size(), next_reader = 0;
    auto finish = [&](std::size_t reader) {
        auto& result = results[reader];
        result.finished = true;
        result.checked_at = time;
        result.frontier = frontier;
        result.overshoot = std::max(Tick{0}, time - demands[reader].deadline);
        --remaining;
    };
    auto expire = [&] {
        for (std::size_t i = 0; i < demands.size(); ++i)
            if (!results[i].finished && time >= demands[i].deadline)
                finish(i);
    };
    auto wait_until = [&](Tick release) {
        clock.wait_until(release);
        read_clock();
        if (time < release)
            throw std::invalid_argument("clock did not reach demand release");
    };
    // Preserve the single-demand interface's initial wait before doing admission work.
    if (demands.size() == 1) {
        Tick first = demands.front().release;
        if (time < first)
            wait_until(first);
    }
    while (remaining) {
        expire();
        // Re-read after each admission: admission itself can release more events.
        while (remaining && frontier < events.size() && events[frontier].release <= time) {
            engine.apply(events[frontier]);
            ++frontier;
            read_clock();
            expire();
        }
        if (!remaining)
            break;
        std::size_t reader = demands.size();
        for (std::size_t offset = 0; offset < demands.size(); ++offset) {
            auto i = (next_reader + offset) % demands.size();
            if (!results[i].finished && demands[i].release <= time) {
                reader = i;
                break;
            }
        }
        if (reader == demands.size()) {
            Tick wake = std::numeric_limits<Tick>::max();
            for (std::size_t i = 0; i < demands.size(); ++i)
                if (!results[i].finished)
                    wake = std::min(wake, demands[i].release);
            if (frontier < events.size())
                wake = std::min(wake, events[frontier].release);
            wait_until(wake);
            continue;
        }
        next_reader = (reader + 1) % demands.size();
        auto& result = results[reader];
        const Tick attempt_start = time;
        auto candidate = engine.query_chunk(demands[reader].anchor);
        std::string bytes;
        if (candidate.complete || encoding == Encoding::always)
            bytes = engine.encode(candidate);
        engine.record_attempt(candidate, bytes, reader);
        ++result.attempts;
        read_clock();
        if (!candidate.complete && time == attempt_start)
            throw std::runtime_error("incomplete attempt did not advance clock");
        bool current = frontier == events.size() || events[frontier].release > time;
        if (candidate.complete && time < demands[reader].deadline &&
            (contract == Contract::admitted_prefix || current)) {
            result.served = true;
            result.bytes = std::move(bytes);
            finish(reader);
        }
        expire();
    }
    return results;
}

template<class Event, class Engine, class Clock>
Publication publish(const std::vector<Event>& events, std::size_t& frontier,
                    Engine& engine, Demand demand, Clock& clock,
                    Contract contract = Contract::release_fresh,
                    Encoding encoding = Encoding::always) {
    auto results = schedule(events, frontier, engine, std::vector<Demand>{demand}, clock, contract, encoding);
    return std::move(results.front());
}

struct Bound {
    long double Q, A, R, B0, bg, rg, bi, ri, mu, theta;
};

// Every-interval arrival envelopes bg+rg*t, bi+ri*t; busy service >= mu*(t-theta)+.
// Q includes output, A is full admission, R is lost work per invalidation; one currency.
// Returns a sufficient duration, or no conclusion when residual service D <= 0.
// Premises must be established externally; observed timings cannot certify them. O(1).
std::optional<long double> completion_bound(Bound b) {
    for (auto value : {b.Q, b.A, b.R, b.B0, b.bg, b.rg, b.bi, b.ri, b.mu, b.theta})
        if (!std::isfinite(value) || value < 0)
            throw std::invalid_argument("bound parameters must be finite and nonnegative");
    long double D = b.mu - b.rg * b.A - b.ri * b.R;
    long double work = b.B0 + b.Q + b.bg * b.A + b.bi * b.R + b.mu * b.theta;
    if (!std::isfinite(D) || !std::isfinite(work))
        throw std::overflow_error("bound arithmetic overflow");
    if (D <= 0)
        return std::nullopt;
    long double duration = work / D;
    if (!std::isfinite(duration))
        throw std::overflow_error("bound duration overflow");
    return duration;
}

