/* Data that refers to other data and to code. */
#include "parts.h"

int common_number;
int numbers[10] = {0, 1, 4, 9, 16, 25, 36, 49, 64, 81};
int hidden_number = 77;
__thread int theirs = 5;
__thread int nobody_elses;

int hidden_function(int x) { return x * 7; }
static int own_function(int x) { return x + numbers[x % 10]; }
int another_name(int x) __attribute__((alias("own_function")));

const Station ring[] = {
    {"Harbour", &ring[1], own_function, &numbers[3]},
    {"Market", &ring[2], hidden_function, &numbers[9]},
    {"three", &ring[0], chosen, &hidden_number},
};

int round_trip(int steps) {
    const Station *at = &ring[0];
    int sum = 0;
    for (; steps; steps--, at = at->next) sum += at->visit(steps) + *at->inside + at->name[0];
    return sum;
}

/* More than what the medium code model leaves among the near data. */
static int distant[50000];
static const int distant_constants[20000] = {[19999] = 6};

int in_the_distance(int at) {
    distant[at] = at;
    return distant[at] + distant[at / 2] + distant_constants[19999] + distant_constants[at % 5];
}

int is_absent(void) { return absent ? absent() : 1; }

static int began;
__attribute__((constructor(200))) static void begin_first(void) { began = 20; }
__attribute__((constructor)) static void begin(void) { common_number = began + 1; }
