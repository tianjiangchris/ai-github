import importlib.util
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


def load_module(name):
    path = os.path.join(os.path.dirname(__file__), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mcp_jobs = load_module("mcp_jobs")
build_jobs = load_module("build_jobs")
run_videos = load_module("run_videos")
build_video_nodes = load_module("build_video_nodes")


class FailureIsolationTests(unittest.TestCase):
    def test_asset_failures_are_not_put_back_by_retry(self):
        with tempfile.TemporaryDirectory() as project:
            jobs_path = os.path.join(project, "_jobs", "p2.json")
            os.makedirs(os.path.dirname(jobs_path))
            mcp_jobs.save(jobs_path, {"jobs": [
                {"job_id": "p2:C001-1", "sid": "C001-1", "type": "char", "state": "failed",
                 "error_kind": "other", "attempts": 1},
                {"job_id": "p2:S001-1", "sid": "S001-1", "type": "scene", "state": "failed",
                 "error_kind": "other", "attempts": 1},
            ]})
            mcp_jobs.cmd_retry(SimpleNamespace(jobs=jobs_path))
            states = {j["job_id"]: j["state"] for j in mcp_jobs.load(jobs_path)["jobs"]}
            self.assertEqual(states["p2:C001-1"], "failed")
            self.assertEqual(states["p2:S001-1"], "pending")

    def test_done_nodes_treats_failed_and_skipped_as_resolved(self):
        with tempfile.TemporaryDirectory() as project:
            jobs_dir = os.path.join(project, "_jobs")
            os.makedirs(jobs_dir)
            build_jobs.jsave(os.path.join(jobs_dir, "p2.json"), {"jobs": [
                {"job_id": "p2:C001-1", "sid": "C001-1", "state": "failed", "error": "generation failed"},
                {"job_id": "p2:S001-1", "sid": "S001-1", "state": "skipped", "error": "blocked"},
                {"job_id": "p2:P001-1", "sid": "P001-1", "state": "done", "node_id": "node-p"},
            ]})
            self.assertEqual(build_jobs.done_nodes(project, "p2", "full"), {"P001-1": "node-p"})

    def test_full_scope_only_includes_never_attempted_trial_jobs(self):
        self.assertEqual(
            build_jobs.full_scope_sids({"C001-1", "C001-2", "C001-3", "C001-4", "C001-5"}, [
                {"sid": "C001-1", "state": "done", "attempts": 1},
                {"sid": "C001-2", "state": "failed", "attempts": 1},
                {"sid": "C001-3", "state": "pending", "attempts": 0},
                {"sid": "C001-4", "state": "submitting", "attempts": 1},
                {"sid": "C001-5", "state": "pending", "attempts": 1},
            ]),
            {"C001-3"},
        )

    def test_failed_character_refine_does_not_fall_back_to_design_sheet(self):
        with tempfile.TemporaryDirectory() as project:
            jobs_dir = os.path.join(project, "_jobs")
            os.makedirs(jobs_dir)
            with open(os.path.join(jobs_dir, "p2.json"), "w", encoding="utf-8") as f:
                build_video_nodes.json.dump({"jobs": [{"sid": "C001-1", "node_id": "p2-sheet", "state": "done"}]}, f)
            with open(os.path.join(jobs_dir, "trial_p3a.json"), "w", encoding="utf-8") as f:
                build_video_nodes.json.dump({"jobs": [{"sid": "C001-1", "job_id": "p3a:C001-1", "state": "failed"}]}, f)
            with open(os.path.join(project, "_nodemap.json"), "w", encoding="utf-8") as f:
                build_video_nodes.json.dump({"C001-1": "p2-sheet"}, f)
            assets, _ = build_video_nodes.asset_nodes(project)
            self.assertNotIn("C001-1", assets)

    def test_video_retry_default_is_zero(self):
        import inspect
        source = inspect.getsource(run_videos.main)
        self.assertIn('default=0, choices=[0, 1, 2]', source)

    def test_video_running_predecessor_is_not_treated_as_failed_dependency(self):
        jobs = {(1, "G01"): {"after": None}, (1, "G02"): {"after": "G01"}}
        self.assertEqual(run_videos.dependency_skips(jobs, set()), set())

    def test_missing_asset_isolates_group_chain_without_network(self):
        with tempfile.TemporaryDirectory() as project:
            os.makedirs(os.path.join(project, "_jobs"))
            os.makedirs(os.path.join(project, "01_总表"))
            with open(os.path.join(project, "01_总表", "assets.json"), "w", encoding="utf-8") as f:
                build_video_nodes.json.dump({"assets": []}, f)
            os.makedirs(os.path.join(project, "_jobs", "storyboard"))
            with open(os.path.join(project, "_jobs", "storyboard", "EP01.groups.json"), "w", encoding="utf-8") as f:
                build_video_nodes.json.dump({"groups": [
                    {"g": "G01", "shots": [1, 1], "scene": "1-1", "beat": "1-1", "seconds": 10},
                    {"g": "G02", "shots": [2, 2], "scene": "1-1", "beat": "1-1", "seconds": 10},
                    {"g": "G03", "shots": [3, 3], "scene": "1-2", "beat": "1-2", "seconds": 10}]}, f)
            blocks = [
                {"g": "G01", "a": 1, "b": 1, "dur": 10, "scene": "1-1", "prompt": "G01", "default_name": "one"},
                {"g": "G02", "a": 2, "b": 2, "dur": 10, "scene": "1-1", "prompt": "{{G01}}", "default_name": "two"},
                {"g": "G03", "a": 3, "b": 3, "dur": 10, "scene": "1-2", "prompt": "G03", "default_name": "three"}]
            args = SimpleNamespace(group=None, name=[], only="", attach_voices=False,
                verify=False, dry=True, y0=3800, allow_missing_voice=False)
            video = {"model": "mock", "resolution": "720p", "ratio": "16:9", "sound": "on", "modeType": "mixed2video", "count": 1}
            with patch.object(build_video_nodes, "parse_director", return_value=blocks), \
                 patch.object(build_video_nodes, "asset_nodes", return_value=({}, {})), \
                 patch.object(build_video_nodes, "seg_refs", return_value={"G01": ["C001-1"]}), \
                 patch.object(build_video_nodes, "plan_nodes", return_value={}), \
                 patch.object(build_video_nodes, "add_voices", return_value=[]), \
                 patch.object(build_video_nodes, "run", side_effect=AssertionError("network forbidden")), \
                 patch("builtins.print") as output:
                with patch.object(build_video_nodes, "resolve_node", return_value=None):
                    build_video_nodes.do_ep(project, 1, args, video, "real")
            lines = "\n".join(str(x) for x in output.call_args_list)
            self.assertIn("G01", lines)
            self.assertIn("G02", lines)
            self.assertIn("共 1 组", lines)

    def test_build_dependency_isolation_keeps_independent_scene(self):
        blocks = [{"g": "G01", "after": None}, {"g": "G02", "after": "G01"},
                  {"g": "G03", "after": "G02"}, {"g": "G04", "after": None}]
        self.assertEqual(build_video_nodes.dependent_groups(blocks, {"G01"}), {"G01", "G02", "G03"})

    def test_video_downstream_of_failed_node_is_marked_skipped(self):
        self.assertEqual(
            run_videos.dependency_skips(
                {(1, "G01"): {"after": None}, (1, "G02"): {"after": "G01"},
                 (1, "G03"): {"after": "G02"}, (2, "G01"): {"after": None}},
                {(1, "G02")},
            ),
            {(1, "G03")},
        )


if __name__ == "__main__":
    unittest.main()
