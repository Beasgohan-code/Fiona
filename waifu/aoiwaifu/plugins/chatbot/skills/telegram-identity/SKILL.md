# Telegram identity

Show a read-only rich identity card only for an explicitly requested Telegram
user, bot, group or channel that the bot can resolve. A reply targets its sender;
otherwise the requester is the default. Accept usernames, numeric IDs, the current
chat and self. Resolve through Telegram, never an external lookup website or an
AI model. Escape and bound all names and biographies. Only report flags Telegram
actually returns; missing flags are unknown, not a safety guarantee. Never infer
creation dates, phone numbers, region, account age or a location from an ID or DC.
When accessible, send the visible current profile photo and show the photo count
returned by Telegram for a user or bot; never infer a count if unavailable. The
bot does not bypass Telegram privacy controls or store lookup histories.
