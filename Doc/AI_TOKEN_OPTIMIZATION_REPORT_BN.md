# AI_TOKEN_OPTIMIZATION_REPORT_BN

**বাস্তব Token তুলনা করা যায়নি** (API Key ও নেটওয়ার্ক নেই)। নিচে শুধু যা বদলেছে।

| পরিবর্তন | ফাইল |
|---|---|
| Explanation সম্পূর্ণ বাদ (Schema থেকে Required-ও সরানো) — প্রতি প্রশ্নে Output ছোট | `providers/base.py`, `gemini.py`, `genprompt/prompt.go` |
| "এড়ানোর প্রশ্ন" তালিকা ৪০×২০০ বাইট → ১৫×৯০ **অক্ষর** (বাংলা বাইট কাটার ভাঙা-অক্ষর বাগও ঠিক) | `genprompt/prompt.go` |
| Format-reminder থেকে Explanation বাদ | `providers/base.py` |
| প্রতিটি Provider Request-এ প্রকৃত Token (input/output/thinking/total) Log; Engine stdout-এ নয়, শুধু সংখ্যা ও Provider/Model নাম, Go Info Log-এ `ai token usage` | `usage.py`, `manager.py`, `process.go` |

অপরিবর্তিত: Provider Fallback, Key Rotation, Retry সংখ্যা, Difficulty, Verification (Non-AI Rust/C++ আগে থেকেই AI ছাড়া)।
তুলনার পদ্ধতি: Deploy-এর পর একই Class/Chapter/Difficulty-তে আগের ও পরের Log-এর `ai_token_usage` লাইন তুলনা করুন।
**সতর্কতা:** বাংলা পাঠ্য ইংরেজির চেয়ে বেশি Token নেয়, তাই মোট খরচ কমবে কি না তা Log দেখেই জানা যাবে; ইংরেজি Output বাতিল হলে Retry-তে বাড়তি খরচ হতে পারে।
