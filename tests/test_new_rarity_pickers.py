"""New rarities must be selectable, not just present in the catalog."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAIFU = ROOT / "waifu/aoiwaifu"


def literal(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(node for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
    return ast.literal_eval(node.value)


def load_picker(path, name, rarity_map):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    scope = {"rarity_map": rarity_map, "rarity_emoji_id": lambda rarity: rarity,
             "InlineKeyboardMarkup": lambda rows: rows,
             "premium_button": lambda label, **kwargs: (label, kwargs.get("callback_data"))}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class NewRarityPickerTests(unittest.TestCase):
    def test_admin_upload_and_update_pickers_include_both_new_ids(self):
        rarities = literal(WAIFU / "unit/aoi_rarity.py", "rarity_map")
        for file, function, prefix in (("admin/upload.py", "_upload_rarity_keyboard", "gupload:token:rarity:"),
                                       ("admin/update.py", "_rarity_keyboard", "gunp:rarity:token:")):
            with self.subTest(picker=function):
                picker = load_picker(WAIFU / file, function, rarities)
                buttons = [button for row in picker("token") for button in row]
                for rarity_id in (12, 13, 19):
                    self.assertTrue(any(rarities[rarity_id] in label and callback == f"{prefix}{rarity_id}"
                                        for label, callback in buttons))
