#ifndef CORE_CONFIG_H
#define CORE_CONFIG_H

struct Config {
    int a;
    double b;
};

int core_add(const Config &cfg);

#endif
