#pragma once
#include "engine_protocol.hpp"

namespace hqm {
// Engine description + handlers for preprocess_image, crop_regions, detect_diagrams.
EngineInfo make_image_engine();
}  // namespace hqm
