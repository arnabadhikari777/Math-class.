# DEPLOYMENT_GUIDE_BN
- Render/Docker কাঠামো, API URL, বিদ্যমান Env নাম অপরিবর্তিত। কোনো নতুন **বাধ্যতামূলক** Key নেই।
- নতুন ঐচ্ছিক Env: `AI_OUTPUT_LANGUAGE` (`bn` ডিফল্ট | `any`)। `.env.example` ও `render.yaml`-এ যোগ করা হয়েছে; `engine.json`-এর `env_passthrough`-এও।
- Deploy ক্রম: (১) HQM (Render) Deploy — **আগে Go Build সফল হচ্ছে কি না দেখুন** (`go build ./...`, `go test ./...`, `cargo test`; এখানে চালানো যায়নি), (২) Unpredictable Class (PythonAnywhere) আপডেট ও Reload; Static JS/CSS/আইকন Cache-এর জন্য SW v14 স্বয়ংক্রিয় রিফ্রেশ করবে।
- Mongo: নতুন Index `ix_owner_created` (qs) স্টার্টআপে তৈরি হয়; কোনো ডেটা বদলায় না।
- যাচাই: HQM `/health`; শিক্ষক → Hybrid Bank → "AI generated questions" ট্যাব; একটি প্রশ্ন Draft Test-এ যোগ করে দেখুন; Render Log-এ `ai token usage`।
- সমস্যা হলে `AI_OUTPUT_LANGUAGE=any` দিয়ে ভাষা-নিয়ম বন্ধ করা যায়।
