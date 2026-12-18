# TEST_REPORT_BN
| টেস্ট | ফল |
|---|---|
| Math Class মূল স্যুট | ৬১৭ চালানো; ২টি আগে থেকেই ব্যর্থ (BUGFIX_REPORT_BN দেখুন), ৬ Skip; বাকি পাস |
| `tests/test_hybrid.py` (নতুন ৩টি সহ) | ১৭ পাস |
| Python Engine (pytest-সদৃশ Runner দিয়ে, কারণ pytest নেই) | ৩১৮ পাস |
| Difficulty 1–10 Verification (C++) | ২৭ পাস |
| Node: Category/IST/Eligibility Grouping | পাস |
| HQM Frontend Grouping (`search_grouping.test.mjs`) | ২ পাস |
| C++ Vectors | **এই চূড়ান্ত রানে চালানো হয়নি** (Path ভুল ছিল); আগের রানে ৩৫ পাস |
| **চালানো যায়নি:** Go, Rust, MongoDB Integration, HQM Frontend jsdom টেস্ট, SSO নতুন অংশ, Production/Docker/Render Build, Multi-Engine Conflict, প্রকৃত Token তুলনা | পাস বলা হচ্ছে না |
