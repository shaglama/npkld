/* What the four files of this program know of each other. tests/relocations.py compiles them in many ways. */
#ifdef __cplusplus
extern "C" {
#endif

#define HIDDEN __attribute__((visibility("hidden")))
#define PUBLIC __attribute__((visibility("default")))

/* near.c */
PUBLIC const char *day(int number);
PUBLIC int calculate(int what, int a, int b);
PUBLIC int walk(const char *path);
PUBLIC double scale(double x);
PUBLIC int count_entries(void);
PUBLIC int thread_locals(int add);
PUBLIC int chosen(int x);
PUBLIC int compare(const int *a, const int *b);
PUBLIC int idle(const int *numbers, int count);
extern PUBLIC const char *const names[];
extern PUBLIC __thread int ours;
extern int common_number;

/* far.c */
typedef struct Station { const char *name; const struct Station *next; int (*visit)(int); const int *inside; } Station;
extern PUBLIC const Station ring[];
extern PUBLIC int numbers[];
extern PUBLIC __thread int theirs;
extern HIDDEN __thread int nobody_elses;
extern HIDDEN int hidden_number;
HIDDEN int hidden_function(int x);
PUBLIC int another_name(int x);
PUBLIC int round_trip(int steps);
PUBLIC int in_the_distance(int at);
extern int absent(void) __attribute__((weak));
PUBLIC int is_absent(void);

/* shapes.cc */
PUBLIC int shapes(void);

#ifdef __cplusplus
}
#endif
