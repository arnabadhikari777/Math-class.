#include <cstdint>
#include <iostream>

extern "C" std::uint32_t hqm_asm_abi_version(void);

int main() {
    if (hqm_asm_abi_version() != 1u) {
        std::cerr << "FAIL: unexpected ABI version\n";
        return 1;
    }
    std::cout << "assembly ABI probe ok (version 1)\n";
    return 0;
}
