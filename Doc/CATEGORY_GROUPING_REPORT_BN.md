# CATEGORY_GROUPING_REPORT_BN

- Category = Subject › Chapter › Topic। প্রতিটি Category আলাদা Group; এক Category-র প্রশ্ন অন্যটিতে মেশে না (Node টেস্টে প্রমাণিত)।
- Category-র ভেতরে Group: **Test Name / Class / Difficulty / Date** (ড্রপডাউনে বদলানো যায়)। Filter: Class, Subject, Chapter, Test Name, Difficulty 1–10, তারিখ (থেকে/পর্যন্ত), Search, উত্তরের অবস্থা।
- Math Class পেজ: `static/js/hybrid_generated.js`। HQM-এর নিজস্ব Search ভিউ: `frontend/js/search.js` (`groupQuestions`)।
- Date/Time: IST (`Asia/Kolkata`); Filter ঐচ্ছিক। তারিখ না থাকলে "No date" দেখায়, **কোনো বানানো Timestamp নেই** (টেস্টে যাচাই)। ২০২৬-১২-১০ 20:00Z → ভারতের ২০২৬-১২-১১।
- Category Create/Edit/Delete/Count/Duplicate Protection: Go Backend-এ আগে থেকেই আছে (ব্যবহৃত Category Delete হয় না); এই কাজে পরিবর্তন করা হয়নি।
- Index: নতুন `(owner, created_at −1)` যোগ হয়েছে (`genbank/mongo.go`); Category/Class/Difficulty/Set Index আগেই ছিল। Index তৈরি Idempotent। **Mongo-তে চালিয়ে দেখা হয়নি।**
- **সীমা:** Math Class ট্যাব সর্বোচ্চ ১০০টি করে লোড করে ("Load more" দিয়ে আরও)। Test Name Dropdown সর্বোচ্চ ১০০টি Set দেখায়।
