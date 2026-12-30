// What C++ adds: virtual tables, exceptions, templates, and thread-locals with constructors.
#include "parts.h"
#include <functional>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
struct Shape {
    virtual ~Shape() = default;
    virtual int area() const = 0;
    virtual std::string name() const { return "shape"; }
};
struct Wide : virtual Shape {
    int width = 3;
    int area() const override { return width; }
};
struct High : virtual Shape {
    int height = 4;
    int area() const override { return height; }
};
struct Box : Wide, High {
    int area() const override { return width * height; }
    std::string name() const override { return "box of " + std::to_string(area()); }
};
struct TooLarge : std::runtime_error {
    using std::runtime_error::runtime_error;
};
thread_local std::vector<std::string> seen = {"start"};
} // namespace

template <int N> struct Counter {
    static int &count() {
        static int value = shapes_begin();
        return value;
    }
    static int shapes_begin() { return N; }
};

inline int remembered = Counter<5>::count() + 1;

static int measure(const Shape &shape, int limit) {
    seen.push_back(shape.name());
    if (shape.area() > limit) throw TooLarge(shape.name());
    if (auto *high = dynamic_cast<const High *>(&shape)) return high->height;
    return 0;
}

int shapes(void) {
    std::vector<std::unique_ptr<Shape>> all;
    all.push_back(std::make_unique<Wide>());
    all.push_back(std::make_unique<High>());
    all.push_back(std::make_unique<Box>());
    std::map<std::string, std::function<int(int)>> found;
    int sum = remembered + Counter<7>::count()++;
    for (int limit : {20, 5}) {
        try {
            for (auto &shape : all) sum += measure(*shape, limit);
        } catch (const TooLarge &error) {
            found[error.what()] = [sum](int x) { return sum * x + theirs; };
        }
    }
    int elsewhere = 0;
    std::thread([&] { elsewhere = (int)seen.size() * 1000 + thread_locals(1); }).join();
    return found.at("box of 12")(2) * 100 + (int)seen.size() * 10 + elsewhere % 7;
}
