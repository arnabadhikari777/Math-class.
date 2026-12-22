import test_chat

class NicknameTests(test_chat.ChatTests):
    def test_nickname_private_edit_remove(self):
        a, b = self.as_(self.ana), self.as_(self.bob)
        cid = self.js(a, "post", "/api/chat/start", {"student_id": self.bob})[1]["data"]["conversation_id"]
        def seen(cl):
            r = self.js(cl, "get", "/api/chat/people")
            assert r[0] == 200, r
            return [p["name"] for p in r[1]["data"]["people"]]
        for nick in ("Best Friend", "Buddy"):
            self.assertEqual(self.js(a, "post", "/api/chat/nickname/%d" % cid, {"nickname": nick})[0], 200)
            self.assertIn(nick, seen(a))
        self.assertIn("Bob", seen(self.as_(self.cy)))
        self.assertIn("Buddy", seen(self.as_(self.ana)))   # fresh login
        self.assertEqual(self.js(self.as_(self.cy), "post", "/api/chat/nickname/%d" % cid, {"nickname": "x"})[0], 404)
        self.js(a, "post", "/api/chat/nickname/%d" % cid, {"nickname": ""})
        self.assertIn("Bob", seen(a))

for _n in dir(test_chat.ChatTests):
    if _n.startswith("test_") and "nickname" not in _n:
        setattr(NicknameTests, _n, None)
del test_chat.ChatTests
