"""Runs the workflow steps that push to main or reply to a shot, when GitHub cannot be reached at first or a free throw lands meanwhile."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
STEPS = (("free-throw.yml", "Take the shot and push the scoreboard"), ("profile.yml", "Commit what changed"))
REPLY_STEPS = ("Reply and close the issue", "Say so if the shot did not go through")

# writes down every call, and fails as many fetches and pulls as $FAILS says
GIT = """#!/bin/sh
echo "$1" >> calls
case "$1" in
  fetch|pull) test "$(grep -cE 'fetch|pull' calls)" -gt "$FAILS" ;;
  diff) exit 1 ;; # there is something to commit
esac
"""

# "gh issue comment" and "gh issue close" each fail as many times as $FAILS says. writes down the ones that worked
GH = """#!/bin/sh
echo "$2" >> tries
test "$(grep -c "$2" tries)" -gt "$FAILS" && echo "$2" >> calls
"""

# real git, but someone else's shot lands right before the first push
RACING_GIT = """#!/bin/sh
if [ "$1" = push ] && [ ! -e "$RIVAL/pushed" ]; then
  touch "$RIVAL/pushed"
  "$REAL_GIT" -C "$RIVAL" push -q origin main || exit 1
fi
exec "$REAL_GIT" "$@"
"""


def run_block(workflow: str, name: str) -> str:
    """The shell script of one step."""
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    step = re.split(r"\n      - ", text.split(f"- name: {name}\n", 1)[1])[0]
    return textwrap.dedent(step.split("        run: |\n", 1)[1])


def run_step(workflow: str, name: str, fails: int) -> tuple[int, list[str]]:
    """Exit code of a step whose first fetches or pulls fail, and the git commands it ran."""
    with tempfile.TemporaryDirectory() as tmp:
        for command, script in (("git", GIT), ("python3", "#!/bin/sh\n"), ("sleep", "#!/bin/sh\n")):
            path = Path(tmp) / command
            path.write_text(script, encoding="utf-8")
            path.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "FAILS": str(fails), "ISSUE": "1"}
        # GitHub runs a step's script with bash -e
        result = subprocess.run(["bash", "-e", "-c", run_block(workflow, name)], cwd=tmp, env=env,
                                capture_output=True)
        return result.returncode, (Path(tmp) / "calls").read_text(encoding="utf-8").split()


def run_reply(name: str, fails: int, reply: bool = True) -> tuple[int, list[str]]:
    """Exit code of a step that answers the issue, and what it got done there."""
    with tempfile.TemporaryDirectory() as tmp:
        for command, script in (("gh", GH), ("sleep", "#!/bin/sh\n")):
            path = Path(tmp) / command
            path.write_text(script, encoding="utf-8")
            path.chmod(0o755)
        calls, reply_file = Path(tmp) / "calls", Path(tmp) / "reply.md"
        calls.touch()
        if reply:
            reply_file.write_text("Swish!", encoding="utf-8")
        env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "FAILS": str(fails), "ISSUE": "1",
               "REPLY_FILE": str(reply_file), "GITHUB_REPOSITORY": "someone/repo"}
        result = subprocess.run(["bash", "-e", "-c", run_block("free-throw.yml", name)], cwd=tmp, env=env,
                                capture_output=True)
        return result.returncode, calls.read_text(encoding="utf-8").split()


class PushRetryTests(unittest.TestCase):
    def test_retries_when_github_cannot_be_reached_at_first(self) -> None:
        for workflow, name in STEPS:
            with self.subTest(workflow=workflow):
                code, calls = run_step(workflow, name, fails=2)
                self.assertEqual(code, 0)
                self.assertEqual(calls.count("push"), 1)

    def test_fails_without_pushing_when_github_stays_unreachable(self) -> None:
        for workflow, name in STEPS:
            with self.subTest(workflow=workflow):
                code, calls = run_step(workflow, name, fails=99)
                self.assertNotEqual(code, 0)
                self.assertNotIn("push", calls)


class ReplyRetryTests(unittest.TestCase):
    def test_replies_once_and_closes_when_github_cannot_be_reached_at_first(self) -> None:
        for name in REPLY_STEPS:
            with self.subTest(step=name):
                self.assertEqual(run_reply(name, fails=2), (0, ["comment", "close"]))

    def test_fails_and_leaves_the_issue_open_when_github_stays_unreachable(self) -> None:
        for name in REPLY_STEPS:
            with self.subTest(step=name):
                code, calls = run_reply(name, fails=99)
                self.assertNotEqual(code, 0)
                self.assertEqual(calls, [])

    def test_says_nothing_when_there_is_no_reply(self) -> None:
        self.assertEqual(run_reply("Reply and close the issue", fails=0, reply=False), (0, []))


class TwoShotsAtOnceTests(unittest.TestCase):
    """The shot step, with real git and the real script, when another shot is pushed first."""

    def test_both_shots_count_when_another_one_lands_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
            for who in ("AUTHOR", "COMMITTER"):
                env |= {f"GIT_{who}_NAME": "test", f"GIT_{who}_EMAIL": "test@example.com"}

            def git(where: str, *args: str) -> str:
                return subprocess.run(["git", *args], cwd=root / where, env=env, check=True,
                                      capture_output=True, text=True).stdout

            git(".", "init", "-q", "--bare", "-b", "main", "origin.git")
            git(".", "init", "-q", "-b", "main", "alice")
            git("alice", "remote", "add", "origin", "../origin.git")
            (root / "alice/scripts").mkdir()
            shutil.copy(ROOT / "scripts/freethrow.py", root / "alice/scripts")
            (root / "alice/README.md").write_text("<!-- freethrow:start -->\n<!-- freethrow:end -->\n", encoding="utf-8")
            git("alice", "add", "-A")
            git("alice", "commit", "-qm", "start")
            git("alice", "push", "-q", "origin", "main")
            git(".", "clone", "-q", "origin.git", "bob")

            # alice's shot is ready, and goes out while bob's is being taken
            subprocess.run([sys.executable, "scripts/freethrow.py", "shoot"], cwd=root / "alice", check=True,
                           capture_output=True, env={**env, "TITLE": "shoot 7", "SHOOTER": "alice", "ISSUE": "1"})
            git("alice", "add", "-A", "data", "dist", "README.md")
            git("alice", "commit", "-qm", "shot 1")

            (root / "bin").mkdir()
            for command, script in (("git", RACING_GIT), ("sleep", "#!/bin/sh\n")):
                (root / "bin" / command).write_text(script, encoding="utf-8")
                (root / "bin" / command).chmod(0o755)
            block = run_block("free-throw.yml", "Take the shot and push the scoreboard")
            result = subprocess.run(["bash", "-e", "-c", block], cwd=root / "bob", capture_output=True, text=True,
                                    env={**env, "PATH": f"{root / 'bin'}{os.pathsep}{env['PATH']}",
                                         "REAL_GIT": shutil.which("git"), "RIVAL": str(root / "alice"),
                                         "TITLE": "shoot 5", "SHOOTER": "bob", "ISSUE": "2",
                                         "REPLY_FILE": str(root / "reply.md")})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / "alice/pushed").exists(), "the other shot never got in between")

            shots = json.loads(git("origin.git", "show", "main:data/free-throws.json"))["shots"]
            self.assertEqual([(s["issue"], s["shooter"], s["power"]) for s in shots], [(1, "alice", 7), (2, "bob", 5)])
            self.assertEqual(git("origin.git", "ls-tree", "--name-only", "main", "dist/").split(),
                             ["dist/shot-2-dark.svg", "dist/shot-2-light.svg"])
            readme = git("origin.git", "show", "main:README.md")
            self.assertIn("[alice]", readme)
            self.assertIn("[bob]", readme)
            self.assertIn("out of 2", (root / "reply.md").read_text(encoding="utf-8"))


class FreeThrowDuringRefreshTests(unittest.TestCase):
    """The refresh commit step, with real git, after it redrew the picture of shot 2."""

    def refresh(self, new_shot: bool, *, race: bool = False,
                refresh_card: bool = True, had_shot: bool = True, city: tuple[str, ...] = ()) -> dict[str, str]:
        """What main has in dist/ after the refresh."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
            for who in ("AUTHOR", "COMMITTER"):
                env |= {f"GIT_{who}_NAME": "test", f"GIT_{who}_EMAIL": "test@example.com"}

            def git(where: str, *args: str) -> str:
                return subprocess.run(["git", *args], cwd=root / where, env=env, check=True,
                                      capture_output=True, text=True).stdout

            def write(where: str, files: dict[str, str]) -> None:
                for name, text in files.items():
                    (root / where / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / where / name).write_text(text, encoding="utf-8")

            git(".", "init", "-q", "--bare", "-b", "main", "origin.git")
            git(".", "init", "-q", "-b", "main", "shooter")
            git("shooter", "remote", "add", "origin", "../origin.git")
            initial = {"README.md": "hi", "data/free-throws.json": "2 shots", "dist/card.svg": "old"}
            if had_shot:
                initial["dist/shot-2-dark.svg"] = "old"
            initial |= {f"dist/{name}": "old" for name in city}
            write("shooter", initial)
            git("shooter", "add", "-A")
            git("shooter", "commit", "-qm", "start")
            git("shooter", "push", "-q", "origin", "main")
            git(".", "clone", "-q", "origin.git", "refresh")
            updates = {"dist/shot-2-dark.svg": "redrawn"}
            if refresh_card:
                updates["dist/card.svg"] = "new"
            updates |= {f"profile-3d-contrib/{name}": "new" for name in city}
            write("refresh", updates)
            if new_shot:
                shot_path = root / "shooter/dist/shot-2-dark.svg"
                if shot_path.exists():
                    shot_path.unlink()
                write("shooter", {"data/free-throws.json": "3 shots", "dist/shot-3-dark.svg": "shot 3"})
                git("shooter", "add", "-A")
                git("shooter", "commit", "-qm", "shot")
                if not race:
                    git("shooter", "push", "-q", "origin", "main")

            write("bin", {"sleep": "#!/bin/sh\n"})
            (root / "bin/sleep").chmod(0o755)
            run_env = {**env, "PATH": f"{root / 'bin'}{os.pathsep}{env['PATH']}"}
            if race:
                write("bin", {"git": RACING_GIT})
                (root / "bin/git").chmod(0o755)
                run_env |= {"REAL_GIT": shutil.which("git"), "RIVAL": str(root / "shooter")}
            result = subprocess.run(["bash", "-e", "-c", run_block("profile.yml", "Commit what changed")],
                                    cwd=root / "refresh", capture_output=True, text=True, env=run_env)
            self.assertEqual(result.returncode, 0, result.stderr)
            if race:
                self.assertTrue((root / "shooter/pushed").exists(), "the new shot never raced the refresh")
            names = git("origin.git", "ls-tree", "--name-only", "main", "dist/").split()
            return {name: git("origin.git", "show", f"main:{name}") for name in names}

    def test_redrawn_picture_is_pushed(self) -> None:
        self.assertEqual(self.refresh(new_shot=False),
                         {"dist/card.svg": "new", "dist/shot-2-dark.svg": "redrawn"})

    def test_new_shot_wins_over_the_redrawn_picture(self) -> None:
        self.assertEqual(self.refresh(new_shot=True),
                         {"dist/card.svg": "new", "dist/shot-3-dark.svg": "shot 3"})

    def test_new_shot_wins_when_pushed_during_refresh_push(self) -> None:
        self.assertEqual(self.refresh(new_shot=True, race=True),
                         {"dist/card.svg": "new", "dist/shot-3-dark.svg": "shot 3"})

    def test_new_shot_wins_when_only_the_shot_picture_was_redrawn(self) -> None:
        self.assertEqual(self.refresh(new_shot=True, race=True, refresh_card=False),
                         {"dist/card.svg": "old", "dist/shot-3-dark.svg": "shot 3"})

    def test_new_shot_wins_over_newly_drawn_missing_picture(self) -> None:
        self.assertEqual(self.refresh(new_shot=True, had_shot=False),
                         {"dist/card.svg": "new", "dist/shot-3-dark.svg": "shot 3"})

    def test_new_city_replaces_the_one_the_readme_shows(self) -> None:
        # a city that doesn't make it into dist/ fails nothing, the profile would just keep showing the old one
        settings = json.loads((ROOT / "scripts/city-colors.json").read_text(encoding="utf-8"))
        city = tuple(setting["fileName"] for setting in settings)
        shown = re.findall(r'"dist/(city-[^"]+)"', (ROOT / "README.md").read_text(encoding="utf-8"))
        # only the names matter here, the README is free to stop showing a city
        self.assertLessEqual(set(shown), set(city))
        self.assertEqual(self.refresh(new_shot=False, city=city),
                         {"dist/card.svg": "new", "dist/shot-2-dark.svg": "redrawn",
                          **{f"dist/{name}": "new" for name in city}})


if __name__ == "__main__":
    unittest.main()
