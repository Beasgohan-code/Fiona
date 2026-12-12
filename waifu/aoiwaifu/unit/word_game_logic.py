"""Pure mechanics for Nyxa's chat-based word-scramble game."""
from __future__ import annotations

import random
import time
import unicodedata
from functools import lru_cache

WORDGAME_ROUND_SECONDS = 90

# A small, safe, single-word bank keeps rounds fast and answer matching simple.
WORD_BANK = (
    ("apple", "A crisp fruit that can be red or green."),
    ("bridge", "A structure that carries people over water or a road."),
    ("camera", "A device used to take photographs."),
    ("candle", "A wax stick that gives light when its wick burns."),
    ("castle", "A fortified home often found in old stories."),
    ("compass", "A tool that points toward magnetic north."),
    ("diamond", "A very hard gemstone often used in jewelry."),
    ("dragon", "A legendary creature that may breathe fire."),
    ("forest", "A large area filled with trees."),
    ("galaxy", "A huge system of stars, gas, and dust."),
    ("harvest", "The gathering of crops when they are ready."),
    ("island", "Land surrounded by water."),
    ("jungle", "A dense tropical forest."),
    ("lantern", "A portable light protected by a frame."),
    ("library", "A place where people borrow books."),
    ("mango", "A sweet tropical fruit with a large stone."),
    ("melody", "A pleasing sequence of musical notes."),
    ("mountain", "A very high natural rise of land."),
    ("notebook", "A book of blank pages for writing."),
    ("ocean", "A vast body of salt water."),
    ("orchard", "A place where fruit trees are grown."),
    ("puzzle", "A problem or game that takes thought to solve."),
    ("rainbow", "A colorful arc that can appear after rain."),
    ("rocket", "A vehicle powered to travel through space."),
    ("sakura", "The Japanese word for cherry blossom."),
    ("silver", "A shiny precious metal."),
    ("sunrise", "The time when the sun first appears in the morning."),
    ("thunder", "The loud sound heard during a storm."),
    ("turtle", "A reptile that carries a shell."),
    ("velvet", "A soft fabric with a dense, smooth pile."),
    ("volcano", "A mountain that can erupt lava and ash."),
    ("waterfall", "Water that drops over a steep edge."),
    ("whisper", "A very quiet way of speaking."),
    ("window", "An opening in a wall that lets in light."),
    ("winter", "The coldest season of the year."),
    ("zephyr", "A gentle, soft breeze."),
)

_RESERVED_WORDS = {"guess", "help", "hint", "play", "scores", "start", "stop"}
_RNG = random.SystemRandom()


def normalize_guess(value: object) -> str:
    """Normalize user input while ignoring spaces and punctuation."""
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(char for char in normalized if char.isalnum())


def scramble_word(word: str, rng=None) -> str:
    """Shuffle letters, with a deterministic rotation fallback for repeated draws."""
    rng = rng or _RNG
    letters = list(word)
    if len(letters) < 2:
        return word
    for _ in range(16):
        shuffled = letters.copy()
        rng.shuffle(shuffled)
        candidate = "".join(shuffled)
        if candidate.casefold() != word.casefold():
            return candidate
    for offset in range(1, len(letters)):
        candidate = "".join(letters[offset:] + letters[:offset])
        if candidate.casefold() != word.casefold():
            return candidate
    return word


def new_round(rng=None, now: float | None = None) -> dict:
    """Create a fresh round record; pass rng/now to make it deterministic in tests."""
    rng = rng or _RNG
    answer, clue = rng.choice(WORD_BANK)
    started_at = time.monotonic() if now is None else float(now)
    return {
        "answer": answer,
        "scrambled": scramble_word(answer, rng),
        "clue": clue,
        "hint_used": False,
        "expires_at": started_at + WORDGAME_ROUND_SECONDS,
    }


def round_expired(round_state: dict, now: float | None = None) -> bool:
    current = time.monotonic() if now is None else float(now)
    return current >= float(round_state.get("expires_at", 0))


def is_reserved_answer(word: str) -> bool:
    return normalize_guess(word) in _RESERVED_WORDS


XO_WINNING_LINES = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)


def xo_result(board: list[str | None]) -> str | None:
    """Return ``X``, ``O``, ``draw`` or ``None`` for a nine-cell XO board."""
    if len(board) != 9:
        raise ValueError("an XO board must contain exactly nine cells")
    for first, second, third in XO_WINNING_LINES:
        mark = board[first]
        if mark in {"X", "O"} and mark == board[second] == board[third]:
            return mark
    if all(cell is not None for cell in board):
        return "draw"
    return None


WORDSEEK_MAX_GUESSES = 30
WORDSEEK_MAX_RECENT = 12

# Curated common-word answer pools; each level has its own length-specific set.
# The lists are intentionally local instead of bundling a third-party dictionary.
WORDSEEK_ANSWER_BANKS = {
    4: {
        1: tuple("able bake ball bear blue book cake calm care city dark easy farm fast fish game gold good hand hope lake life love moon open rain road sing snow star tree warm wind work".split()),
        2: tuple("arch aunt bark beam bias bind bolt bulk card cave claw code coil crew curb dawn dive echo envy fame feat flax ford fuel gaze gift grit hail halo harp helm hide hive idle item jade jazz jury keen lace lava lean lime link loom luck main maze melt memo menu mild mint mode neon nook oath omen oval peer pine plan poet poem quit quiz reed reef rice ride rift robe ruby sage sail sake scar silk site size slim soil solo sour swan tide toil tour twin unit veer vibe wave wool xray yarn yawn zeal zest".split()),
        3: tuple("abet amid apex atom axel bail bane barb bide blip brim bunk bust cede chap chic coup cram daft deem deft dire dupe ebon ecru ergo fete fief flit flux fray gaff gait gape gist glib gnar hilt hulk idly jape jeer jibe jinx lilt lode loft lurk meek molt myth nape pith quip ruse shiv slew snub thud verb wilt wisp yoke".split()),
    },
    5: {
        1: tuple("apple beach bread chair dance dream earth faith field fruit ghost honey light music ocean plant quiet river smile story tiger water world zebra house night train stone cloud".split()),
        2: tuple("amber angle badge bloom brave brick cabin cedar charm craft crown eager flame gleam grace jewel lunar maple noble orbit pearl prism steam swift toast alert cider cliff crisp eagle flare frost globe grain honor ivory laser lemon medal novel olive piano quest range royal scale shine solar spice trace unity vivid wedge youth".split()),
        3: tuple("abyss adept agile amble anvil beret cairn coral delve elude fable fjord glyph havoc infer jolly knack lucid mirth oasis plaid quirk reign scion thorn viper waltz xenon brisk clout decry dirge dunce epoch frail frond gauze glean hunch idler jaunt knoll loamy niche opine pious quail snare venue weary weird yodel zesty adage bayou cower drape".split()),
    },
    6: {
        1: tuple("animal bright castle coffee dragon flower forest garden island monkey orange planet rocket silver summer winter market yellow school family friend people letter minute travel beauty window rabbit number purple walnut".split()),
        2: tuple("admire anchor breeze camera candle canvas circle copper danger desert engine fabric galaxy ginger helmet jungle kitten legend marble mirror nature palace pirate puzzle ribbon secret sunset temple tunnel velvet voyage willow wisdom".split()),
        3: tuple("abrupt abound ascent beacon cipher cosmic decree dismal elixir famine frugal garnet hazard impact jagged kindle lavish mosaic nectar ornate quarry robust serene timber unique warden zephyr zodiac quaint reform thrive".split()),
    },
}

_WORDSEEK_EXTRA_GUESSES = {
    4: frozenset("area away back come down four last near note time into just know make play side yard zero zone".split()),
    5: frozenset("about after again alarm basic began begin below carry could every first found great group large learn maybe money other place point right small sound still think three today under using value while which".split()),
    6: frozenset("almost always answer around better change child create energy health little mother should social though".split()),
}
WORDSEEK_VALID_GUESSES = {
    length: frozenset(word for words in levels.values() for word in words)
    | _WORDSEEK_EXTRA_GUESSES[length]
    for length, levels in WORDSEEK_ANSWER_BANKS.items()
}


def wordseek_level(wins: int) -> int:
    """Advance group puzzles from easy to hard after 3 and 7 solves."""
    wins = max(0, int(wins))
    return 1 if wins < 3 else 2 if wins < 7 else 3


def wordseek_answer(length: int, level: int, recent=(), rng=None, extra_words=()) -> str:
    """Choose an answer while avoiding recent words and including reviewed additions."""
    rng = rng or _RNG
    try:
        bank = WORDSEEK_ANSWER_BANKS[int(length)][int(level)]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("WordSeek supports 4-, 5-, and 6-letter levels 1–3") from exc
    additions = []
    for candidate in extra_words or ():
        word = str(candidate or "").strip().casefold()
        if len(word) == int(length) and word.isascii() and word.isalpha():
            additions.append(word)
    candidates = tuple(dict.fromkeys((*bank, *additions)))
    recent_words = set(recent)
    available = [word for word in candidates if word not in recent_words]
    return rng.choice(available or candidates)


@lru_cache(maxsize=1)
def _wordseek_dictionary() -> dict[int, frozenset[str]]:
    """Load the permissively licensed English word lists on first validation."""
    try:
        from english_words import get_english_words_set

        candidates = get_english_words_set(["web2"], alpha=True, lower=True)
    except (ImportError, OSError, ValueError):
        # Mechanics and offline tests remain usable when optional word data is
        # absent; production installs english-words via the merged requirements.
        return WORDSEEK_VALID_GUESSES
    return {
        length: frozenset(
            word
            for word in candidates
            if len(word) == length and word.isascii() and word.isalpha()
        )
        | WORDSEEK_VALID_GUESSES[length]
        for length in WORDSEEK_ANSWER_BANKS
    }


def is_wordseek_guess(word: str, length: int) -> bool:
    """Accept an ASCII dictionary word of the selected length."""
    try:
        length = int(length)
    except (TypeError, ValueError):
        return False
    if (
        not isinstance(word, str)
        or len(word) != length
        or not word.isascii()
        or not word.isalpha()
    ):
        return False
    return word.lower() in _wordseek_dictionary().get(length, ())


def wordseek_feedback(guess: str, target: str) -> tuple[str, ...]:
    """Return duplicate-safe ``correct``/``present``/``absent`` letter feedback."""
    if len(guess) != len(target):
        raise ValueError("guess and target must have the same length")
    remaining = {}
    for letter in target:
        remaining[letter] = remaining.get(letter, 0) + 1
    result = [None] * len(guess)
    for index, letter in enumerate(guess):
        if letter == target[index]:
            result[index] = "correct"
            remaining[letter] -= 1
    for index, letter in enumerate(guess):
        if result[index] is not None:
            continue
        if remaining.get(letter, 0) > 0:
            result[index] = "present"
            remaining[letter] -= 1
        else:
            result[index] = "absent"
    return tuple(result)


def wordseek_points(guesses_used: int, hints_used: int) -> int:
    """Score fast solves higher and charge five points for each hint."""
    return max(1, 30 - max(0, int(guesses_used)) - (max(0, int(hints_used)) * 5))


TRIVIA_QUESTIONS = (
    ("Which planet is known as the Red Planet?", ("Venus", "Mars", "Jupiter", "Mercury"), 1),
    ("How many sides does a hexagon have?", ("Five", "Six", "Seven", "Eight"), 1),
    ("What is the largest ocean on Earth?", ("Atlantic", "Indian", "Pacific", "Arctic"), 2),
    ("Which animal is the tallest living land animal?", ("Elephant", "Giraffe", "Camel", "Ostrich"), 1),
    ("What is the chemical symbol for gold?", ("Ag", "Au", "Gd", "Go"), 1),
    ("How many colors are traditionally named in a rainbow?", ("Five", "Six", "Seven", "Eight"), 2),
    ("Which language is primarily used to style web pages?", ("HTML", "CSS", "SQL", "JSON"), 1),
    ("What is the capital of Japan?", ("Kyoto", "Osaka", "Tokyo", "Sapporo"), 2),
    ("Which gas do plants absorb from the atmosphere?", ("Oxygen", "Nitrogen", "Carbon dioxide", "Helium"), 2),
    ("What is the square root of 144?", ("10", "11", "12", "14"), 2),
    ("Which instrument has keys, pedals, and strings?", ("Flute", "Piano", "Violin", "Drum"), 1),
    ("In which direction does the sun rise?", ("North", "South", "East", "West"), 2),
    ("What is the fastest land animal?", ("Lion", "Cheetah", "Horse", "Antelope"), 1),
    ("Which continent contains the Sahara Desert?", ("Asia", "Africa", "Europe", "Australia"), 1),
    ("How many minutes are there in two hours?", ("100", "110", "120", "140"), 2),
)

DICE_GAME_SPECS = {
    "dart": {"emoji": "🎯", "label": "Darts", "hit_at": 4},
    "bowl": {"emoji": "🎳", "label": "Bowling", "hit_at": 4},
    "basket": {"emoji": "🏀", "label": "Basketball", "hit_at": 3},
    "football": {"emoji": "⚽", "label": "Football", "hit_at": 3},
}


def trivia_question(rng=None, recent=()) -> tuple[int, tuple[str, tuple[str, ...], int]]:
    """Choose a trivia item without repeating the last few questions if possible."""
    rng = rng or _RNG
    recent_ids = set(recent)
    available = [index for index in range(len(TRIVIA_QUESTIONS)) if index not in recent_ids]
    index = rng.choice(available or list(range(len(TRIVIA_QUESTIONS))))
    return index, TRIVIA_QUESTIONS[index]


def dice_game_success(game: str, value: int) -> bool:
    spec = DICE_GAME_SPECS.get(game)
    if spec is None:
        return False
    try:
        return int(value) >= int(spec["hit_at"])
    except (TypeError, ValueError):
        return False
