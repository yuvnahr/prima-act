#include "boundary.hpp"
#include "vendor/temporal/controller.hpp"

int prima_confirm(PrimaBytes initial, PrimaBytes setup, const PrimaProposal* proposals,
                  size_t nproposals, const PrimaBytes* tests, size_t ntests,
                  const PrimaBytes* finals, size_t nfinals, PrimaUsage caps,
                  int recheck, PrimaVerifier verifier, PrimaConfirmation* out) {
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
        const auto result = temporal_confirm(task, [&](const std::string& candidate, size_t test, bool final) {
            const auto status = verifier({candidate.data(), candidate.size()}, test, final);
            expect(status >= 0 && status <= 2, "verifier callback returned invalid status");
            return static_cast<Status>(status);
        }, {caps.work, caps.applications, caps.verifications, caps.primitives, caps.bytes},
        recheck != 0);
        size_t selected = 0;
        if (result.source != task.initial) {
            const auto found = std::find_if(task.proposals.begin(), task.proposals.end(),
                [&](const Action& proposal) { return proposal.source == result.source; });
            expect(found != task.proposals.end(), "controller returned an unknown candidate");
            selected = 1 + static_cast<size_t>(found - task.proposals.begin());
        }
        const auto& used = result.used;
        *out = {result.published, result.exhausted, selected,
                {used.work, used.applications, used.verifications, used.primitives, used.bytes}, {}};
        std::snprintf(out->reason, sizeof out->reason, "%s", result.exhaustion_reason.c_str());
    });
}
