// A few worker threads kept for the life of a solver (smoke.cpp, flip.cpp): parallel_for splits
// [0, n) into chunks run on them and on the calling thread.
#pragma once

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <mutex>
#include <thread>
#include <vector>

namespace easy3d {

class Pool {
public:
    Pool() {
        const int count = std::max(0, std::min(15, static_cast<int>(std::thread::hardware_concurrency()) - 1));
        for (int i = 0; i < count; ++i) workers_.emplace_back([this] { run(); });
    }
    ~Pool() {
        {
            std::lock_guard<std::mutex> lock(m_);
            quit_ = true;
        }
        wake_.notify_all();
        for (std::thread& t : workers_) t.join();
    }

    void parallel_for(int n, const std::function<void(int, int)>& fn) {
        if (n <= 0) return;
        if (workers_.empty() || n < 2) {
            fn(0, n);
            return;
        }
        const int parts = std::min(n, static_cast<int>(workers_.size()) + 1);
        {
            std::lock_guard<std::mutex> lock(m_);
            fn_ = &fn;
            n_ = n;
            parts_ = parts;
            next_.store(0);
            pending_ = parts;
            ++generation_;
        }
        wake_.notify_all();
        work();
        std::unique_lock<std::mutex> lock(m_);
        done_.wait(lock, [this] { return pending_ == 0; });
        fn_ = nullptr;
    }

private:
    void work() {
        for (;;) {
            const int p = next_.fetch_add(1);
            if (p >= parts_) return;
            const int a = static_cast<int>(int64_t(n_) * p / parts_), b = static_cast<int>(int64_t(n_) * (p + 1) / parts_);
            (*fn_)(a, b);
            std::lock_guard<std::mutex> lock(m_);
            if (--pending_ == 0) done_.notify_all();
        }
    }
    void run() {
        uint64_t seen = 0;
        for (;;) {
            {
                std::unique_lock<std::mutex> lock(m_);
                wake_.wait(lock, [&] { return quit_ || generation_ != seen; });
                if (quit_) return;
                seen = generation_;
            }
            work();
        }
    }

    std::vector<std::thread> workers_;
    std::mutex m_;
    std::condition_variable wake_, done_;
    const std::function<void(int, int)>* fn_ = nullptr;
    int n_ = 0, parts_ = 0, pending_ = 0;
    std::atomic<int> next_{0};
    uint64_t generation_ = 0;
    bool quit_ = false;
};

}  // namespace easy3d
