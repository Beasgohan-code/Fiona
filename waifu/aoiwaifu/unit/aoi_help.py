"""Interactive help menu definitions for Nyxa."""

HELP_DATA = {
    "guess": {
        "HELP_NAME": "Catch",
        "HELP": (
            "Catch anime characters that spawn in groups:\n\n"
            "• `/guess <name>` (or `/summon`, `/protecc`, `/collect`, `/grab`, `/hunt`) — Catch the spawned character and earn coins.\n"
            "• `/checkspawn` — View this group's message threshold and catch-round state; tap the Richgram button to refresh live progress.\n"
            "• `/spawn` — Manually start a character round (bot owner only)."
        ),
    },
    "wordseek": {
        "HELP_NAME": "WordSeek",
        "HELP": (
            "🔍 WordSeek · the word guessing challenge\n\n"
            "• `/new`, `/new4`, `/new5`, `/new6` start a group puzzle; `/new` uses five letters\n"
            "• Send a word to guess. 🟩 right spot · 🟨 wrong spot · 🟥 absent; maximum 30 guesses\n"
            "• Tap Hint or use `/hint` to reveal a letter (−5 points); `/wordend` ends the game. `/end` remains music-only\n"
            "• `/leaderboard [today|week|month|year|all]` and `/myscore` show scores\n"
            "• `/suggestword <word>` submits a 4–6 letter word for owner approval\n"
            "• `/wordseek` opens the rules privately or starts the default puzzle in a group; the owner can review with `/wordseek suggestions` privately"
        ),
    },
    "fun": {
        "HELP_NAME": "Fun & Social",
        "HELP": (
            "Friendly group interactions with clear consent controls:\n\n"
            "• Reply to someone or use `/hug @username`, `/kiss @username`, or `/cuddle @username` to send a request; only the recipient can accept or decline, and the sender can withdraw it\n"
            "• `/pat`, `/highfive`, `/slap`, `/bonk`, `/kickk`, `/poke`, and `/wave` are lighthearted direct reactions\n"
            "• `/couple` shows today's playful pairing; reply to a member with `/couple` or use `/couple @username` to see your own match meter\n"
            "• `/mycouple` picks your playful partner from recently active members\n"
            "• Anime images and GIFs: `/waifus`, `/neko`, `/shinobu`, `/megumin`, `/bully`, `/cry`, `/awoo`, `/lick`, `/smug`, `/yeet`, `/blush`, `/smile`, `/handhold`, `/nom`, `/bite`, `/glomp`, `/happy`, `/wink`, `/dance`, `/cringe`\n"
            "• Reactions use a public image service; GIF availability varies. Daily pairings reset on restart and depend on recently visible members. Compatibility is just for fun"
        ),
    },
    "chatbot": {
        "HELP_NAME": "AI Assistant",
        "HELP": (
            "Use an assistant with an OpenAI-compatible provider:\n\n"
            "• Set `CHATBOT_API_URL` and `CHATBOT_API_KEY` in the bot environment, then restart; NVIDIA chat models are selected automatically\n"
            "• The owner can use `/aiapi` privately to browse, check, and select an NVIDIA default; live checks may consume credits\n"
            "• In private, ordinary text is sent to the AI automatically while this plugin is on; commands and bot flows take priority\n"
            "• A group admin uses `/chatbot` for the settings panel, or `/chatbot on` and `/chatbot off`; the default is off per group\n"
            "• `/automation` opens its settings panel; `/automation on|off|status` controls direct group-info actions; when enabled, mention me or use `/ask` to change the group name or description, or reply to a photo and mention me to set it as the group photo. Actions run immediately and require permissions; some requests are sent to the configured AI provider for interpretation.\n"
            "• In enabled groups, the assistant responds to a reply or `@mention`; `/ask <question>` is a one-shot prompt\n"
            "• Reply to a text message with `/ask` to use just that message as the prompt; no other chat context is added\n"
            "• `/aimemory on`, `off`, `show`, `clear`, or `status` controls optional private memory (off by default; exchanges expire after 10 minutes)\n"
            "• In private, `/secretary on|off|status` controls your opt-in AI secretary. In chatbot-enabled groups it can answer text replies or mentions of you; in private someone can use `/secretary ask @username <message>`. Replies are labeled as AI, sent by the bot, and are not delivered to your inbox. Incoming messages go to the AI provider.\n"
            "• `/secretary business on|off|status` separately controls automatic replies in selected personal DMs via Telegram Business. BotFather Secretary Mode and a user-authorized connection with reply permission are required; incoming text goes to the AI provider.\n"
            "• `/post` opens a private post wizard with photos, link/copy buttons, preview and confirmed publishing\n"
            "• `/tginfo [@username | ID | chat | self]` or a reply shows available Telegram identity details\n"
            "• Ask `review https://github.com/owner/repo` to read public metadata and a README; append `file:src/main.py` for a file excerpt\n"
            "• Say `search the web for <question>` for explicit web research when configured\n"
            "• `/agent plan <task>` selects a read-only tool; `/agent research <question>` searches via Tavily, and `/agent features` lists plugins, and `/agent status` checks configuration\n"
            "• Group history is not stored; AI replies are bounded, rate-limited, and safely formatted before sending"
        ),
    },
    "afk": {
        "HELP_NAME": "AFK Status",
        "HELP": (
            "Let groups know when you are away and when you return:\n\n"
            "• `/afk [reason]` or `brb [reason]` — set a global away status with an optional reason\n"
            "• Reply to or mention an AFK member to see how long they have been away\n"
            "• Your next group message clears your AFK status and reports your return\n"
            "• The status and optional reason are saved in MongoDB until cleared"
        ),
    },
    "stickers": {
        "HELP_NAME": "Stickers",
        "HELP": (
            "• Reply with `/q` to create a quote sticker; `/qr`, `/q r`, or `/q reply` includes one nested reply\n"
            "• Add a color, hex value or `random`, e.g. `/q #1b1429` or `/q r blue`. Quotes render locally\n"
            "• `/stickerid` shows file IDs; `/stickerinfo` or `/stinfo` shows sticker details and its pack\n"
            "• `/getsticker` exports a static sticker as PNG; `/stickerfile` saves the original file\n"
            "• `/getvidsticker` converts a video sticker to MP4; `/getvideo` converts a Telegram GIF to MP4\n"
            "• `/mmf top;bottom [-back color]` captions a photo or static sticker (not animated media)"
        ),
    },
    "plugins": {
        "HELP_NAME": "Feature Plugins",
        "HELP": (
            "The bot owner can control reviewed built-in features without restarting Nyxa:\n\n"
            "• `/plugins` — List plugins and see their lifecycle state\n"
            "• `/plugins start <name>` / `/plugins stop <name>` — Enable or disable a feature\n"
            "• `/plugins reload <name>` / `/plugins info <name>` — Reload or inspect a feature\n"
            "• Plugin switches are persisted in MongoDB; only bundled code is eligible for hot start/stop"
        ),
    },
    "font_styler": {
        "HELP_NAME": "Font Styler",
        "HELP": (
            "Create copyable Unicode text styles without an external service:\n\n"
            "• `/font <text>` — Preview 13 styles; tap a style button to update the preview\n"
            "• Reply to a text message with `/font` to style it\n"
            "• `/style <name> <text>` — Apply a style directly; reply to text with `/style <name>`\n"
            "• Styles: `bold`, `italic`, `bold_italic`, `script`, `bold_script`, `fraktur`, `double`, `sans`, `sans_bold`, `monospace`, `fullwidth`, `circled`, `small_caps`\n"
            "• Only ASCII letters and numbers are transformed where the selected alphabet supports them; other characters are preserved"
        ),
    },
    "harem": {
        "HELP_NAME": "Collection",
        "HELP": (
            "Manage and browse your character collection:\n\n"
            "• `/harem [anime]` / `/collection [anime]` / `/claimlist [anime]` — View all characters or filter by anime title; use the inline Filter by rarity button to narrow by rarity\n"
            "• `/hmode` — Open the rarity filter picker\n"
            "• `/fav <id>` — Set your featured profile character\n"
            "• `/wishlist [id]` (alias `/wish`) — View your wishlist or add a catalog character; `/unwish <id>` removes one\n"
            "• `/pincharacter <id>` / `/unpincharacter <id>` / `/pinnedcharacters` — Manage pinned collection characters; `/pinnedcharacters` includes one-tap unpin buttons (aliases: `/hpin`, `/hunpin`, `/pinlist`)\n"
            "• `/collectionvalue` — See a rarity breakdown and your collection's estimated rarity value; aliases: `/colvalue`, `/haremvalue`\n"
            "• Group-message pinning uses the separate admin commands `/pin` and `/unpin`."
        ),
    },
    "profile": {
        "HELP_NAME": "Profile",
        "HELP": (
            "View collector stats and rankings:\n\n"
            "• `/profile`, `/me`, or `/hstats` — View your visual profile, featured favourite, collection progress, daily streak, and rarity breakdown\n"
            "• `/rank` or `/top` — View global top collectors\n"
            "• `/achievements` — Track collection, rarity, coin, and referral milestones\n"
            "• `/ctop` — Top collectors in the current group\n"
            "• `/TopGroups` — Top 10 groups globally\n"
            "• `/server` — View Nyxa community totals"
        ),
    },
    "balance": {
        "HELP_NAME": "Economy",
        "HELP": (
            "Manage your coins and rewards:\n\n"
            "• `/balance` or `/bal` — Check your Coins & Stars\n"
            "• `/dailygift` or `/daily` — Claim your daily coin reward and build a streak\n"
            "• `/streak` — View your current and longest daily reward streak\n"
            "• `/spin` — Claim one 24-hour coin spin\n"
            "• `/jackpot` — Roll 3 jackpot dice: score 16+ (6-6-4 or better) for a 2,000-coin jackpot, otherwise win 5× your dice score (2 plays per day)\n"
            "• `/sets` — Interactive set dashboard with in-progress/completed tabs, pagination, character progress, and a 2,500-coin reward plus permanent badge per completed set\n"
            "• `/weekly` — Claim your weekly coin reward\n"
            "• `/bio` — Put Nyxa's @username in your Telegram bio, run `/bio`: one-time +8 ⭐ + 20,000 💰\n"
            "• `/exchange <stars>` (alias `/exch`) — Convert Stars to coins (1 ⭐ = 1,000 💰, min 100 ⭐)\n"
            "• `/pay <amount>` — Send coins to another user (reply or pass ID/@username)\n"
            "• `/shop` — Buy characters with coins\n"
            "• `/sell <character_id>` — Sell one extra copy while keeping your last copy safe\n"
            "• `/sellall` — Preview duplicate-sale value; `/sellall confirm` sells duplicates only\n"
            "• `/hclaim` or `/claim` — Claim your daily character (in the claim group set by the owner)"
        ),
    },
    "store": {
        "HELP_NAME": "Store",
        "HELP": (
            "Heist gear and boosters with a 24h expiry on every purchase:\n\n"
            "• `/market` — Browse the store; buy with coins\n"
            "• `/inv` (alias `/inventory`) — View your backpack and premium status\n"
            "• `/bomb <reply/ID/@user>` — Steal a random character from another collector's harem (24h cooldown)\n"
            "• `/steal <reply/ID/@user>` — Heist coins from a collector (1h cooldown)\n"
            "• `/skipticket <1|2|3>` — Reset your `/daily` cooldown, load a Bomb Shield, or load a Steal Shield (uses a Skip Ticket)\n"
            "• `/pinfo` — Check your premium membership and tier\n"
            "• `/buypremium` — Buy premium with Telegram ⭐ (Silver 60 · Gold 120 · Diamond 240 per 30 days)\n"
            "• Premium\n"
            "  – 🎁 Every tier: free store items\n"
            "  – 🥈 Silver: 2× daily claims, high-rarity claims only (2× weight), +10% spin/weekly coins\n"
            "  – 🥇 Gold: 3× daily claims, high-rarity claims only (3× weight), +25% spin/weekly coins\n"
            "  – 💎 Diamond: 4× daily claims, high-rarity claims only (4× weight), +50% spin/weekly coins\n"
            "  – Terms stack; your higher tier is kept. Owners grant with `/premium`"
        ),
    },
    "trade": {
        "HELP_NAME": "Trade & Gift",
        "HELP": (
            "Exchange characters with other collectors:\n\n"
            "• `/trade <your_char_id> <their_char_id>` — Reply to a user to propose a trade\n"
            "• `/gift <char_id>` — Reply to a user to gift a character (the confirmation card in chat turns into the gift card, and the receiver gets a DM)\n"
            "• `/redeem <code>` — Redeem a character code\n"
            "• `/refer` — Invite friends and earn 25 ⭐ + 1,000 💰 per referral"
        ),
    },
    "auction": {
        "HELP_NAME": "Auctions",
        "HELP": (
            "Live character auctions — escrow a copy, collectors bid with coins:\n\n"
            "• `/auction <id> <start_price> [minutes]` — Escrow one copy of a character and list it for live auction\n"
            "• `/bid <auction_id> <amount>` — Place a bid; tap the quick-bid buttons on the auction card for instant bids\n"
            "• `/auctionlist` (alias `/auctions`) — Browse live auctions\n"
            "• `/mybids` — Track the auctions you have bid on\n"
            "• `/cancelauction <auction_id>` — Cancel your auction before any bid is placed; the character is returned\n"
            "• `/auctionhistory` (alias `/auctionlog`) — Browse recently closed auctions\n"
            "• `/auctionstats` (alias `/auctionsummary`) — Your closed-auction profit and escrowed-coin summary\n"
        ),
    },
    "search": {
        "HELP_NAME": "Search",
        "HELP": (
            "Explore the character database:\n\n"
            "• `/check <id>` — View details of a character by ID\n"
            "• `/sips` or `/search <name>` — Search characters by name with inline preview\n"
            "• `/rarity` or `/rarities` — View every rarity currently in the catalog\n"
            "• `/total` — Total characters in the database\n"
            "• `/addchar <name> <anime>` — Reply to a photo, GIF, or video, choose ImgBB/Catbox, then request review\n"
            "• Inline mode: type `@BotUsername <query>` in any chat"
        ),
    },
    "lang": {
        "HELP_NAME": "Language",
        "HELP": (
            "Customize bot language:\n\n"
            "• `/lang` or `/settings` — Choose from 23 supported languages for DM or Group"
        ),
    },
    "admin": {
        "HELP_NAME": "Admin",
        "HELP": (
            "Available owner and admin controls:\n\n"
            "• `/add <name> <anime> <rarity-id> <media-url>` — Add from a Catbox/ImgBB/Endtrz HTTPS image or video URL\n"
            "• `/gupload` — Reply to media for a guided name/anime/rarity wizard, metadata review, then host selection; `/gupload <name> <anime> <rarity number>` is quick entry but still requires a media reply (videos/GIFs use Catbox or Endtrz)\n"
            "• `/update` or `/gupdate <id>` — Button wizard with rarity picker, reply-only values, preview, Confirm/Cancel, and Change value; `/gupdate <id> <field> <value>` remains a one-shot preview; syncs every collector harem\n"
            "• `/deletechar <id>` or `/gdelete <id>` — Confirm, then delete a character and remove it from every collection\n"
            "• `/maxupdate` — Preview and confirm bulk character changes\n"
            "• `/rdelete` — Rarity administration\n"
            "• `/find`, `/findani` — Find next available ID or search anime\n"
            "• `/ctime <count>` or `/changetime <count>` — Set group character spawn message threshold\n"
            "• `/spawn` — Manually start a character round (owner & VIP staff)\n"
            "• `/chance <rarity_id> <weight>` / `/chancelist` — Set automatic spawn weights as percentages (0.1–100; 0 disables; AMV 0.5% by default) and view estimated odds (owner only)\n"
            "• `/setclaim <rarity_id> <weight>` / `/claimweights` — Set daily claim weights as percentages (0.1–100; weight 0 disables a rarity) and view configured odds (owner only)\n"
            "• `/allowclaim` — Use in a group to make it the only `/hclaim` claim group; `/allowclaim off` clears (owner only)\n"
            "• `/givemoney <user_id> <amount>` / `/rmmoney <user_id> <amount>` — Adjust collector coins (owner only).\n"
            "• `/give <character_id>` — Reply to a user to grant a character (owner only).\n"
            "• `/removeall <user_id>` — Clear a user's character collection after owner confirmation; their economy/profile are preserved.\n"
            "• `/cgen <char_id> <limit>` — Generate a character redeem code\n"
            "• `/add`, `/kill`, `/transfer`, `/backtransfer` — Manage user data & currency\n"
            "• `/blocklist`, `/removeblocklist`, `/addblocklistgc`, `/removeblocklistgc` — Blocklists\n"
            "• `/saddsudo <user_id>` or reply — confirm a full staff grant mirrored to Music\n"
            "• `/sremovesudo <user_id>` or reply — confirm a staff revoke across both systems\n"
            "• `/seditsudo <user_id>` or reply — actor-bound per-power editor\n"
            "• `/waifusudolist [page]` — owner-only paginated roster with edit buttons (music list is `/sudolist`)\n"
            "• `/waifubcast`, `/list`, `/groups`, `/backup`"
        ),
    },
}
