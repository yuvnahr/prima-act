#include "boundary.hpp"
#include "vendor/temporal/controller.hpp"

int prima_confirm(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                  size_t nproposals, const PrimaBytes* tests, size_t ntests,
                  const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                  int recheck, PrimaVerifier verifier, PrimaConfirmation* out) {
    return prima_confirm_trace(initial, setup, proposals, nproposals, tests, ntests, finals, nfinals,
                               caps, recheck, verifier, nullptr, out);
}

static int confirm(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                   size_t nproposals, const PrimaBytes* tests, size_t ntests,
                   const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                   int recheck, PrimaVerifier verifier, PrimaApplication applied,
                   PrimaSupply supply, PrimaConfirmation* out) {
    return boundary([&] {
        expect(verifier && out && tests && finals && ntests && nfinals &&
               ntests <= PRIMA_SUITE_CAP && nfinals <= PRIMA_SUITE_CAP &&
               nproposals <= PRIMA_SUITE_CAP && (!nproposals || proposals),
               "invalid TemporalConfirm arguments");
        Task task;
        task.initial = owned(initial);
        task.setup = owned(setup, 128 * 1024);
        for (size_t i = 0; i < nproposals; ++i)
            task.proposals.push_back({owned(proposals[i].name), proposals[i].target,
                                      owned(proposals[i].candidate)});
        for (size_t i = 0; i < ntests; ++i) task.tests.push_back(owned(tests[i]));
        for (size_t i = 0; i < nfinals; ++i) task.final_tests.push_back(owned(finals[i]));
        std::string deferred;
        auto index_of = [&](const std::string& source) -> size_t {
            if (source == task.initial) return 0;
            if (supply && source == deferred) return 1;
            const auto found = std::find_if(task.proposals.begin(), task.proposals.end(),
                [&](const Action& proposal) { return proposal.source == source; });
            expect(found != task.proposals.end(), "controller returned an unknown candidate");
            return 1 + static_cast<size_t>(found - task.proposals.begin());
        };
        LazyProposal get_proposal;
        if (supply) get_proposal = [&](const Usage& spent, Action& action) {
            PrimaBytes candidate{};
            const int state = supply({spent.work, spent.applications, spent.verifications, spent.primitives,
                                      spent.bytes}, &candidate);
            expect(state == 0 || state == 1, "proposal callback failed");
            if (!state) return false;
            deferred = owned(candidate);
            action = {"reader-1", 0, deferred};
            return true;
        };
        const auto result = temporal_confirm(task, [&](const std::string& candidate, size_t test, bool final) {
            const auto status = verifier({candidate.data(), candidate.size()}, test, final);
            expect(status >= 0 && status <= 2, "verifier callback returned invalid status");
            return static_cast<Status>(status);
        }, {caps.work, caps.applications, caps.verifications, caps.primitives, caps.bytes},
        recheck != 0, Confirmation::Single, {}, {}, [&](const std::string& parent, size_t proposal) {
            if (applied) expect(applied(index_of(parent), proposal + 1) == 0, "application callback failed");
        }, get_proposal);
        const auto& used = result.used;
        *out = {result.published, result.exhausted, index_of(result.source),
                {used.work, used.applications, used.verifications, used.primitives, used.bytes}, {}};
        std::snprintf(out->reason, sizeof out->reason, "%s", result.exhaustion_reason.c_str());
    });
}

int prima_confirm_trace(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                        size_t nproposals, const PrimaBytes* tests, size_t ntests,
                        const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                        int recheck, PrimaVerifier verifier, PrimaApplication applied,
                        PrimaConfirmation* out) {
    return confirm(initial, setup, proposals, nproposals, tests, ntests, finals, nfinals,
                   caps, recheck, verifier, applied, nullptr, out);
}

int prima_confirm_lazy_v2(PrimaBytes initial, PrimaBytes setup, const PrimaBytes* tests, size_t ntests,
                           const PrimaBytes* finals, size_t nfinals, PrimaUsage caps, int recheck,
                           PrimaVerifier verifier, PrimaApplication applied, PrimaSupply supply,
                           PrimaConfirmation* out) {
    return confirm(initial, setup, nullptr, 0, tests, ntests, finals, nfinals,
                   caps, recheck, verifier, applied, supply, out);
}
