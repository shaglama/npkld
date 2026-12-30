// Print what the other files work out.
#include "parts.h"
#include <iostream>

int main() {
    for (int i = 0; i < 8; i++) std::cout << day(i) << ' ' << calculate(i, 6, 3) << ", ";
    std::cout << '\n' << walk("aaacabd") << ' ' << scale(2) << ' ' << count_entries() << ' ' << thread_locals(2) << ' ' << ours << '\n';
    for (int i = 0; i < 7; i++) std::cout << names[i] << '/';
    std::cout << '\n' << round_trip(5) << ' ' << in_the_distance(40000) << ' ' << is_absent() << ' ' << chosen(5) << ' ' << shapes() << ' '
              << compare(numbers, numbers + 3) << compare(&common_number, &common_number) << std::endl;
    return 0;
}
