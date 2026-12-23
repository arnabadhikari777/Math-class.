# Hybrid Question Maker আপডেট (ডিসেম্বর ২০২৬)

## বদল
- ক্লাস: SIX, SEVEN, EIGHT, NINE, TEN, 11ᵗʰ, 12ᵗʰ, OTHER (Math Class-এর মতো)। পুরনো ১-৫ লুকানো, মোছা হয়নি।
- Subject আর বাছতে হয় না, সবসময় Mathematics।
- Chapter ড্রপডাউন: তালিকা `frontend/js/chapters.js`-এ। নিজের বইয়ের সঙ্গে মিলিয়ে নিন (বিশেষ করে ১১-১২)।
- প্রম্পট চ্যাপ্টারে বাঁধা; প্রতিটা প্রশ্ন AI আরেকবার নিজে সমাধান করে দেখে। এতে AI কল প্রায় দ্বিগুণ হয়।
  Render-এ `AI_REVIEW=0` দিলে বন্ধ হবে।
- Verified / Not verified লেখা সরানো হয়েছে।
- অঙ্ক LaTeX-এ তৈরি হয়, KaTeX দিয়ে দেখায়। আগের পুরনো প্রশ্ন বদলাবে না।

## Deploy
1. GitHub-এ push করুন। Render-এর `hybrid-question-maker-api` আর `hybrid-question-maker-web` দুটোই redeploy করুন।
2. PythonAnywhere-এ নতুন কোড pull করে **Reload** চাপুন।
3. ব্রাউজারে একবার hard refresh দিন। ডেটাবেস migration লাগবে না।
4. পরীক্ষা: Class TEN, একটা চ্যাপ্টার, difficulty ৯, ৫টা প্রশ্ন।
