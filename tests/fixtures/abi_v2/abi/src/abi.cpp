#include "abi/config.h"

int config_area(const Config &cfg) {
    return cfg.a + cfg.c + static_cast<int>(cfg.b);
}
