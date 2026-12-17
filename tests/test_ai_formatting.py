"""Safe structured AI replies and graceful readable fallback."""
import unittest
from fiona_shared.ai_formatting import render_ai_markdown, plain_ai_reply, split_telegram_text, premiumize_ai_html


class AIFormattingTests(unittest.TestCase):
    def test_tables_lists_code_and_untrusted_html(self):
        text = '''# Example

| Step | Result |
| --- | --- |
| 1 | **10000101** |

1. first
2. second

```python
print("<b>&")
```

<script>oops</script> ![image](https://example.com/x)
'''
        rich = render_ai_markdown(text)
        self.assertIn('<table>', rich)
        self.assertIn('<strong>10000101</strong>', rich)
        self.assertIn('&lt;script&gt;', rich)
        self.assertNotIn('<script>', rich)
        self.assertNotIn('<img', rich)
        plain = plain_ai_reply(rich)
        self.assertIn('Step | Result\n1 | 10000101', plain)
        self.assertIn('1. first\n2. second', plain)
        self.assertIn('print("<b>&")', plain)

    def test_fallback_split_is_lossless_and_utf16_bounded(self):
        text = 'a' * 3499 + '😀' * 4000 + '<&'
        chunks = split_telegram_text(text)
        self.assertEqual(''.join(chunks), text)
        self.assertTrue(all(len(c.encode('utf-16-le')) // 2 <= 4000 for c in chunks))

    def test_split_near_message_limit_preserves_text(self):
        text = 'a' * 3997 + '😀' + 'b' * 4001
        chunks = split_telegram_text(text)
        self.assertEqual(''.join(chunks), text)
        self.assertEqual(len(chunks[0].encode('utf-16-le')) // 2, 4000)
        self.assertTrue(all(len(c.encode('utf-16-le')) // 2 <= 4000 for c in chunks))
        with self.assertRaises(ValueError):
            split_telegram_text('😀', 1)

    def test_premium_preserves_html_and_code(self):
        html = '<p>✅ <a href="https://example.com/✅">✅</a></p><pre><code>✅</code></pre><p>👨‍💻</p>'
        result = premiumize_ai_html(html, ['✅', '👨'], lambda _: '123456')
        self.assertEqual(result.count('<tg-emoji'), 2)
        self.assertIn('href="https://example.com/✅"', result)
        self.assertIn('<pre><code>✅</code></pre>', result)
        self.assertIn('👨‍💻', result)
        self.assertNotIn('<tg-emoji emoji-id="123456">👨</tg-emoji>', result)
        self.assertEqual(premiumize_ai_html('✅', ['✅'], lambda _: 'not an id'), '✅')

    def test_unsafe_links_are_not_html_injection(self):
        text = '[click](javascript:alert(1)) <img src="x">'
        rich = render_ai_markdown(text)
        self.assertNotIn('<a ', rich)
        self.assertNotIn('<img', rich)
