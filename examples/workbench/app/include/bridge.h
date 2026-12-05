#pragma once

#include <string>

// ABI-sensitive record: the PoC fingerprints its layout.
struct DemoConfig {
    int workers;
    double timeout_seconds;
    unsigned flags;
};

std::string demo_describe(const DemoConfig& cfg);
