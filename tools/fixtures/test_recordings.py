"""Offline boundary checks for the generator and its de-identification step."""
import copy
import json
import unittest

if __package__:
    from .build import FixtureError, compare, unique
    from .project import OUTPUT, project, verify_png
else:
    from build import FixtureError, compare, unique
    from project import OUTPUT, project, verify_png


class Recordings(unittest.TestCase):
    def setUp(self):
        self.original = (OUTPUT / "inputs" / "B11.enet").read_bytes()
        self.template = json.loads(self.original, object_pairs_hook=unique)

    def test_projection_omits_extra_fields(self):
        source = self.template
        source["projectId"] = "ignored-project"
        parts = {}
        for number, part in enumerate(reversed(list(source["components"].values()))):
            uid = f"ignored-key-{number}"
            part["props"]["Unique ID"] = uid
            part["props"]["Description"] = "ignored-description"
            part["ignored-property"] = True
            part["pinInfoMap"]["1"]["ignored-property"] = True
            parts[uid] = part
        source["components"] = parts
        self.assertEqual(project(source, "B11", {}), self.original)

    def test_identity_change_stops_projection(self):
        known = {}
        project(self.template, "B11", known)
        source = json.loads((OUTPUT / "inputs" / "A01.enet").read_bytes())
        components = source["components"]
        part = components.pop(next(iter(components)))
        part["props"]["Unique ID"] = "changed"
        components["changed"] = part
        with self.assertRaises(FixtureError):
            project(source, "A01", known)

    def test_unknown_label_stops_projection(self):
        part = next(iter(self.template["components"].values()))
        part["pinInfoMap"]["1"]["net"] = "unreviewed-text"
        with self.assertRaises(FixtureError):
            project(self.template, "B11", {})

    def test_duplicate_json_keys_stop_replay(self):
        with self.assertRaises(FixtureError):
            json.loads('{"version":"2.0.0","version":"2.0.0"}', object_pairs_hook=unique)

    def test_first_save_uid_exception_is_narrow(self):
        saved = copy.deepcopy(self.template)
        for part in saved["components"].values():
            part["props"]["Unique ID"] = ""
        compare(saved, self.template, "B11")
        with self.assertRaises(FixtureError):
            compare(saved, self.template, "A01")
        row = next(iter(saved["components"].values()))
        row["pinInfoMap"]["1"]["net"] = "changed"
        with self.assertRaises(FixtureError):
            compare(saved, self.template, "B11")

    def test_png_rejects_metadata_and_truncation(self):
        png = (OUTPUT / "schematics" / "B11.png").read_bytes()
        verify_png(png)
        for broken in (png[:-1], png.replace(b"IDAT", b"tEXt", 1), png + b"extra"):
            with self.assertRaises(FixtureError):
                verify_png(broken)


if __name__ == "__main__":
    unittest.main()
