"""What's still inside Mirage itself, with no skills added (GLOSSARY: core)."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def value(file, name):
    """A module-level list's value, read from the source (starting Mirage just for this would be a lot)."""
    for node in ast.parse((ROOT / file).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return node.value
    raise AssertionError(f"{file} has no {name}")


class BuiltinsTest(unittest.TestCase):
    def test_only_the_core_is_built_in(self):
        groups = [g[0] for g in ast.literal_eval(value("commands.py", "BUILTIN_GROUPS"))]
        self.assertEqual(groups, ["mirage", "memory", "time", "quiet", "greetings"])
        shown = re.search(r"^const CORE = \[(.*?)\];", (ROOT / "web" / "app.js").read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(sorted(re.findall(r'"(\w+)"', shown)), sorted(groups))  # the Skills page lists them all

    def test_no_command_belongs_to_a_group_that_is_gone(self):
        src = (ROOT / "commands.py").read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r'\bon\("(\w+)"\)', src))), ["greetings", "memory", "mirage", "quiet", "time"])

    def test_the_brain_has_no_roblox_tool(self):
        self.assertNotIn("roblox_studio", [t.elts[0].value for t in value("brains.py", "TOOL_SPECS").elts])


if __name__ == "__main__":
    unittest.main()
