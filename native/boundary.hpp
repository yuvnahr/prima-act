#pragma once
#include "bridge.h"
#include <cstdio>
#include <stdexcept>
#include <string>

inline thread_local char last_error[256];

template<class F> int boundary(F action) noexcept {
    try {
        last_error[0] = '\0';
        action();
        return 0;
    } catch (const std::exception& e) {
        std::snprintf(last_error, sizeof last_error, "%s", e.what());
    } catch (...) {
        std::snprintf(last_error, sizeof last_error, "unknown native exception");
    }
    return -1;
}

inline void expect(bool condition, const char* message) {
    if (!condition) throw std::invalid_argument(message);
}

inline std::string owned(PrimaBytes bytes, size_t cap = PRIMA_WIRE_CAP) {
    expect(bytes.data && bytes.size && bytes.size <= cap, "invalid byte view");
    return {bytes.data, bytes.size};
}
