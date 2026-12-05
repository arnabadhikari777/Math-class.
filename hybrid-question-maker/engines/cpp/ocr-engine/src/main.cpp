// OCR Engine (C++ / Tesseract + Leptonica): recognize_text, recognize_math.
#include <iostream>

#include "engine_protocol.hpp"
#include "ocr_engine.hpp"

int main() {
    std::ios::sync_with_stdio(false);
    return hqm::serve(hqm::make_ocr_engine(), std::cin, std::cout);
}
