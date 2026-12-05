// Image Processing Engine (C++ / OpenCV): preprocess_image, crop_regions, detect_diagrams.
#include <iostream>

#include "engine_protocol.hpp"
#include "image_engine.hpp"

int main() {
    std::ios::sync_with_stdio(false);
    return hqm::serve(hqm::make_image_engine(), std::cin, std::cout);
}
