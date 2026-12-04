#pragma once

inline int helper_scale(int v) {
    int acc = 0;
    for (int i = 0; i < v; ++i) {
        acc += (i * 3) + 1;
    }
    return acc;
}
