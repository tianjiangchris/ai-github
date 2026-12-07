import importlib.util
import os
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from io import StringIO
import json


def load_module():
    path = os.path.join(os.path.dirname(__file__), "scene_library.py")
    spec = importlib.util.spec_from_file_location("scene_library", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scene_library = load_module()


class SceneLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_lib, self.old_index = scene_library.LIB, scene_library.INDEX
        scene_library.LIB = self.tmp.name
        scene_library.INDEX = os.path.join(self.tmp.name, "index.json")
        os.makedirs(scene_library.LIB, exist_ok=True)
        self.source = os.path.join(self.tmp.name, "source.png")
        with open(self.source, "wb") as f:
            f.write(b"offline-scene-image")

    def tearDown(self):
        scene_library.LIB, scene_library.INDEX = self.old_lib, self.old_index
        self.tmp.cleanup()

    def args(self, **overrides):
        values = dict(file=self.source, source_url="https://example.invalid/scene",
                      authorization="unknown", tag=["车内", "狭小空间"], view="后排斜视",
                      structure="前排座椅 + 后排长椅", limitation=["不可代表方向盘位置"])
        values.update(overrides)
        return Namespace(**values)

    def test_add_copies_source_and_records_unknown_rights_and_metadata(self):
        with open(self.source, "rb") as f:
            original = f.read()
        scene_library.add(self.args())
        item = scene_library.load_index()["items"][0]
        with open(self.source, "rb") as f:
            self.assertEqual(f.read(), original)
        self.assertTrue(os.path.isfile(os.path.join(scene_library.LIB, item["file"])))
        self.assertEqual(item["authorization"], "unknown")
        self.assertEqual(item["source_url"], "https://example.invalid/scene")
        self.assertEqual(item["tags"], ["车内", "狭小空间"])
        self.assertEqual(item["view"], "后排斜视")
        self.assertEqual(item["limitations"], ["不可代表方向盘位置"])
        self.assertEqual(len(item["sha256"]), 64)

    def test_add_deduplicates_by_sha256(self):
        scene_library.add(self.args())
        before = scene_library.load_index()
        scene_library.add(self.args(source_url="https://example.invalid/duplicate"))
        after = scene_library.load_index()
        self.assertEqual(len(after["items"]), 1)
        self.assertEqual(after, before)

    def test_search_matches_tags_and_view(self):
        scene_library.add(self.args())
        args = Namespace(query="车内,狭小空间", view="后排斜视", structure="座椅")
        output = StringIO()
        with redirect_stdout(output):
            scene_library.search(args)
        self.assertEqual(len(json.loads(output.getvalue())), 1)

    def test_build_jobs_loads_only_approved_project_copy_with_matching_hash(self):
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "build_jobs.py")
        spec = importlib.util.spec_from_file_location("scene_build_jobs_test", path)
        build_jobs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_jobs)
        with tempfile.TemporaryDirectory() as project:
            os.makedirs(os.path.join(project, "_jobs"))
            copy = os.path.join(project, "scene-reference.png")
            with open(copy, "wb") as f:
                f.write(b"project-copy")
            import hashlib
            sha = hashlib.sha256(b"project-copy").hexdigest()
            manifest = {"scenes": {"S001": {"approved": True, "project_copy": "scene-reference.png",
                "sha256": sha, "library_id": "scene-test", "node_id": "image-node",
                "source_url": "https://example.invalid/scene", "authorization": "unknown",
                "view": "正面", "structure": "房间结构", "limitations": ["仅构图参考"],
                "purpose": "场景正面参考", "selection_reason": "空间布局相近"}}}
            with open(os.path.join(project, "_jobs", "scene_reference_manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            ref = build_jobs.scene_library_ref(project, "S001")
            self.assertEqual(ref, {"name": "图库:scene-test", "node_id": "image-node"})
            with open(path, encoding="utf-8") as f:
                source = f.read()
            self.assertIn('refs = [plan_ref(s["sid"])]  # 平面图始终是强制参考', source)
            self.assertIn('"source_url", "authorization", "view", "structure", "limitations", "purpose", "selection_reason"', source)
            self.assertIn("refs.append(library_ref)", source)
            manifest["scenes"]["S001"]["approved"] = False
            with open(os.path.join(project, "_jobs", "scene_reference_manifest.json"), "w", encoding="utf-8") as f:
                json.dump(manifest, f)
            with self.assertRaises(SystemExit):
                build_jobs.scene_library_ref(project, "S001")

    def test_mirror_is_explicitly_not_a_build_jobs_feature(self):
        path = os.path.join(os.path.dirname(__file__), "build_jobs.py")
        with open(path, encoding="utf-8") as f:
            source = f.read()
        self.assertNotIn("mirror", source.lower())


if __name__ == "__main__":
    unittest.main()
