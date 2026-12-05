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
    "harem": {
        "HELP_NAME": "Collection",
        "HELP": (
            "Manage and browse your character collection:\n\n"
            "• `/harem [anime]` / `/collection [anime]` / `/claimlist [anime]` — View all characters or filter by anime title\n"
            "• `/hmode` — Filter your harem by rarity\n"
            "• `/fav <id>` — Set your featured profile character\n"
            "• `/wishlist [id]` (alias `/wish`) — View your wishlist or add a catalog character; `/unwish <id>` removes one\n"
            "• `/pincharacter <id>` / `/unpincharacter <id>` / `/pinnedcharacters` — Manage pinned collection characters; `/pinnedcharacters` includes one-tap unpin buttons (aliases: `/hpin`, `/hunpin`, `/pinlist`)\n"
            "• `/collectionvalue` — Estimate the market value of your collection\n"
            "• `/milestones` — Claim coin rewards for collecting 10, 50, 100, or 500 unique characters\n"
            "• `/fuse <character_id>` — Review exchanging 3 copies for one random catalog character of the next rarity; `/fuse <character_id> confirm` completes it\n"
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
            "• `/dailygift` or `/daily` — Claim your daily coin reward and build a streak; premium tiers earn bonus coins\n"
            "• `/quests` — Use /spin, /hclaim, and /sell on the same UTC day, then claim 500 coins\n"
            "• `/bank` — Move coins between your wallet and the bank; earn 5% simple interest at UTC midnight\n"
            "• `/flip <amount>` — Bet at least 10 coins on heads; a win pays 1.8× your bet\n"
            "• `/streak` — View your current and longest daily reward streak\n"
            "• `/spin` — Claim one 24-hour coin spin\n"
            "• `/jackpot` — Roll 3 jackpot dice: score 16+ for a 2,000-coin jackpot, otherwise win 5× your dice score (2 plays per UTC day)\n"
            "• Lucky Hour — /spin and /jackpot cards show today's UTC hour when those payouts double\n"
            "• `/sets` — Collection sets: view per-anime completion, finish a set for 2,500 coins & a permanent badge\n"
            "• `/weekly` — Claim your weekly coin reward\n"
            "• `/bio` — Put Nyxa's @username in your Telegram bio, run `/bio`: one-time +8 ⭐ + 20,000 💰\n"
            "• `/exchange <stars>` (alias `/exch`) — Convert Stars to coins (1 ⭐ = 1,000 💰, min 100 ⭐)\n"
            "• `/pay <amount>` — Send coins to another user (reply or pass ID/@username)\n"
            "• `/shop` — Buy characters with coins\n"
            "• `/sell <character_id>` — Sell one extra copy while keeping your last copy safe\n"
            "• `/sellall` — Preview duplicate-sale value; `/sellall confirm` sells duplicates only\n"
            "• `/hclaim` or `/claim` — Claim your daily character in the configured claim group. After 25 claims without a high rarity, the next draw uses any available enabled high-rarity pool."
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
            "• Welcome trial — First-time collectors get 24 hours of Silver Premium when they open `/waifu` in DM. No auto-renewal.\n"
            "• Premium\n"
            "  – 🎁 Every tier: free store items\n"
            "  – 🥈 Silver: 2× daily claims, high-rarity claims only (2× weight), +10% daily/weekly/spin coins\n"
            "  – 🥇 Gold: 3× daily claims, high-rarity claims only (3× weight), +25% daily/weekly/spin coins\n"
            "  – 💎 Diamond: 4× daily claims, high-rarity claims only (4× weight), +50% daily/weekly/spin coins\n"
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
            "• `/history` — See your last 10 recorded trades in DM; gifts are not logged\n"
            "• `/refer` — Invite friends and earn 25 ⭐ + 1,000 💰 per referral\n"
            "• `/reftop` — See the top 10 referrers"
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
            "• `/gupload <name> <anime> <rarity>` — Reply to a photo, GIF, or video; choose ImgBB/Catbox/Endtrz (videos go to Catbox or Endtrz); posts to the character channel\n"
            "• `/update` or `/gupdate <id>` — Button wizard (rarity grid built in); reply to the prompt to send the value; `/gupdate <id> <field> <value>` works one-shot; syncs every collector harem\n"
            "• `/deletechar <id>` or `/gdelete <id>` — Confirm, then delete a character and remove it from every collection\n"
            "• `/maxupdate`, `/rdelete` — Bulk update or rarity administration\n"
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
            "• `/saddsudo` — grant sudo (reply; starts with add_character power)\n"
            "• `/sremovesudo` — remove sudo (reply or user id)\n"
            "• `/seditsudo` — toggle a sudo's powers via keyboard (reply)\n"
            "• `/waifusudolist` — list sudo users + powers (owner only; music sudo list is `/sudolist`)\n"
            "• `/waifubcast`, `/list`, `/groups`, `/backup`"
        ),
    },
}
