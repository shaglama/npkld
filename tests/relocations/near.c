/* Code that refers to things in tables, by distance, through the GOT and through the thread pointer. */
#include "parts.h"
#include <string.h>

/* Something in front of rare.s's part of this section, so that that doesn't start at 0. */
__asm__(".pushsection .debug_rare, \"\", @progbits\n.quad 0\n.popsection");

/* In position-independent code, Clang makes a table of this that has the distances to the strings. */
const char *day(int number) {
    switch (number) {
    case 0: return "Monday";
    case 1: return "Tuesday";
    case 2: return "Wednesday";
    case 3: return "Thursday";
    case 4: return "Friday";
    case 5: return "Saturday";
    case 6: return "Sunday";
    default: return "day";
    }
}

/* And of this one the distances to pieces of code. */
int calculate(int what, int a, int b) {
    switch (what) {
    case 0: return a + b + common_number;
    case 1: return a * b - numbers[2];
    case 2: return b ? a / b : hidden_number;
    case 3: return (int)strlen(day(a)) + b;
    case 4: return hidden_function(a) ^ b;
    case 5: return another_name(a) - b;
    case 6: return chosen(a) + chosen(b);
    case 7: return numbers[a % 10] + numbers[b % 10];
    default: return -1;
    }
}

int walk(const char *path) {
    static const void *const labels[] = {&&up, &&down, &&twice, &&stop};
    int height = 0;
    goto *labels[*path++ - 'a'];
up:
    height++;
    goto *labels[*path++ - 'a'];
down:
    height--;
    goto *labels[*path++ - 'a'];
twice:
    height *= 2;
    goto *labels[*path++ - 'a'];
stop:
    return height;
}

const char *const names[] = {"zero", "one", "two", "three", "zero", "wo" /* a part of another one */, ""};

typedef float Four __attribute__((vector_size(16)));

double scale(double x) {
    Four v = (Four){(float)x, 1, 2, 3} * (Four){1.5f, 2.5f, 3.5f, 4.5f};
    return x * 1.25 + 3.75 + v[0] + v[3];
}

__attribute__((section("entries"), used)) static const int first_entry = 1, second_entry = 2, third_entry = 3;
extern const int __start_entries[] HIDDEN, __stop_entries[] HIDDEN;

int count_entries(void) {
    int sum = 0;
    for (const int *e = __start_entries; e < __stop_entries; e++) sum += *e;
    return sum * 100 + (int)(__stop_entries - __start_entries);
}

static __thread int mine = 3;
static __thread char room[500];
__thread int ours = 4;

int thread_locals(int add) {
    mine += add;
    ours += add;
    theirs += add;
    nobody_elses += add;
    room[sizeof room - 1] = (char)mine;
    int *place = &nobody_elses;
    return mine + ours * 10 + theirs * 100 + *place * 1000 + room[499] * 10000;
}

/* The loader asks choose() which function to take. Nothing may instrument that. */
#define PLAIN __attribute__((no_instrument_function, no_sanitize("address", "undefined"), no_stack_protector))
PLAIN static int triple(int x) { return 3 * x; }
HIDDEN PLAIN int (*choose(void))(int) { return triple; }
int chosen(int x) __attribute__((ifunc("choose")));

/* Nobody calls this. Debug information that describes it leads nowhere with --gc-sections. */
int idle(const int *numbers, int count) {
    int sum = 0;
    for (int i = 0; i < count; i++) {
        int half = numbers[i] / 2, rest = numbers[i] - 2 * half;
        sum += calculate(rest, half, sum);
    }
    return sum;
}

/* Addresses in comparisons and sums, which position-independent code takes from the GOT. */
int compare(const int *a, const int *b) {
    return (a == numbers) + 2 * (b == &common_number) + 4 * (b - numbers == 3);
}
