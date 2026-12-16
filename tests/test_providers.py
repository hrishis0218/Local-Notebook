import unittest
from unittest.mock import patch
import sys
from unittest.mock import Mock

# Exercise response handling without network access or a provider account.
with patch.dict(sys.modules, {"httpx": Mock()}):
    import providers


class ProviderTests(unittest.TestCase):
    def test_missing_text(self):
        for result in [{}, {"choices":[]}, {"choices":[{"message":{}}]}]:
            with self.assertRaisesRegex(ValueError, "No answer text"):
                providers.answer(result, "gemini")

    def test_text_blocks(self):
        blocks = [{"type":"text", "text":"OK"}]
        self.assertEqual(providers.answer({"content":blocks}, "anthropic"), "OK")

    @patch.object(providers.httpx, "post")
    def test_models(self, post):
        post.return_value.json.return_value = {"choices":[{"message":{"content":"OK"}}]}
        for name in ["groq/sample", "gemini/sample", "openrouter/openrouter/free"]:
            self.assertEqual(providers.complete(name, {"api_key":"test"}, [], 20), "OK")
            self.assertEqual(post.call_args.kwargs["json"]["model"], name.split("/", 1)[1])
        post.return_value.status_code = 429
        with self.assertRaisesRegex(ValueError, "rate limit"):
            providers.complete("groq/sample", {}, [], 20)
