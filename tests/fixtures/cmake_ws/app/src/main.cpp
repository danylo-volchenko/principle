#include "core/config.h"
#include "generated.h"

int main() {
    Config cfg{3, 4.5};
    return core_add(cfg) + gen_value();
}
