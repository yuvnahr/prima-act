#include <frozen_models.hpp>
#include <iostream>

template<class T>
T read() {
    T value{};
    if (!(std::cin >> value)) throw std::runtime_error("missing parity input");
    return value;
}

int main() {
    try {
        const auto models = frozen_models();
        for (const auto& model : models[0]) {
            require(model.kind == ModelKind::Boost && model.dimensions == read<int>() &&
                    model.bias == read<double>() && model.trees.size() == read<size_t>(),
                    "offline model header differs from serving family 0");
            for (const auto& tree : model.trees) {
                require(tree.size() == read<size_t>(), "offline model tree size differs");
                for (const auto& node : tree) {
                    require(node.feature == read<int>() && node.split == read<double>() &&
                            node.value == read<double>() && node.left == read<int>() &&
                            node.right == read<int>() && node.leaf == read<bool>(),
                            "offline model node differs from serving header");
                }
            }
        }
        const int cases = read<int>();
        for (int i = 0; i < cases; ++i) {
            Dense dense{}, logits{};
            CorpusIds ids{};
            for (double& value : dense) value = read<double>();
            for (double& value : logits) value = read<double>();
            std::iota(ids.begin(), ids.end(), 1);
            for (int stage = 0; stage < 2; ++stage) {
                const auto x = features(dense, Vector(logits.begin(), logits.begin() + depths[stage]));
                for (double value : x) {
                    const auto expected = read<double>();
                    require(std::abs(value - expected) <= 2e-13 * std::max(1.0, std::abs(expected)),
                            "offline feature order or value differs");
                }
                require(std::abs(predict(models[0][stage], x) - read<double>()) <= 2e-13,
                        "offline frozen probability differs");
            }
            const auto threshold = read<double>();
            const auto cap = read<int>();
            int scored = 0;
            const auto result = run(dense, ids, models, {0, threshold}, cap, [&](int start, int count) {
                require(start == scored && count == (start == 96 ? 4 : 32), "unexpected physical suffix");
                scored += count;
                return Vector(logits.begin() + start, logits.begin() + scored);
            });
            require(result.target == read<int>() && scored == read<int>() &&
                    result.incomplete == read<bool>(), "offline policy exit differs");
        }
        Models constant;
        constant[0][0].bias = constant[0][1].bias = .30;
        const auto scorer = [](int, int count) { return Vector(count); };
        CorpusIds ids{};
        std::iota(ids.begin(), ids.end(), 1);
        require(run(Dense{}, ids, constant, {0, .30}, 100, scorer).target == 32,
                "threshold equality must stop at 32");
        constant[0][0].bias = std::nextafter(.30, 1.);
        require(run(Dense{}, ids, constant, {0, .30}, 100, scorer).target == 64,
                "strictly above threshold continues, equality at 64 stops");
        Model stump;
        stump.kind = ModelKind::Boost;
        stump.trees = {{{0, .32, 0., 1, 2, false}, {0, 0., 0., 0, 0, true}, {0, 0., 1., 0, 0, true}}};
        Features x{};
        x[0] = .32;
        require(predict(stump, x) == .5, "split equality must go left");
        x[0] = std::nextafter(x[0], 1.);
        require(predict(stump, x) > .5, "strictly above the split must go right");
        std::cout << "Matched both BOOST model stages, " << cases << " policy vectors and split/stop boundaries.\n";
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
