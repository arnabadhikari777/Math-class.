# BUGFIX_REPORT_BN
1. HQM প্রশ্ন Math Class-এ না আসা — ভিন্ন কালেকশন পড়া (বিস্তারিত MERGE_REPORT_BN.md)।
2. Bengali Generation: Prompt, Validator (ইংরেজি বাতিল), বাংলা অঙ্ক রূপান্তর; Explanation বন্ধ।
3. Duplicate-key বাগ (Python + Go): গণিত-চিহ্ন ও বাংলা মাত্রা মুছে যাওয়া।
4. Verification: Implicit গুণ, `x = 7`, `1,000` (ANSWER_VERIFICATION_REPORT_BN.md)।
5. Go Prompt-এ বাংলা অক্ষর বাইটে কাটা।
6. Branding, SW Cache `math-class-v14`।
7. পুরোনো টেস্টে ব্র্যান্ড-নাম হালনাগাদ (`test_pwa_push_rebrand.py`, `test_backend.py`, `sw_behaviour.test.js`)।
## আগে থেকেই ব্যর্থ (আমার পরিবর্তনের সঙ্গে সম্পর্কহীন, ঠিক করা হয়নি)
- `test_old_unused_add_questions_template_is_gone`: `templates/teacher/add_questions.html` এখনও আছে।
- `test_vapid_problems_…`: `py_vapid` প্যাকেজ এই পরিবেশে নেই।
