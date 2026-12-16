void copy_bytes(void *dst, const void *src, unsigned long n) {
    __asm__ volatile("rep; movsb" : "+D"(dst), "+S"(src), "+c"(n) : : "memory");
}

int compare_and_swap(int *p, int expected, int desired) {
    int prev;
    __asm__ volatile("lock; cmpxchgl %2, %1"
                     : "=a"(prev), "+m"(*p)
                     : "r"(desired), "0"(expected)
                     : "memory");
    return prev;
}
