#include "core/config.h"
#include "core/ops.h"

#ifdef CORE_HAS_GENERATED
#include "generated.h"
#endif

static int helper(int x) { return x + 1; }

int core_add(const Config &cfg) {
    int scaled = core_scale<int>(cfg.a);
    return helper(cfg.a) + scaled + static_cast<int>(cfg.b);
}

#ifdef CORE_HAS_GENERATED
int core_generated_bridge(const Config &cfg) {
    return core_add(cfg) + gen_value();
}
#endif
