#ifndef CORE_OPS_H
#define CORE_OPS_H

#include "core/config.h"

#define CORE_ACCESSOR(TYPE, FIELD) \
    inline TYPE config_get_##FIELD(const Config &c) { return static_cast<TYPE>(c.FIELD); }

CORE_ACCESSOR(int, a)
CORE_ACCESSOR(double, b)

template <typename T>
T core_scale(T value) {
    return value * static_cast<T>(2);
}

#endif
