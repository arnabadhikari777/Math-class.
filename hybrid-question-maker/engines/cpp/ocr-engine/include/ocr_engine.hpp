#pragma once
#include "engine_protocol.hpp"

namespace hqm {
// Engine description + handlers for recognize_text and recognize_math (Tesseract C++ API + Leptonica).
EngineInfo make_ocr_engine();
}  // namespace hqm
