#include <iostream>
#include <string>

#include "protocol.hpp"

int main() {
    std::ios::sync_with_stdio(false);
    hqm::started_at();
    std::string line;
    while (std::getline(std::cin, line)) {
        size_t a = line.find_first_not_of(" \t\r\n");
        if (a == std::string::npos) continue;
        auto [resp, keep] = hqm::handle_line(line.substr(a));
        std::cout << resp << '\n' << std::flush;
        if (!keep) break;
    }
    return 0;
}
