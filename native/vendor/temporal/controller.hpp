#pragma once
#include <algorithm>
#include <cstdint>
#include <functional>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

enum class Status { Pass, Fail, Blocked };
using Report = std::vector<Status>;
enum class Confirmation { Single, TwoExtra, MajorityThree, BudgetSham, DiagnosticSham, BudgetAware };
using Verifier = std::function<Status(const std::string&, std::size_t, bool)>; // source, test, final channel.
constexpr std::uint64_t unlimited = std::numeric_limits<std::uint64_t>::max();

struct Action { std::string name; std::size_t target; std::string source; };
struct Task {
    std::string initial;
    std::vector<Action> proposals; // Caller supplies schedule order.
    std::vector<std::string> tests; // Each is a canonical UTF-8 JSON test record.
    std::string setup; // Canonical JSON of the full public task, including initial.
    std::vector<std::string> final_tests = {}; // Empty selects the legacy public gate.
};
struct Limits {
    std::uint64_t work = unlimited, applications = unlimited, verifications = unlimited;
    std::uint64_t primitives = unlimited, bytes = unlimited;
};
struct Usage {
    std::uint64_t work = 0, applications = 0, verifications = 0, primitives = 0, bytes = 0;
};
struct Result {
    std::string source;
    bool published = false, exhausted = false;
    Usage used;
    std::string exhaustion_reason = "";
};

bool charge(Usage&, const Limits&, const Usage&);
std::string quote(const std::string&);
std::string proposal_json(const Action&);
bool ready(const Report&);
using Observer = std::function<void(const std::string&, bool, const Report&, const Usage&)>;
using ShamSize = std::function<std::uint64_t(const std::string&, bool)>;
using ApplicationObserver = std::function<void(const std::string&, std::size_t)>;
using LazyProposal = std::function<bool(const Usage&, Action&)>;
Result temporal_confirm(const Task&, const Verifier&, const Limits& = {}, bool confirm = true,
                        Confirmation = Confirmation::Single, const Observer& = {}, const ShamSize& = {},
                        const ApplicationObserver& = {}, const LazyProposal& = {});
