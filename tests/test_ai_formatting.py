"""Safe structured AI replies and graceful readable fallback."""
import unittest
from fiona_shared.ai_formatting import render_ai_markdown, plain_ai_reply, split_telegram_text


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
        self.assertTrue(all(len(c.encode('utf-16-le')) // 2 <= 3500 for c in chunks))

    def test_unsafe_links_are_not_html_injection(self):
        text = '[click](javascript:alert(1)) <img src="x">'
        rich = render_ai_markdown(text)
        self.assertNotIn('<a ', rich)
        self.assertNotIn('<img', rich)
