// Humans (src/easy3d/core/humanoid.py, sim/crowd.py): linear blend skinning of the mannequin and
// the crowd solver's avoidance.
#pragma once

#include <array>
#include <vector>

namespace easy3d {

// Linear blend skinning. rest: xyz per vertex; bones / weights: `influences` per vertex; mats: a
// row-major 3x4 matrix (rotation | translation) per bone. Returns the posed xyz per vertex.
std::vector<double> skin_lbs(const std::vector<double>& rest, const std::vector<int>& bones,
                             const std::vector<double>& weights, int influences, const std::vector<double>& mats);

// Joint correctives after skinning: a vertex blended between bones a and b (amount = how much of
// the blend it sits in, 0..1) moves away from the joint's axis by 1 / cos(bend / 2), undoing the
// way linear blending pinches a bent elbow or knee. Per vertex: pair (a, b; -1 = none), amount,
// rest pivot xyz, the bone whose transform moves the pivot, and the rest limb axis xyz.
struct Correctives {
    std::vector<int> pair;
    std::vector<double> amount;
    std::vector<double> pivot;
    std::vector<int> pivot_bone;
    std::vector<double> axis;
};
void preserve_volume(std::vector<double>& posed, const Correctives& c, const std::vector<double>& mats, double strength);

// Crowd avoidance on the ground plane (sim/crowd.py): optimal reciprocal collision avoidance.
// Every step each agent picks the velocity closest to its preferred one that keeps it from
// touching its neighbours within `time_horizon` seconds (each taking half the effort) and from
// static obstacles (polygons) within `obstacle_horizon`, never faster than its max speed.
class Crowd {
public:
    double time_horizon = 2.0;       // s ahead agents look for each other
    double obstacle_horizon = 1.0;   // s ahead they look for walls
    double neighbor_dist = 4.0;      // m: agents farther apart ignore each other
    int max_neighbors = 12;
    double keep_right = 1.2;         // rad agents lean right when blocked (breaks symmetric jams)

    int add_agent(double x, double y, double radius, double max_speed);
    int agent_count() const { return static_cast<int>(agents_.size()); }
    void set_preferred(int agent, double vx, double vy);
    void set_position(int agent, double x, double y);
    void set_max_speed(int agent, double max_speed);
    // A closed polygon (x, y pairs; any winding) agents keep out of.
    void add_obstacle(const std::vector<double>& xy);
    void step(double dt);
    // Shortest way from (x0, y0) to (x1, y1) keeping `clearance` from the obstacles: waypoints
    // x, y (the goal last; without obstacles in the way just the goal). Local avoidance cannot
    // find its way around a wall; agents steer along this.
    std::vector<double> plan(double x0, double y0, double x1, double y1, double clearance) const;
    std::vector<double> positions() const;    // x, y per agent
    std::vector<double> velocities() const;   // vx, vy per agent

private:
    struct Agent {
        double x, y, vx = 0, vy = 0, px = 0, py = 0, radius, max_speed;
    };
    std::vector<Agent> agents_;
    long long steps_ = 0;
    std::vector<std::vector<std::array<double, 2>>> obstacles_;
};

}  // namespace easy3d
