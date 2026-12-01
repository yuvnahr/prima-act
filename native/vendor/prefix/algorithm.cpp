#ifndef PREFIXRISK_IMPLEMENTATION
#define PREFIXRISK_IMPLEMENTATION
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <numeric>
#include <set>
#include <stdexcept>
#include <vector>

using Vector = std::vector<double>;
using Dense = std::array<double, 100>;
using Features = std::array<double, 13>;
using CorpusIds = std::array<int, 100>;
constexpr std::array<int, 3> depths{32, 64, 100};
constexpr std::array<double, 16> thresholds{
    0, .002, .005, .01, .015, .02, .03, .04, .06, .08, .10, .15, .20, .30, .5, 1};
constexpr double tolerance = 1e-12;

void require(bool condition, const char* message) {
    if (!condition) throw std::invalid_argument(message);
}
void validate(const Dense& dense) {
    for (double score : dense) require(std::isfinite(score), "nonfinite dense score");
    require(std::is_sorted(dense.rbegin(), dense.rend()), "dense order must be descending");
}
// Feature ties retain acquisition position, independently of output corpus-ID ties.
std::vector<int> rank(const Vector& scores) {
    for (double score : scores) require(std::isfinite(score), "nonfinite paid score");
    std::vector<int> order(scores.size());
    std::iota(order.begin(), order.end(), 0);
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return scores[a] > scores[b]; });
    return order;
}
// NumPy's eight-lane pairwise reduction for these <=100-element feature arrays.
// Its rounding matters when an archived tree split equals a training feature.
double feature_sum(const Vector& values) {
    require(values.size() >= 8 && values.size() <= 100, "invalid feature reduction size");
    std::array<double, 8> sums{};
    std::copy_n(values.begin(), 8, sums.begin());
    size_t i = 8;
    for (; i + 8 <= values.size(); i += 8)
        for (int j = 0; j < 8; ++j) sums[j] += values[i + j];
    double sum = ((sums[0] + sums[1]) + (sums[2] + sums[3])) +
                 ((sums[4] + sums[5]) + (sums[6] + sums[7]));
    for (; i < values.size(); ++i) sum += values[i];
    return sum;
}
Features features(const Dense& dense, const Vector& paid) {
    validate(dense);
    int n = static_cast<int>(paid.size());
    require(n == 32 || n == 64, "features require a 32 or 64 paid prefix");
    auto order = rank(paid);
    auto old = rank(Vector(paid.begin(), paid.begin() + n / 2));
    double mean = feature_sum(paid) / n;
    Vector squared;
    for (double v : paid) squared.push_back((v - mean) * (v - mean));
    double variance = feature_sum(squared) / n;
    Vector probabilities, terms;
    for (double v : dense) probabilities.push_back(std::exp(v - dense[0]));
    double sum = feature_sum(probabilities);
    for (double p : probabilities) {
        p /= sum;
        terms.push_back(p > 0 ? p * std::log(p) : 0);
    }
    double entropy = -feature_sum(terms);
    int tail = 0, overlap = 0;
    for (int i = 0; i < 10; ++i) {
        tail += order[i] >= n / 2;
        overlap += std::find(old.begin(), old.begin() + 10, order[i]) != old.begin() + 10;
    }
    Features x{n / 100., dense[0] - dense[9], dense[9] - dense[n - 1],
        dense[n - 1] - dense[99], entropy, paid[order[0]], paid[order[9]],
        paid[order[9]] - paid[order[10]], mean, std::sqrt(variance),
        *std::max_element(paid.begin() + n / 2, paid.end()) - paid[order[9]],
        tail / 10., overlap / 10.};
    for (double v : x) require(std::isfinite(v), "feature arithmetic overflow");
    return x;
}
double sigmoid(double v) {
    if (v >= 0) return 1 / (1 + std::exp(-v));
    double e = std::exp(v);
    return e / (1 + e);
}
enum class ModelKind { Constant, Logistic, Boost };
struct Node { int feature; double split, value; int left, right; bool leaf; };
struct Model {
    ModelKind kind = ModelKind::Constant;
    int dimensions = 13;
    double bias = 0; // constant probability, logistic intercept, or boosting baseline
    Features mean{}, scale{}, weight{};
    std::vector<std::vector<Node>> trees;
};
using Models = std::array<std::array<Model, 2>, 3>; // BOOST, LOGISTIC, RETRIEVAL
// Offline exports contain sklearn's already-shrunk leaf values and numeric splits.
double predict(const Model& model, const Features& x) {
    require(model.dimensions == 5 || model.dimensions == 13, "invalid model dimensions");
    for (double v : x) require(std::isfinite(v), "nonfinite feature");
    require(std::isfinite(model.bias), "nonfinite model bias");
    if (model.kind == ModelKind::Constant) {
        require(model.bias >= 0 && model.bias <= 1, "invalid constant probability");
        return model.bias;
    }
    double value = model.bias;
    if (model.kind == ModelKind::Logistic) {
        for (int j = 0; j < model.dimensions; ++j) {
            require(std::isfinite(model.scale[j]) && model.scale[j] > 0, "invalid model scale");
            value += model.weight[j] * ((x[j] - model.mean[j]) / model.scale[j]);
        }
    } else {
        require(model.kind == ModelKind::Boost, "invalid model kind");
        for (const auto& tree : model.trees) {
            int index = 0;
            bool leaf = false;
            for (size_t step = 0; step < tree.size(); ++step) {
                require(index >= 0 && index < static_cast<int>(tree.size()), "invalid tree child");
                const auto& node = tree[index];
                if (node.leaf) { value += node.value; leaf = true; break; }
                require(node.feature >= 0 && node.feature < model.dimensions && std::isfinite(node.split), "invalid tree split");
                index = x[node.feature] <= node.split ? node.left : node.right;
            }
            require(leaf, "empty or cyclic tree");
        }
    }
    require(std::isfinite(value), "nonfinite model prediction");
    return sigmoid(value);
}
struct Policy { int family = 0; double threshold = -1; }; // -1: this family's full100 fallback
struct Result {
    Vector paid;
    std::vector<int> top10; // corpus row IDs, not candidate positions
    int target = 32;
    bool incomplete = true; // budget stopped execution before a policy exit
    bool pool_complete = false; // only true after all 100 pairs
};
// scorer(begin,count) receives canonical suffixes; it alone can obtain new logits.
template<class Scorer>
Result run(const Dense& dense, const CorpusIds& ids, const Models& models,
           Policy policy, int max_pairs, Scorer scorer) {
    validate(dense);
    require(std::set<int>(ids.begin(), ids.end()).size() == 100, "duplicate corpus IDs");
    for (int id : ids) require(id >= 0, "negative corpus ID");
    require(max_pairs >= 0, "negative pair budget");
    require(policy.family >= 0 && policy.family < 3, "invalid model family");
    require(policy.threshold == -1 || std::find(thresholds.begin(), thresholds.end(), policy.threshold) != thresholds.end(),
            "threshold outside frozen grid");
    Result result;
    int remaining = max_pairs;
    for (int stage = 0; stage < 3; ++stage) {
        result.target = depths[stage];
        while (result.paid.size() < static_cast<size_t>(result.target)) {
            int begin = static_cast<int>(result.paid.size());
            int count = std::min(32, result.target - begin);
            if (remaining < count) break;
            Vector suffix = scorer(begin, count);
            require(suffix.size() == static_cast<size_t>(count), "wrong scorer batch size");
            for (double v : suffix) require(std::isfinite(v), "nonfinite scorer output");
            result.paid.insert(result.paid.end(), suffix.begin(), suffix.end());
            remaining -= count;
        }
        if (result.paid.size() < static_cast<size_t>(result.target)) break;
        if (stage == 2 || (policy.threshold >= 0 &&
            predict(models[policy.family][stage], features(dense, result.paid)) <= policy.threshold)) {
            result.incomplete = false;
            break;
        }
    }
    std::vector<int> order(result.paid.size());
    std::iota(order.begin(), order.end(), 0);
    std::sort(order.begin(), order.end(), [&](int a, int b) {
        return result.paid[a] != result.paid[b] ? result.paid[a] > result.paid[b] : ids[a] < ids[b];
    });
    for (size_t j = 0; j < std::min<size_t>(10, order.size()); ++j) result.top10.push_back(ids[order[j]]);
    result.pool_complete = result.paid.size() == 100;
    return result;
}
// Offline calibration below: no labels or future scores are inputs to run().
struct Metrics { double recall, ndcg; };
bool harmed(Metrics prefix, Metrics full) {
    return prefix.recall < full.recall - tolerance || prefix.ndcg < full.ndcg - tolerance;
}
// Invert the binomial CDF in log space; conservatively round upward.
double upper_bound(int errors, int n, double alpha = .05 / 48) {
    require(n > 0 && errors >= 0 && errors <= n, "invalid binomial counts");
    require(std::isfinite(alpha) && alpha > 0 && alpha < 1, "invalid alpha");
    if (errors == n) return 1;
    if (errors == 0) return std::nextafter(-std::expm1(std::log(alpha) / n), 1.);
    long double low = 0, high = 1, target = std::log(static_cast<long double>(alpha));
    for (int step = 0; step < 80; ++step) {
        long double p = (low + high) / 2;
        long double term = n * std::log1p(-p), sum = term;
        for (int j = 0; j < errors; ++j) {
            term += std::log(static_cast<long double>(n - j) / (j + 1)) + std::log(p) - std::log1p(-p);
            long double largest = std::max(sum, term);
            sum = largest + std::log1p(std::exp(std::min(sum, term) - largest));
        }
        if (sum > target) low = p;
        else high = p;
    }
    return std::nextafter(static_cast<double>(high), 1.);
}
struct CalibrationCase {
    int component;
    std::array<std::array<double, 2>, 3> risk;
    std::array<bool, 2> harm;
};
struct CalibrationRow {
    Policy policy;
    int errors = 0;
    size_t pairs = 0;
    double upper = 0;
    std::array<int, 3> counts{};
    bool admitted = false;
};
struct Calibration {
    std::array<Policy, 3> selected{{{0, -1}, {1, -1}, {2, -1}}};
    std::vector<CalibrationRow> rows;
};
// Split component IDs must come from grouped preparation, not invented per-row IDs.
Calibration calibrate(const std::vector<CalibrationCase>& cases, const std::set<int>& fitting,
                      const std::set<int>& testing) {
    require(!cases.empty() && cases.size() <= static_cast<size_t>(std::numeric_limits<int>::max()), "invalid calibration size");
    for (int id : testing) require(!fitting.count(id), "fitting/test overlap");
    std::set<int> components;
    for (const auto& q : cases) {
        require(components.insert(q.component).second && !fitting.count(q.component) && !testing.count(q.component),
                "calibration component overlap");
        for (const auto& family : q.risk)
            for (double p : family) require(std::isfinite(p) && p >= 0 && p <= 1, "invalid calibration probability");
    }
    Calibration result;
    for (int family = 0; family < 3; ++family) {
        size_t best_pairs = cases.size() * 100;
        for (double threshold : thresholds) {
            CalibrationRow row{{family, threshold}};
            for (const auto& q : cases) {
                int stage = q.risk[family][0] <= threshold ? 0 : q.risk[family][1] <= threshold ? 1 : 2;
                row.pairs += depths[stage];
                ++row.counts[stage];
                if (stage < 2) row.errors += q.harm[stage];
            }
            row.upper = upper_bound(row.errors, static_cast<int>(cases.size()));
            row.admitted = row.upper <= .01;
            result.rows.push_back(row);
            if (row.admitted && (result.selected[family].threshold < 0 || row.pairs < best_pairs)) {
                result.selected[family] = row.policy;
                best_pairs = row.pairs;
            }
        }
    }
    return result;
}
#endif
