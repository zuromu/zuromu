from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import devlog


class DevlogHelperTests(unittest.TestCase):
    def test_title_of_heading_and_fallback(self) -> None:
        self.assertEqual(
            devlog.title_of("## Subheading\n# Real Title\nbody", "m1.md"),
            "Real Title",
        )
        self.assertEqual(
            devlog.title_of("no heading here", "m1-physics-sandbox.md"),
            "m1 physics sandbox",
        )

    def test_title_of_ignores_comments_in_code_blocks(self) -> None:
        for fence in ("```", "~~~"):
            code = f"{fence}sh\n# install it first\npip install pygame\n{fence}\n"
            with self.subTest(fence=fence, heading=True):
                self.assertEqual(devlog.title_of(f"{code}# Real Title\n", "m2.md"), "Real Title")
            with self.subTest(fence=fence, heading=False):
                self.assertEqual(devlog.title_of(f"## Setup\n{code}", "m2-court.md"), "m2 court")

    def test_title_of_only_closes_a_code_block_with_its_own_fence(self) -> None:
        for name, code in {
            "one line": "```pip install pygame```\n",
            "longer fence": "````md\n```sh\n# not this\n```\n# or this\n````\n",
            "other fence": "~~~md\n```sh\n# not this\n~~~\n",
        }.items():
            with self.subTest(name):
                self.assertEqual(devlog.title_of(f"{code}# Real Title\n", "m2.md"), "Real Title")

    def test_title_of_skips_blank_headings(self) -> None:
        # a blank title would be a link nobody can see or click
        self.assertEqual(devlog.title_of("# \n\nStill writing this one.\n", "m2-court.md"), "m2 court")
        self.assertEqual(devlog.title_of("# \n# M2: Court\n", "m2-court.md"), "M2: Court")

    def test_nice_date_converts_to_jakarta(self) -> None:
        self.assertEqual(devlog.nice_date(None), "")
        # 20:00 UTC on Oct 24 is 03:00 WIB on Oct 25
        self.assertEqual(devlog.nice_date("2026-10-24T20:00:00Z"), ", Oct 25, 2026")

    def test_render_empty_order_and_bracket_escaping(self) -> None:
        self.assertEqual(devlog.render([]), "- nothing yet")
        posts = [
            {"title": "Older", "url": "https://example.com/1", "repo": "swish-rl", "date": "2026-10-25T10:00:00Z"},
            {"title": "M2 [draft]", "url": "https://example.com/2", "repo": "swish-rl", "date": "2026-11-20T10:00:00Z"},
        ]
        rendered = devlog.render(posts)
        self.assertEqual(
            rendered,
            "- [M2 (draft)](https://example.com/2) in swish-rl, Nov 20, 2026\n"
            "- [Older](https://example.com/1) in swish-rl, Oct 25, 2026",
        )


class DevlogIoTests(unittest.TestCase):
    def test_update_readme_replaces_block_and_detects_no_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(
                "top\n<!-- devlog:start -->\nold\n<!-- devlog:end -->\nbottom\n",
                encoding="utf-8",
            )
            with mock.patch.object(devlog, "README", readme):
                self.assertTrue(devlog.update_readme("- new"))
                self.assertEqual(
                    readme.read_text(encoding="utf-8"),
                    "top\n<!-- devlog:start -->\n- new\n<!-- devlog:end -->\nbottom\n",
                )
                self.assertFalse(devlog.update_readme("- new"))

    def test_update_readme_exits_without_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text("no markers\n", encoding="utf-8")
            with mock.patch.object(devlog, "README", readme):
                with self.assertRaises(SystemExit):
                    devlog.update_readme("- new")

    def test_fetch_posts_filters_entries_and_picks_earliest_commit(self) -> None:
        responses = [
            {
                "repository": {
                    "url": "https://github.com/zuromu/swish-rl",
                    "defaultBranchRef": {"name": "main"},
                    "object": {
                        "entries": [
                            {"name": "notes.txt", "object": {"text": "skip"}},
                            {"name": "images.md", "object": {}},
                            {"name": "m1.md", "object": {"text": "# M1: Physics\n"}},
                        ]
                    },
                }
            },
            {
                "repository": {
                    "defaultBranchRef": {
                        "target": {
                            "history": {
                                "nodes": [
                                    {"committedDate": "2026-10-27T10:00:00Z"},
                                    {"committedDate": "2026-10-25T10:00:00Z"},
                                ]
                            }
                        }
                    }
                }
            },
        ]

        with mock.patch.object(devlog, "graphql", side_effect=responses):
            posts = devlog.fetch_posts("tok")

        self.assertEqual(posts, [{
            "title": "M1: Physics",
            "url": "https://github.com/zuromu/swish-rl/blob/main/docs/devlog/m1.md",
            "repo": "swish-rl",
            "date": "2026-10-25T10:00:00Z",
        }])

    def test_fetch_posts_reads_every_page_of_history(self) -> None:
        def history_page(dates: list[str], next_cursor: str | None) -> dict:
            return {"repository": {"defaultBranchRef": {"target": {"history": {
                "nodes": [{"committedDate": d} for d in dates],
                "pageInfo": {"hasNextPage": next_cursor is not None, "endCursor": next_cursor},
            }}}}}

        responses = [
            {"repository": {
                "url": "https://github.com/zuromu/swish-rl",
                "defaultBranchRef": {"name": "main"},
                "object": {"entries": [{"name": "m1.md", "object": {"text": "# M1\n"}}]},
            }},
            history_page(["2026-11-20T10:00:00Z"], "cursor-1"),
            history_page(["2026-10-25T10:00:00Z"], None),
        ]

        with mock.patch.object(devlog, "graphql", side_effect=responses) as fake:
            posts = devlog.fetch_posts("tok")

        self.assertEqual(posts[0]["date"], "2026-10-25T10:00:00Z")
        self.assertEqual(fake.call_args_list[2].args[1]["after"], "cursor-1")

    def test_fetch_posts_escapes_file_names_in_links(self) -> None:
        name = "m2 court (v2) #1.md"
        responses = [
            {"repository": {
                "url": "https://github.com/zuromu/swish-rl",
                "defaultBranchRef": {"name": "main"},
                "object": {"entries": [{"name": name, "object": {"text": "# M2\n"}}]},
            }},
            {"repository": {"defaultBranchRef": {"target": {"history": {
                "nodes": [{"committedDate": "2026-11-20T10:00:00Z"}],
            }}}}},
        ]

        with mock.patch.object(devlog, "graphql", side_effect=responses) as fake:
            posts = devlog.fetch_posts("tok")

        self.assertEqual(posts[0]["url"], "https://github.com/zuromu/swish-rl/blob/main/docs/devlog/"
                                          "m2%20court%20%28v2%29%20%231.md")
        # the history query needs the real name, or it finds no commits and the date goes missing
        self.assertEqual(fake.call_args_list[1].args[1]["path"], f"docs/devlog/{name}")

    def test_fetch_posts_skips_private_or_missing_repo(self) -> None:
        class FakeResponse:
            def __init__(self, payload: dict) -> None:
                self.raw = io.BytesIO(json.dumps(payload).encode())

            def read(self) -> bytes:
                return self.raw.read()

            def __enter__(self) -> FakeResponse:
                return self

            def __exit__(self, *args) -> None:
                return None

        payloads = [
            {
                "data": {"repository": None},
                "errors": [{"type": "NOT_FOUND", "path": ["repository"], "message": "Could not resolve"}],
            },
            {
                "data": {
                    "repository": {
                        "url": "https://github.com/zuromu/swish-rl",
                        "defaultBranchRef": {"name": "main"},
                        "object": {
                            "entries": [
                                {"name": "m1.md", "object": {"text": "# M1: Physics\n"}},
                            ]
                        },
                    }
                }
            },
            {
                "data": {
                    "repository": {
                        "defaultBranchRef": {
                            "target": {
                                "history": {
                                    "nodes": [{"committedDate": "2026-10-25T10:00:00Z"}]
                                }
                            }
                        }
                    }
                }
            },
        ]

        sources = [("private-repo", "docs/devlog"), ("swish-rl", "docs/devlog")]
        with mock.patch.object(devlog, "SOURCES", sources), \
             mock.patch("urllib.request.urlopen", side_effect=[FakeResponse(p) for p in payloads]):
            posts = devlog.fetch_posts("tok")

        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["repo"], "swish-rl")
        self.assertEqual(posts[0]["title"], "M1: Physics")

    def test_fetch_posts_skips_binary_blobs_empty_trees_and_null_commits(self) -> None:
        responses = [
            # empty repo with no default branch
            {
                "repository": {
                    "url": "https://github.com/zuromu/unborn",
                    "defaultBranchRef": None,
                    "object": {"entries": []},
                }
            },
            # empty tree / non-tree object (entries is None)
            {
                "repository": {
                    "url": "https://github.com/zuromu/empty-tree",
                    "defaultBranchRef": {"name": "main"},
                    "object": {"entries": None},
                }
            },
            # repo with a binary .md blob, an empty .md file, and a normal post
            {
                "repository": {
                    "url": "https://github.com/zuromu/swish-rl",
                    "defaultBranchRef": {"name": "main"},
                    "object": {
                        "entries": [
                            {"name": "binary.md", "object": {"text": None}},
                            {"name": "empty.md", "object": {"text": ""}},
                            {"name": "m1.md", "object": {"text": "# M1: Physics\n"}},
                        ]
                    },
                }
            },
            # empty.md has a missing history target
            {"repository": {"defaultBranchRef": {"target": None}}},
            # m1.md history includes a null commit node
            {
                "repository": {
                    "defaultBranchRef": {
                        "target": {
                            "history": {
                                "nodes": [None, {"committedDate": "2026-10-25T10:00:00Z"}],
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                            }
                        }
                    }
                }
            },
        ]

        sources = [("unborn", "docs/devlog"), ("empty-tree", "docs/devlog"), ("swish-rl", "docs/devlog")]
        with mock.patch.object(devlog, "SOURCES", sources), \
             mock.patch.object(devlog, "graphql", side_effect=responses):
            posts = devlog.fetch_posts("tok")

        self.assertEqual(posts, [
            {
                "title": "empty",
                "url": "https://github.com/zuromu/swish-rl/blob/main/docs/devlog/empty.md",
                "repo": "swish-rl",
                "date": None,
            },
            {
                "title": "M1: Physics",
                "url": "https://github.com/zuromu/swish-rl/blob/main/docs/devlog/m1.md",
                "repo": "swish-rl",
                "date": "2026-10-25T10:00:00Z",
            },
        ])


class DevlogMainTests(unittest.TestCase):
    def test_main_demo_prints_list_and_leaves_readme_alone(self) -> None:
        stdout = io.StringIO()
        with mock.patch.object(sys, "argv", ["devlog.py", "--demo"]), \
             mock.patch.object(devlog, "update_readme") as update_mock, \
             contextlib.redirect_stdout(stdout):
            devlog.main()

        update_mock.assert_not_called()
        lines = stdout.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("- [M2: Court, hoop and shooting]"))

    def test_main_requires_token(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(sys, "argv", ["devlog.py"]):
            with self.assertRaises(SystemExit) as ctx:
                devlog.main()
        self.assertIn("GITHUB_TOKEN", str(ctx.exception))

    def test_main_fetches_writes_readme_and_reports(self) -> None:
        posts = [{"title": "M1", "url": "https://example.com/1", "repo": "swish-rl",
                  "date": "2026-10-25T10:00:00Z"}]
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(f"intro\n{devlog.START}\nold\n{devlog.END}\noutro\n", encoding="utf-8")
            outputs = []
            for _ in range(2):  # the second run changes nothing
                stdout = io.StringIO()
                with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "tok"}), \
                     mock.patch.object(sys, "argv", ["devlog.py"]), \
                     mock.patch.object(devlog, "README", readme), \
                     mock.patch.object(devlog, "fetch_posts", return_value=posts) as fetch_mock, \
                     contextlib.redirect_stdout(stdout):
                    devlog.main()
                fetch_mock.assert_called_once_with("tok")
                outputs.append(stdout.getvalue())

            text = readme.read_text(encoding="utf-8")

        self.assertIn("- [M1](https://example.com/1) in swish-rl, Oct 25, 2026", text)
        self.assertNotIn("old", text)
        self.assertTrue(text.startswith("intro\n") and text.endswith("outro\n"))
        self.assertEqual(outputs[0], "found 1 devlog posts, README updated\n")
        self.assertEqual(outputs[1], "found 1 devlog posts, README already up to date\n")


if __name__ == "__main__":
    unittest.main()
