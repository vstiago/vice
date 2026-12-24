#include <stddef.h>
static int sq(int x) { return x * x; }
float sum(const float *v, size_t n) {
    float s = 0.0f;
    for (size_t i = 0; i < n; i++) s += v[i];
    return s;
}
int use(int *a, int n) { int t = 0; for (int i = 0; i < n; i++) t += sq(a[i]); return t; }
