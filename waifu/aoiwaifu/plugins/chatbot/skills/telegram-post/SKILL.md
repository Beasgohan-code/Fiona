# Telegram post composer

Open a private, user-controlled wizard for explicit Telegram post requests.
Accept text with native Telegram entities, an optional uploaded photo and
validated link/copy buttons with supported colors and layouts. Preview exactly
what will be sent. Publishing requires a destination where both the requester
and bot are administrators, a fresh confirmation, and a permission recheck.
AI writing is optional and sends the supplied brief to the configured provider.
Never infer approval, automatically publish, or send the draft without a request.
Discard process-local drafts on expiry or plugin shutdown.

Text-only posts can use up to 4,000 UTF-16 units. Photo captions are limited
to 1,024; reject adding a photo to a longer draft instead of losing text. Draft
status and Back keep editing reversible.
