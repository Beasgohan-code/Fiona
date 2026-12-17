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
    "wordgame": {
        "HELP_NAME": "Word Game",
        "HELP": (
            "Play Nyxa's group games from one command:\n\n"
            "• `/wordgame` — Start a 90-second word scramble; everyone guesses with a normal message.\n"
            "• `/wordgame hint` — Reveal the first letter once per scramble round.\n"
            "• `/wordgame scores` — View this group's in-memory scramble leaderboard.\n"
            "• `/wordgame xo` — Open a two-player Tic-Tac-Toe lobby; another player joins as O, then both tap the board.\n"
            "• `/wordgame xo stop` — Stop an XO match opened by you. XO games expire after 15 minutes idle.\n"
            "• `/wordgame stop` — End the active scramble and reveal its answer."
        ),
    },
    "wordseek": {
        "HELP_NAME": "WordSeek",
        "HELP": (
            "Play a shared 4-, 5-, or 6-letter group puzzle:\n\n"
            "• `/wordseek` — Start the default 5-letter game; use `/wordseek 4`, `/wordseek 5`, or `/wordseek 6` for a length; puzzles expire after one hour idle\n"
            "• Send one valid dictionary word per message; 🟩 is correct, 🟨 is in the word, and 🟥 is absent\n"
            "• Puzzles allow up to 30 guesses; difficulty advances after 3 and 7 group solves, and recently used answers are avoided\n"
            "• `/wordseek hint` — Reveal a letter and position (−5 points; at most one hint per position)\n"
            "• `/wordseek end` — End the current puzzle\n"
            "• `/wordseek leaderboard [today|week|month|year|all] [global] [4|5|6]` — Browse persistent score tables\n"
            "• `/wordseek myscore [4|5|6]` — View your all-time score in this group\n"
            "• `/wordseek stats [4|5|6]` — View puzzles solved, total/average points, and best solve\n"
            "• `/wordseek suggest <word>` — Send a 4–6 letter dictionary word to the owner for review; approved suggestions may appear in future puzzles\n"
            "• Owner only: `/wordseek suggestions` in a private chat opens the pending review queue"
        ),
    },
    "karma": {
        "HELP_NAME": "Group Karma",
        "HELP": (
            "Vote on group members' messages and browse net scores:\n\n"
            "• Reply to a member with `+`, `++`, `+1`, `👍`, or a short thanks to add one point\n"
            "• Reply with `-`, `--`, `-1`, or `👎` to remove one point\n"
            "• A voter has one active vote per target in each group; a later opposite vote replaces it\n"
            "• `/karma` — View your score; reply to a member with `/karma` to check theirs\n"
            "• `/topkarma` — View this group's karma leaderboard"
        ),
    },
    "arcade": {
        "HELP_NAME": "Arcade",
        "HELP": (
            "Quick games use Nyxa's existing coin wallet:\n\n"
            "• `/trivia` — Answer a 20-second multiple-choice question for 500 coins (10-minute personal cooldown)\n"
            "• `/bet <amount|*> <heads|tails>` — Wager on a coin flip\n"
            "• `/dart <amount|*>`, `/bowl <amount|*>`, `/basket <amount|*>`, or `/football <amount|*>` — Wager on a Telegram dice game\n"
            "• Winning wagers return 2× the stake; losses forfeit the stake. Maximum stake: 100,000 coins per play\n"
            "• `/gametop` — View the top ten coin balances\n"
            "• `/daily`, `/weekly`, `/balance`, and `/pay` remain the existing Nyxa economy commands"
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
            "• A group admin uses `/chatbot on` or `/chatbot off`; the default is off per group\n"
            "• In enabled groups, the assistant responds to a reply or `@mention`; `/ask <question>` is a one-shot prompt\n"
            "• Reply to a text message with `/ask` to use just that message as the prompt; no other chat context is added\n"
            "• `/aimemory on`, `off`, `show`, `clear`, or `status` controls optional private memory (off by default; exchanges expire after 10 minutes)\n"
            "• `/post` opens a private post wizard with photos, link/copy buttons, preview and confirmed publishing\n"
            "• Owner: send emoji-pack links privately to save IDs; `/emojiids <link>` lists them\n"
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
    "wordfilter": {
        "HELP_NAME": "Word Filter",
        "HELP": (
            "Configure a small, group-owned list of literal words and phrases:\n\n"
            "• Group admins use `/wordfilter add <word or phrase>`, `/wordfilter remove <word or phrase>`, `/wordfilter list`, or `/wordfilter clear`\n"
            "• `/wordfilter on` / `/wordfilter off` toggles enforcement without deleting saved rules\n"
            "• Matching normalizes Unicode compatibility forms, punctuation, spacing, and zero-width controls; rules match whole words or phrases\n"
            "• Admin messages are exempt. The bot needs delete-message permission to remove a match; rules are group-scoped and capped at 100"
        ),
    },
    "stickers": {
        "HELP_NAME": "Sticker Tools",
        "HELP": (
            "Inspect a sticker or export a static sticker as a PNG:\n\n"
            "• Reply to a sticker with `/stickerid` to show its file IDs\n"
            "• `/stickerinfo` or `/stinfo` shows format, emoji, dimensions, and pack information\n"
            "• `/getsticker` exports static stickers as PNG; `/stickerfile` saves the original WebP, TGS, or WebM file (up to 2 MiB)\n"
            "• Sticker exports are temporary files and are deleted automatically after sending"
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
