#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <numeric>
#include <set>
#include <stdexcept>
#include <vector>

// The unchanged vendor implementation declares a global Result that conflicts
// with TemporalConfirm. Preload its standard headers before giving it internal linkage.
namespace {
#include "vendor/prefix/frozen_models.hpp"
}
