#include "abi/config.h"

int config_area(const Config &cfg) {
    return cfg.a + cfg.b + static_cast<int>(cfg.c);
}
