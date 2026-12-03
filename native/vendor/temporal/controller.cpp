#include "controller.hpp"

// Atomic admission; subtraction avoids overflow even with unlimited caps.
bool charge(Usage& used, const Limits& cap, const Usage& cost) {
    if (cost.work > cap.work - used.work ||
        cost.applications > cap.applications - used.applications ||
        cost.verifications > cap.verifications - used.verifications ||
        cost.primitives > cap.primitives - used.primitives ||
        cost.bytes > cap.bytes - used.bytes)
        return false;
    used.work += cost.work;
    used.applications += cost.applications;
    used.verifications += cost.verifications;
    used.primitives += cost.primitives;
    used.bytes += cost.bytes;
    return true;
}

std::string quote(const std::string& value) {
    std::string out = "\"";
    for (unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 32) {
                    out += "\\u00";
                    out += "0123456789abcdef"[c / 16];
                    out += "0123456789abcdef"[c % 16];
                } else out += static_cast<char>(c);
        }
    }
    return out + '"';
}

std::string proposal_json(const Action& a) {
    return "{\"name\":" + quote(a.name) + ",\"source\":" + quote(a.source) +
           ",\"target\":" + std::to_string(a.target) + "}";
}

bool ready(const Report& report) {
    return std::all_of(report.begin(), report.end(), [](Status s) { return s == Status::Pass; });
}

// Archive DFS: fixed depth two, stable failed-target priority, no visited-source pruning.
// W = 2A + V + P; G = 0. Every admitted verifier executes every scheduled primitive.
Result temporal_confirm(const Task& task, const Verifier& verifier,
                        const Limits& cap, bool confirm, Confirmation rule,
                        const Observer& observed, const ShamSize& sham_size,
                        const ApplicationObserver& applied, const LazyProposal& supply) {
    const std::uint64_t q = task.tests.size();
    const bool strong = !task.final_tests.empty();
    if (q == 0 || q > unlimited / 8 || task.final_tests.size() > unlimited / 8 ||
        !verifier || task.setup.empty())
        throw std::invalid_argument("tests, serialized setup and verifier required");
    for (const auto& test : task.tests)
        if (test.empty())
            throw std::invalid_argument("serialized test required");
    for (auto test = task.final_tests.begin(); test != task.final_tests.end(); ++test)
        if (test->empty() || std::find(task.tests.begin(), task.tests.end(), *test) != task.tests.end() ||
            std::find(task.final_tests.begin(), test, *test) != test)
            throw std::invalid_argument("final tests must be unique and distinct from diagnostics");
    for (const auto& a : task.proposals)
        if (a.target >= q)
            throw std::invalid_argument("proposal target out of range");
    if (supply && (!strong || !task.proposals.empty()))
        throw std::invalid_argument("lazy confirmation requires strong finals and no preloaded proposals");
    Result result{task.initial, false, false, {}};
    auto spend = [&](const Usage& cost) {
        if (!charge(result.used, cap, cost)) {
            result.exhausted = true;
            result.exhaustion_reason = cost.work > cap.work - result.used.work ? "work" :
                cost.applications > cap.applications - result.used.applications ? "actions" :
                cost.verifications > cap.verifications - result.used.verifications ? "verifiers" :
                cost.primitives > cap.primitives - result.used.primitives ? "primitives" : "bytes";
        }
        return !result.exhausted;
    };
    auto reserve = [&](std::uint64_t request, std::uint64_t response) {
        const auto remaining = cap.bytes - result.used.bytes;
        if (request > remaining || response > remaining - request) {
            result.exhausted = true;
            result.exhaustion_reason = "bytes_reservation";
        }
        return !result.exhausted;
    };
    if (!spend({0, 0, 0, 0, task.setup.size()}))
        return result;
    auto encode = [](const std::vector<std::string>& suite) {
        std::string tests = "[";
        for (const auto& test : suite) {
            if (tests.size() > 1) tests += ',';
            tests += test;
        }
        return tests + ']';
    };
    const auto tests = encode(task.tests);
    const auto final_tests = strong ? encode(task.final_tests) : tests;
    const std::uint64_t final_q = strong ? task.final_tests.size() : q;
    const auto diagnostic_bound = std::max<std::uint64_t>(64, 8*q);
    const auto final_bound = strong ? 1 + 6*final_q : diagnostic_bound;
    auto request_for = [&](const std::string& source, bool final) {
        return "{\"source\":" + quote(source) + ",\"tests\":" + (final ? final_tests : tests) + "}";
    };
    auto check = [&](const std::string& source, bool final, Report& report) {
        const auto count = final ? final_q : q;
        const auto request = request_for(source, final);
        if (!reserve(request.size(), final ? final_bound : diagnostic_bound) ||
            !spend({1 + count, 0, 1, count, 0}))
            return false;
        report.clear();
        std::uint64_t response = 1; // '[' plus one token and delimiter per status.
        for (std::size_t i = 0; i < count; ++i) {
            const Status s = verifier(source, i, final);
            if (s != Status::Pass && s != Status::Fail && s != Status::Blocked)
                throw std::invalid_argument("invalid report status");
            report.push_back(s);
            response += s == Status::Fail ? 6 : 5; // true / false / null (BLOCKED extension).
        }
        if (!spend({0, 0, 0, 0, request.size() + response})) return false;
        if (observed) observed(source, final, report, result.used);
        return true;
    };
    Report initial;
    if (!check(task.initial, false, initial))
        return result;
    // Rechecks apply only after an initial FAIL; every admitted observation stays charged.
    if (confirm && std::find(initial.begin(), initial.end(), Status::Fail) != initial.end()) {
        const Report first = initial;
        if (rule == Confirmation::BudgetSham || rule == Confirmation::DiagnosticSham) {
            if (!sham_size) throw std::invalid_argument("sham size callback required");
            const auto request = request_for(task.initial, false);
            if (!reserve(request.size(), diagnostic_bound) ||
                !spend({1 + q, 0, 1, q, 0})) return result;
            // Only an encoded length crosses this boundary; search keeps the first report.
            const auto response = sham_size(task.initial, rule == Confirmation::DiagnosticSham);
            if (response < 1 + 5*q || response > 1 + 6*q)
                throw std::invalid_argument("invalid Boolean sham response length");
            if (!spend({0, 0, 0, 0, request.size() + response})) return result;
            if (observed) observed(task.initial, false, {}, result.used);
        } else if (rule == Confirmation::BudgetAware) {
            // Probe both admissions on a copy. The incumbent gate can spend the reserved capacity.
            Usage probe = result.used;
            const auto diagnostic_size = request_for(task.initial, false).size();
            const auto final_size = request_for(task.initial, true).size();
            if (charge(probe, cap, {1 + q, 0, 1, q, diagnostic_size}) &&
                diagnostic_bound <= cap.bytes - probe.bytes &&
                charge(probe, cap, {0, 0, 0, 0, 1 + 6*q}) &&
                charge(probe, cap, {1 + final_q, 0, 1, final_q, final_size}) &&
                final_bound <= cap.bytes - probe.bytes &&
                !check(task.initial, false, initial))
                return result;
        } else {
            if (!check(task.initial, false, initial)) return result;
            if (rule != Confirmation::Single) {
                const Report second = initial;
                if (!check(task.initial, false, initial)) return result;
                if (rule == Confirmation::MajorityThree) {
                    for (std::size_t i = 0; i < q; ++i) {
                        const auto passes = (first[i] == Status::Pass) + (second[i] == Status::Pass) +
                                            (initial[i] == Status::Pass);
                        const auto fails = (first[i] == Status::Fail) + (second[i] == Status::Fail) +
                                           (initial[i] == Status::Fail);
                        initial[i] = passes >= 2 ? Status::Pass : fails >= 2 ? Status::Fail : Status::Blocked;
                    }
                }
            }
        }
    }
    std::vector<std::string> rejected;
    std::function<bool(const std::string&, const Report&, unsigned)> visit;
    visit = [&](const std::string& source, const Report& report, unsigned depth) {
        Report final;
        if (ready(report) && std::find(rejected.begin(), rejected.end(), source) == rejected.end()) {
            if (!check(source, true, final))
                return false;
            if (ready(final)) {
                result.source = source;
                return true;
            }
            if (strong) rejected.push_back(source);
        }
        if (result.exhausted || depth == 2)
            return false;
        std::vector<Action> deferred;
        if (supply && depth == 0) {
            Action candidate;
            if (supply(result.used, candidate)) {
                if (candidate.target >= q)
                    throw std::invalid_argument("deferred proposal target out of range");
                deferred.push_back(std::move(candidate));
            }
        }
        const auto& proposals = supply ? deferred : task.proposals;
        for (bool failed_target : {true, false}) {
            for (const auto& a : proposals) {
                if ((report[a.target] == Status::Fail) != failed_target || a.source == source)
                    continue;
                const auto response = quote(a.source);
                const auto request = "{\"proposal\":" + proposal_json(a) + ",\"source\":" + quote(source) + "}";
                // The archive reserves the encoded replacement plus 64 bytes of headroom.
                if (response.size() > unlimited - 64 || !reserve(request.size(), response.size() + 64)) {
                    result.exhausted = true;
                    return false;
                }
                if (!spend({2, 1, 0, 0, request.size() + response.size()}))
                    return false;
                if (applied) applied(source, static_cast<std::size_t>(&a - proposals.data()));
                Report after;
                if (!check(a.source, false, after))
                    return false;
                if (visit(a.source, after, depth + 1))
                    return true;
                if (result.exhausted)
                    return false;
            }
        }
        return false;
    };
    result.published = visit(task.initial, initial, 0);
    return result;
}
