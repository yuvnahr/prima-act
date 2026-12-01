#include "boundary.hpp"
#include "vendor/prefix/frozen_models.hpp"

int prima_prefix(const double* dense, const int* ids, double threshold,
                 int max_pairs, PrimaScorer scorer, PrimaPrefix* out) {
    return boundary([&] {
        expect(dense && ids && scorer && out, "missing PrefixRisk argument");
        Dense scores{};
        CorpusIds corpus{};
        std::copy_n(dense, scores.size(), scores.begin());
        std::copy_n(ids, corpus.size(), corpus.begin());
        static const Models models = frozen_models();
        const auto result = run(scores, corpus, models, {0, threshold}, max_pairs,
            [&](int begin, int count) {
                Vector batch(count);
                expect(scorer(begin, count, batch.data()) == 0, "scorer callback failed");
                return batch;
            });
        *out = {static_cast<int>(result.paid.size()), result.target, result.incomplete,
                result.pool_complete, static_cast<int>(result.top10.size()), {}};
        std::copy(result.top10.begin(), result.top10.end(), out->ids);
    });
}
