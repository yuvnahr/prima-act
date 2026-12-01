#pragma once
#include "controller.hpp"
#include <memory>
#include <mutex>

// Acceptance, not an upstream timestamp or a planned replay offset, is release.
// Clock.now() must be thread-safe and monotonic in one host clock domain.
template<class Event, class Clock> class Sequencer {
public:
    struct Entry { std::size_t sequence; Tick release; std::shared_ptr<const Event> event; bool delivered; };
    struct Check { Tick time; std::size_t frontier; };
    struct Costs { Tick wait = 0, hold = 0; std::size_t acquisitions = 0; };
private:
    Clock& clock;
    std::mutex mutex;
    std::vector<Entry> entries;
    Tick last = 0;
    Costs costs;
    struct Guard {
        Sequencer& owner;
        Tick acquired;
        explicit Guard(Sequencer& s) : owner(s), acquired(s.clock.now()) {
            s.mutex.lock();
            const Tick start = s.clock.now();
            s.costs.wait += start - acquired;
            acquired = start;
            ++s.costs.acquisitions;
        }
        ~Guard() { owner.costs.hold += owner.clock.now() - acquired; owner.mutex.unlock(); }
    };
    Tick stamp() {
        const Tick t = clock.now();
        if (t < last) throw std::invalid_argument("producer clock moved backward");
        return last = t;
    }
public:
    explicit Sequencer(Clock& c) : clock(c) {}
    std::size_t accept(Event event, bool delivered = true, Tick* accepted_at = nullptr) {
        auto owned = std::make_shared<const Event>(std::move(event));
        Guard guard(*this);
        const auto sequence = entries.size() + 1;
        const auto release = stamp();
        entries.push_back({sequence, release, std::move(owned), delivered});
        if (accepted_at) *accepted_at = release;
        return sequence;
    }
    // Delivery may lag acceptance; duplicate/out-of-range delivery is an error.
    void deliver(std::size_t sequence) {
        Guard guard(*this);
        if (!sequence || sequence > entries.size() || entries[sequence-1].delivered)
            throw std::invalid_argument("unknown or duplicate delivery");
        entries[sequence-1].delivered = true;
    }
    std::optional<Entry> next(std::size_t admitted) {
        Guard guard(*this);
        if (admitted > entries.size()) throw std::invalid_argument("invalid admitted sequence");
        if (admitted == entries.size() || !entries[admitted].delivered) return std::nullopt;
        return entries[admitted];
    }
    Check capture() {
        Guard guard(*this);
        return {stamp(), entries.size()};
    }
    Costs accounting() { Guard guard(*this); return costs; }
    std::vector<Entry> log() { Guard guard(*this); return entries; }
};

enum class LivePolicy { prefix, strict, precheck, interruptible };
struct LiveCosts {
    std::size_t chunks = 0, encoded = 0, wasted = 0, peak_pending = 0;
    std::size_t invalidations = 0, deadline_aborts = 0, retry_exhausted = 0;
    Tick admission = 0, query = 0, encoding = 0, checks = 0, handoff = 0;
    // Causes count failed attempts, not mutually exclusive terminal demands.
    std::size_t query_late = 0, admission_late = 0, encoding_late = 0, check_late = 0;
};

// One scheduler owns the engine. Producers may accept concurrently. Partial wire
// buffers never escape encode(); only owned, complete bytes reach Publication.
template<class Event, class Engine, class Clock>
std::vector<Publication> schedule_live(Sequencer<Event, Clock>& producer, Engine& engine,
    const std::vector<Demand>& demands, Clock& clock, LivePolicy policy, Encoding encoding,
    LiveCosts& costs, std::size_t chunk_bytes = 4096, std::size_t retry_limit = 100000) {
    if (!chunk_bytes || !retry_limit) throw std::invalid_argument("zero live bound");
    for (const auto& d : demands)
        if (d.release < 0 || d.deadline < d.release) throw std::invalid_argument("invalid demand");
    std::vector<Publication> results(demands.size());
    std::size_t admitted = 0, remaining = demands.size(), next_reader = 0, retained = 0;
    auto finish = [&](std::size_t i, Tick t) {
        auto& r = results[i];
        r.finished = true; r.checked_at = t; r.frontier = admitted;
        r.overshoot = std::max(Tick{0}, t-demands[i].deadline); --remaining;
    };
    auto expire = [&] {
        const Tick t = clock.now();
        for (std::size_t i = 0; i < demands.size(); ++i)
            if (!results[i].finished && t >= demands[i].deadline) finish(i,t);
    };
    while (remaining) {
        expire();
        while (remaining) {
            auto event = producer.next(admitted);
            if (!event) break;
            if (event->sequence != admitted + 1) throw std::runtime_error("sequence gap");
            Tick start = clock.now();
            engine.apply(*event->event);
            ++admitted;
            costs.admission += clock.now()-start;
            for (std::size_t i = 0; i < demands.size(); ++i)
                if (!results[i].finished && start < demands[i].deadline && clock.now() >= demands[i].deadline)
                    ++costs.admission_late;
            expire();
        }
        if (!remaining) break;
        std::size_t reader = demands.size();
        for (std::size_t offset = 0; offset < demands.size(); ++offset) {
            const auto i = (next_reader + offset) % demands.size();
            if (!results[i].finished && demands[i].release <= clock.now()) { reader=i; break; }
        }
        if (reader == demands.size()) { clock.idle(); continue; }
        next_reader = (reader+1)%demands.size();
        auto& result = results[reader];
        const auto& demand = demands[reader];
        if (result.attempts == retry_limit) {
            ++costs.retry_exhausted; finish(reader,clock.now()); continue;
        }
        ++result.attempts;
        Tick start = clock.now();
        auto candidate = engine.query_chunk(demand.anchor);
        const auto candidate_capacity = engine.pending_bytes(candidate);
        costs.peak_pending = std::max(costs.peak_pending,retained+candidate_capacity);
        costs.query += clock.now()-start;
        if (clock.now() >= demand.deadline) ++costs.query_late;
        bool valid = true;
        auto checkpoint = [&] {
            const Tick before = clock.now();
            const auto check = producer.capture();
            costs.checks += clock.now()-before;
            if (check.time >= demand.deadline) { ++costs.deadline_aborts; valid=false; }
            if (policy != LivePolicy::prefix && check.frontier != admitted) {
                ++costs.invalidations; valid=false;
            }
            return valid;
        };
        if (policy == LivePolicy::precheck || policy == LivePolicy::interruptible) checkpoint();
        std::optional<std::string> bytes;
        const auto encoded_before = costs.encoded;
        start = clock.now();
        if (valid && (candidate.complete || encoding == Encoding::always)) {
            bytes = engine.encode(candidate, policy == LivePolicy::interruptible ? chunk_bytes : 0,
                [&](std::size_t produced, std::size_t pending) {
                    costs.encoded += produced; ++costs.chunks;
                    costs.peak_pending = std::max(costs.peak_pending,retained+candidate_capacity+pending);
                    return policy != LivePolicy::interruptible || checkpoint();
                });
        }
        const Tick encoded_at = clock.now();
        costs.encoding += encoded_at-start;
        if (encoded_at >= demand.deadline) ++costs.encoding_late;
        // Engine-to-controller ownership transfer is charged before certification.
        const auto final = producer.capture();
        costs.handoff += final.time-encoded_at;
        if (final.time >= demand.deadline) ++costs.check_late;
        engine.record_live_attempt(reader,admitted,final.frontier,final.time,candidate.complete,
                                   bytes.has_value(),valid);
        if (candidate.complete && valid && bytes && final.time < demand.deadline &&
            (policy == LivePolicy::prefix || final.frontier == admitted)) {
            result.bytes = std::move(*bytes); result.served = true;
            retained += result.bytes.capacity()+1;
            costs.peak_pending = std::max(costs.peak_pending,retained);
            finish(reader,final.time);
        } else costs.wasted += costs.encoded-encoded_before;
        if (!result.finished && candidate.terminal) finish(reader,final.time);
        expire();
        if (!candidate.complete && clock.now() == start) clock.idle();
    }
    return results;
}
