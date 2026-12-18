"""The scan helpers read the project's code, never `.specify/` or the
evidence dir.

The fixture is a small Python/FastAPI project with a Java/Maven project
planted under `.specify/extensions/x/`, the shape spec-kit gives an
installed extension that ships a sample repo. Before the shared scan scope,
detect-stack reported Java/Maven for such a project.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "python"))

import detect_stack as ds  # noqa: E402
import find_secrets as fs  # noqa: E402
import git_churn as gc  # noqa: E402
import list_manifests as lm  # noqa: E402
import parse_coverage as pc  # noqa: E402
import scan_scope  # noqa: E402

HAS_GIT = shutil.which("git") is not None
AWS_KEY = "AKIAIOSFODNN7EXAMPLE"   # AWS's documented example key

PROJECT = {
    "pyproject.toml": '[project]\nname = "shop"\ndependencies = ["fastapi>=0.110"]\n',
    "app/main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
    "app/routers/items.py": "def list_items():\n    return []\n",
    "tests/test_main.py": "def test_ok():\n    assert True\n",
    # A product folder that happens to be called `evidence`: still scanned.
    "src/claims/evidence/model.py": 'db_password = "Zq9xW2vKt7"\n',
}
PLANTED = {
    ".specify/extensions/x/pom.xml": "<project><artifactId>demo</artifactId></project>\n",
    ".specify/extensions/x/Jenkinsfile": "pipeline { stages { stage('t') { steps { sh 'mvn -B verify' } } } }\n",
    ".specify/extensions/x/package.json": '{"name": "x"}\n',
    ".specify/extensions/x/config.py": f'key = "{AWS_KEY}"\n',
    "evidence/qa/package.json": '{"name": "evidence"}\n',
    "evidence/security/x.py": f'key = "{AWS_KEY}"\n',
    "evidence/discovery/Copied.java": "class Copied {}\n",
}
for i in range(8):   # outnumber the Python files, as a real sample does
    PLANTED[f".specify/extensions/x/src/main/java/A{i}.java"] = f"class A{i} {{}}\n"


def write(root, files):
    for rel, text in files.items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-scope-")).resolve()
        write(self.root, PROJECT)
        write(self.root, PLANTED)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)


class DetectStack(Fixture):
    def test_python_project_is_not_read_as_java(self):
        project = ds.detect(self.root)["project"]
        self.assertEqual(project["primary_languages"], ["python"])
        self.assertNotIn("java", project["language_file_counts"])
        self.assertEqual([m["path"] for m in project["package_manifests"]], ["pyproject.toml"])
        self.assertNotIn("jenkins", [c.lower() for c in project["ci_platforms"]])
        self.assertFalse(project["has_frontend"])

    def test_no_candidate_comes_from_brownkit_folders(self):
        text = json.dumps(ds.detect(self.root)["candidates"])
        self.assertNotIn(".specify", text)
        self.assertNotIn("mvn", text)
        self.assertNotIn("evidence/", text.replace("src/claims/evidence/", ""))

    def test_language_count_includes_nested_evidence_folder(self):
        counts = ds.detect(self.root)["project"]["language_file_counts"]
        self.assertEqual(counts["python"], 4)   # app x2, tests, claims model, nothing else

    def test_evidence_dir_flag_moves_the_exclusion(self):
        write(self.root, {"docs/bk-evidence/pom.xml": "<project/>\n"})
        default = [m["path"] for m in ds.detect(self.root)["project"]["package_manifests"]]
        self.assertIn("docs/bk-evidence/pom.xml", default)
        moved = [m["path"] for m in ds.detect(self.root, "docs/bk-evidence")["project"]["package_manifests"]]
        self.assertNotIn("docs/bk-evidence/pom.xml", moved)
        self.assertIn("evidence/qa/package.json", moved)   # no longer BrownKit's
        absolute = ds.detect(self.root, str(self.root / "docs/bk-evidence"))["project"]["package_manifests"]
        self.assertNotIn("docs/bk-evidence/pom.xml", [m["path"] for m in absolute])


SAMPLE = ROOT / "docs" / "examples" / "sample-repo"


@unittest.skipUnless(SAMPLE.is_dir(), "sample repo not in this checkout")
class InstalledSampleRepo(unittest.TestCase):
    """BrownKit's own Java/Maven sample, where spec-kit installs it."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="brownkit-installed-")).resolve()
        write(self.root, {k: v for k, v in PROJECT.items() if not k.startswith("src/")})
        shutil.copytree(SAMPLE, self.root / ".specify/extensions/brownkit/docs/examples/sample-repo")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_detect_stack_sees_python_only(self):
        project = ds.detect(self.root)["project"]
        self.assertEqual(project["primary_languages"], ["python"])
        self.assertEqual([m["path"] for m in project["package_manifests"]], ["pyproject.toml"])
        self.assertEqual(project["coverage_report_candidates"], [])
        self.assertNotIn(".specify", json.dumps(ds.detect(self.root)["candidates"]))

    def test_other_helpers_see_nothing_of_it(self):
        self.assertEqual([m["path"] for m in lm.list_manifests(self.root)], ["pyproject.toml"])
        self.assertEqual(fs.scan(self.root)["findings"], [])


class ListManifests(Fixture):
    def test_only_the_project_manifest(self):
        self.assertEqual([m["path"] for m in lm.list_manifests(self.root)], ["pyproject.toml"])


class FindSecrets(Fixture):
    def test_no_finding_under_specify_or_evidence(self):
        files = sorted({f["file"].replace(os.sep, "/") for f in fs.scan(self.root)["findings"]})
        self.assertEqual(files, ["src/claims/evidence/model.py"])

    def test_build_output_folders_are_scanned_dependencies_are_not(self):
        # Committed deployment config under build/ and vendored code are
        # real leaks; installed dependencies and caches are not the project.
        line = f'aws_key = "{AWS_KEY}"\n'
        write(self.root, {
            "build/code/docker-compose.yml": f"services:\n  api:\n    environment:\n      - KEY={AWS_KEY}\n",
            "vendor/lib/config.py": line,
            "dist/settings.py": line,
            "bin/deploy.sh": line,
            "out/app.json": json.dumps({"key": AWS_KEY}),
            "node_modules/pkg/config.js": line.replace(".py", ""),
            ".venv/lib/site.py": line,
            "__pycache__/x.py": line,
        })
        files = {f["file"].replace(os.sep, "/") for f in fs.scan(self.root)["findings"]}
        for found in ("build/code/docker-compose.yml", "vendor/lib/config.py", "dist/settings.py",
                      "bin/deploy.sh", "out/app.json"):
            self.assertIn(found, files)
        for skipped in ("node_modules/pkg/config.js", ".venv/lib/site.py", "__pycache__/x.py"):
            self.assertNotIn(skipped, files)

    def test_manifest_helpers_still_skip_build_output(self):
        write(self.root, {"build/code/package.json": "{}", "vendor/lib/pyproject.toml": ""})
        self.assertEqual([m["path"] for m in lm.list_manifests(self.root)], ["pyproject.toml"])
        manifests = ds.detect(self.root)["project"]["package_manifests"]
        self.assertEqual([m["path"] for m in manifests], ["pyproject.toml"])


class ScanScope(unittest.TestCase):
    def test_rules(self):
        ev = ("evidence",)
        self.assertTrue(scan_scope.is_brownkit((".specify", "x"), ev))
        self.assertTrue(scan_scope.is_brownkit(("apps", "web", ".specify", "x"), ev))
        self.assertTrue(scan_scope.is_brownkit(("evidence", "qa", "x.json"), ev))
        self.assertFalse(scan_scope.is_brownkit(("src", "evidence", "x.py"), ev))
        self.assertFalse(scan_scope.is_brownkit(("evidence-tools", "x.py"), ev))

    def test_evidence_dir_outside_or_at_root_excludes_nothing(self):
        root = Path(tempfile.gettempdir()) / "proj"
        self.assertEqual(scan_scope.evidence_parts(root, "../elsewhere"), ())
        self.assertEqual(scan_scope.evidence_parts(root, "."), ())
        self.assertEqual(scan_scope.evidence_parts(root, ""), ())
        self.assertEqual(scan_scope.evidence_parts(root, "./out\\ev"), ("out", "ev"))

    def test_rel_parts_of_absolute_paths(self):
        root = Path(tempfile.gettempdir()) / "proj"
        self.assertEqual(scan_scope.rel_parts(str(root / ".specify" / "a.py"), root), (".specify", "a.py"))
        self.assertEqual(scan_scope.rel_parts("./app\\main.py"), ("app", "main.py"))


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


@unittest.skipUnless(HAS_GIT, "git not available")
class GitChurn(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="brownkit-churn-")).resolve()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "t")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def commit(self, *paths):
        for p in paths:
            path = self.repo / p
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("x\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "c")

    def test_brownkit_paths_are_not_counted(self):
        self.commit("app/main.py")
        self.commit("app/main.py", "evidence/a.md")
        self.commit("evidence/a.md", "evidence/b.md")     # a BrownKit run's commit
        self.commit(".specify/extensions/x/a.txt")
        self.commit("app/routers/items.py", "app/models.py")
        result = gc.compute_churn(self.repo, 6)
        self.assertEqual({f["path"]: f["commits"] for f in result["files"]},
                         {"app/main.py": 2, "app/routers/items.py": 1, "app/models.py": 1})
        self.assertEqual(result["total_commits"], 3)   # commits, not paths
        self.assertEqual(result["excluded_paths"], 3)
        self.assertEqual(result["repo_median"], 1)

    def test_root_in_a_subfolder_anchors_the_evidence_dir_there(self):
        self.commit("svc/app.py", "svc/evidence/a.md", "evidence/ops.md")
        result = gc.compute_churn(self.repo / "svc", 6)
        # svc/evidence is the project's evidence dir; the top-level
        # evidence/ is outside --root and not BrownKit's.
        self.assertEqual(sorted(f["path"] for f in result["files"]), ["evidence/ops.md", "svc/app.py"])


class ParseCoverage(Fixture):
    def report(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_cobertura_drops_brownkit_files_and_recomputes_totals(self):
        lines = lambda hits: "".join(f'<line number="{i + 1}" hits="{h}"/>' for i, h in enumerate(hits))
        path = self.report("coverage.xml", f"""<?xml version="1.0"?>
<coverage><packages><package name="app"><classes>
  <class filename="app/main.py"><lines>{lines([1, 1, 1, 0])}</lines></class>
  <class filename=".specify/extensions/x/scripts/python/a.py"><lines>{lines([0] * 10)}</lines></class>
  <class filename="evidence/qa/x.py"><lines>{lines([0] * 6)}</lines></class>
</classes></package></packages></coverage>""")
        result = pc.exclude_brownkit_files(pc._parse_cobertura(path), self.root, "evidence")
        self.assertEqual(result["excluded_files"], 2)
        self.assertEqual([f["path"] for p in result["packages"] for f in p["files"]], ["app/main.py"])
        self.assertEqual(result["totals"]["line_rate"], 0.75)
        self.assertEqual(result["packages"][0]["line_rate"], 0.75)

    def test_istanbul_absolute_paths_and_branch_rate(self):
        def rec(stmts, branches):
            return {"statementMap": {str(i): {"start": {"line": i + 1}} for i in range(len(stmts))},
                    "s": {str(i): h for i, h in enumerate(stmts)}, "b": {"0": branches}}
        path = self.report("coverage-final.json", json.dumps({
            str(self.root / "web/app.js"): rec([1, 1, 0, 0], [1, 0]),
            str(self.root / ".specify/extensions/x/tool.js"): rec([0] * 8, [0, 0, 0, 0]),
        }))
        result = pc.exclude_brownkit_files(pc._parse_istanbul(path), self.root, "evidence")
        self.assertEqual(result["excluded_files"], 1)
        self.assertEqual(result["totals"], {"line_rate": 0.5, "branch_rate": 0.5})
        files = [f for p in result["packages"] for f in p["files"]]
        self.assertTrue(all("_br" not in f for f in files))

    def test_nothing_excluded_leaves_the_report_as_parsed(self):
        path = self.report("coverage.xml", """<?xml version="1.0"?>
<coverage><packages><package name="app"><classes>
  <class filename="app/main.py"><lines><line number="1" hits="1"/><line number="2" hits="0"/></lines></class>
</classes></package></packages></coverage>""")
        parsed = pc._parse_cobertura(path)
        expected = json.loads(json.dumps(parsed))
        for p in expected["packages"]:
            for f in p["files"]:
                f.pop("_br")
        result = pc.exclude_brownkit_files(parsed, self.root, "evidence")
        self.assertEqual(result.pop("excluded_files"), 0)
        self.assertEqual(result, expected)

    def test_cli_takes_root_and_evidence_dir(self):
        path = self.report("coverage.xml", """<?xml version="1.0"?>
<coverage><packages><package name="p"><classes>
  <class filename="app/main.py"><lines><line number="1" hits="1"/></lines></class>
  <class filename="bk/qa/x.py"><lines><line number="1" hits="0"/></lines></class>
</classes></package></packages></coverage>""")
        out = subprocess.run([sys.executable, str(ROOT / "scripts/python/parse_coverage.py"),
                              "--report", str(path), "--root", str(self.root), "--evidence-dir", "bk"],
                             capture_output=True, text=True, check=True).stdout
        result = json.loads(out)
        self.assertEqual((result["excluded_files"], result["totals"]["line_rate"]), (1, 1.0))


if __name__ == "__main__":
    unittest.main()
