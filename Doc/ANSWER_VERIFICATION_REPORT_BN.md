# ANSWER_VERIFICATION_REPORT_BN

## প্রকৃত কারণ (C++ Verifier বাস্তবে চালিয়ে মাপা)
1. **বাংলা অঙ্ক:** `১২×৭` → `not_checkable` (Engine শুধু ASCII অঙ্ক পড়ে)। বাংলা Generation চালু হলে সব গণনা অযাচাইযোগ্য হতো। → `gemini_engine/localize.py` প্রশ্ন, Option ও Check-এ ০–৯-এ রূপান্তর করে।
2. **Implicit গুণ:** `2x^2-5x-3=0` → `not_checkable` ("write 2*x")। → `2*x^2-5*x-3=0`-এ রূপান্তর (`sqrt(`, `abs(` অক্ষত)।
3. **Option নির্দেশ:** `x = 7`, `1,000` অযাচাইযোগ্য → `7`, `1000`।
4. **Duplicate-key বাগ (Python `_norm` ও Go `TextKey`):** সব চিহ্ন মুছে `-3`=`3`, `1/2`=`12`, `x^2-4`=`x^2+4` ধরা হতো; বাংলা মাত্রাও মুছে যেত। কঠিন প্রশ্ন ভুলভাবে বাতিল/Duplicate হতো। → গণিত-চিহ্ন ও মাত্রা রাখা হয়েছে।
5. **Engine সঠিক আচরণ (পরিবর্তন করা হয়নি):** দুটি Option একই সমীকরণ সিদ্ধ করলে (`(x+3)(x−2)=0`-এ −3 ও 2) `contradicted`; অনুমানে Confirm করে না।
6. **সীমা:** গোলকরা উত্তর ("প্রায় 1.41" বনাম `sqrt(2)`) এখনও `contradicted`। Prompt এখন সঠিক রূপে Option লিখতে ও Check-এর অন্তত অর্ধেক সংখ্যা প্রশ্নে রাখতে বলে। Threshold কমানো হয়নি।

## ফলাফল (C++ Engine, `tests/verification/test_difficulty_1_to_10.py`)
| Difficulty | সঠিক উত্তর Confirm | ভুল উত্তর Confirm হয়নি |
|---|---|---|
| 1–7 | ✔ | ✔ |
| 8 (২টি) | ✔ | ✔ |
| 9 (২টি) | ✔ | ✔ |
| 10 (২টি) | ✔ | ✔ |
মোট ২৭টি পাস। (এগুলো আমার লেখা নমুনা; বাস্তব AI-আউটপুটে সব ধরন কভার হয় না।)

## যা যাচাই হয়নি
Rust Engine, Go-র দুই-Engine মিলানো/Fallback/`Needs Review` Logic, এবং Multi-Engine Conflict টেস্ট — এই পরিবেশে Go/Rust Toolchain নেই। Rust-এ কোনো পরিবর্তন করা হয়নি; Go-র বিদ্যমান Verdict Logic অপরিবর্তিত।
