import os
import re
import string
import struct
import tempfile
import unittest

from sdcontroller import i18n, steam

SOURCES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sdcontroller")


class Texts(unittest.TestCase):
    def test_translations_have_the_same_fields(self):
        def fields(value):
            return sorted(name for _, name, _, _ in string.Formatter().parse(value) if name)

        for lang, texts in i18n.TEXTS.items():
            self.assertEqual(texts.keys(), i18n.ENGLISH.keys())
            for key, value in texts.items():
                self.assertTrue(value, (lang, key))
                self.assertEqual(fields(value), fields(i18n.ENGLISH[key]), (lang, key))

    def test_every_key_used_exists(self):
        used = set()
        for name in os.listdir(SOURCES):
            if name.endswith(".py"):
                with open(os.path.join(SOURCES, name), encoding="utf-8") as f:
                    used |= set(re.findall(r'\b(?:message|Problem|text)\("(\w+)"', f.read()))
        self.assertLessEqual(used, i18n.ENGLISH.keys())
        self.assertGreater(len(used), 20)

    def test_errors(self):
        self.assertEqual(i18n.describe(i18n.Problem("bad_request"))["key"], "bad_request")
        self.assertEqual(i18n.text(i18n.describe(OSError(5, "I/O"))), "[Errno 5] I/O")

    def test_language(self):
        with tempfile.TemporaryDirectory() as home:
            os.mkdir(home + "/.steam")
            with open(home + "/.steam/registry.vdf", "w") as f:
                f.write('"Steam"\n{\n\t"language"\t\t"russian"\n}\n')
            for expected, environ in (
                ("en", {}), ("en", {"LANG": "C.UTF-8"}), ("de", {"LANG": "de_AT.UTF-8"}),
                ("fr", {"LANG": "de_DE", "LC_ALL": "fr_FR"}), ("en", {"LANG": "sv_SE.UTF-8"}),
                ("ru", {"LANG": "en_US.UTF-8", "XDG_CURRENT_DESKTOP": "gamescope"}),
            ):
                self.assertEqual(i18n.language(environ, home), expected, environ)
        self.assertEqual(i18n.language({"LANG": "pl_PL", "SteamGamepadUI": "1"}, "/none"), "pl")


class Library(unittest.TestCase):
    def test_artwork_goes_to_our_entry_only(self):
        def entry(number, app_id, exe):
            return (b"\0%d\0\x02appid\0" % number + struct.pack("<I", app_id) + b"\x01AppName\0x\0"
                    + b"\x01Exe\0" + exe + b"\0\0tags\0\x08\x08")

        data = (b"\0shortcuts\0" + entry(0, 5, b'"/usr/bin/other"')
                + entry(1, 3228810677, b'"/opt/steamdeck-controller/sdcontroller-cli"') + b"\x08\x08")
        with tempfile.TemporaryDirectory() as root:
            config = os.path.join(root, "userdata", "42", "config")
            os.makedirs(config + "/grid")
            with open(config + "/shortcuts.vdf", "wb") as f:
                f.write(data)
            with open(config + "/grid/3228810677_hero.jpg", "wb") as f:
                f.write(b"chosen by the user")
            entries = steam.shortcuts(root)
            self.assertEqual([app_id for _, app_id in entries], [3228810677])
            steam.add_artwork(entries)
            self.assertEqual(sorted(os.listdir(config + "/grid")),
                             ["3228810677.png", "3228810677_hero.jpg", "3228810677_logo.png",
                              "3228810677p.png"])
