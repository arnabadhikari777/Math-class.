# MERGE_REPORT_BN

## ভিত্তি
- Primary: `Math-class_merged.zip` (অক্ষত: Go Orchestrator, Python Multi-Provider, Rust/C++ Verifier, MongoDB, SSO, Render কনফিগ, Difficulty 1–10)।
- Reference: `Math-class.-main (1).zip`। দুই ZIP তুলনা করে দেখা গেছে Primary-ই নতুন (বেশি Migration/Feature); `routes/teacher/hybrid.py`, `question_library.py` দুই ZIP-এ একই। তাই Reference-এর HQM Backend বসানো হয়নি।

## Reference থেকে যা নেওয়া হয়েছে
- Branding: সাইটের নাম **Math Class**, Header/Contact/Email/PDF/Welcome-এ **Arnab Math Class**। "Unpredictable Class" সরানো হয়েছে। "MathMania" কোথাও নেই।
- আইকন: Reference-এর আইকন একই ছবি, কিন্তু কোণা অস্বচ্ছ কালো। Primary-র আইকন ওই ছবিরই স্বচ্ছ-কোণা সংস্করণ এবং একটি বিদ্যমান টেস্ট তা দাবি করে, তাই Primary-র আইকন রাখা হয়েছে।
- Footer: কোনো Footer Element যোগ করা হয়নি, কারণ বিদ্যমান UI-cleanup টেস্ট সব পেজে Footer নিষিদ্ধ করে। ব্র্যান্ড Header Wordmark, Contact ও Index পেজে আছে।
- Service Worker Cache নাম `math-class-v14` (পুরোনো Cache বদলাতে)।

## HQM → Math Class Import (Phase 2)
**মূল কারণ:** AI-generated প্রশ্ন `hqm_gen_questions`-এ জমা হয়; Math Class-এর Bank পেজ শুধু পুরোনো `/questions` পড়ত। তাই প্রশ্ন কখনো দেখা যেত না।
**সমাধান:** `templates/teacher/hybrid/bank.html`-এ নতুন "AI generated questions" ট্যাব + `static/js/hybrid_generated.js`। বিদ্যমান Go API (`/generated-questions`, `/categories`, `/qsets`) ব্যবহার, Go-তে নতুন Endpoint লাগেনি। Import হয় বিদ্যমান `/teacher/hybrid/import/<test_id>` দিয়ে (`question_library.import_into_test`): Option A–D ও `correct_option` Map, Duplicate Protection, Published Test নিষিদ্ধ, Bulk, Marks/Order, Rollback — সব এই Route-এ আগেই ছিল; নতুন টেস্ট দিয়ে প্রমাণ করা হয়েছে (Bengali Option, Order, Marks, Rollback)।
**নিরাপত্তা:** শুধু `VERIFIED` বা Teacher-approved প্রশ্ন নির্বাচনযোগ্য; `rejected` কখনো নয়।
