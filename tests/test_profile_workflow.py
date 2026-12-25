"""Checks where a profile refresh starts from, and that a failed neofetch card does not stop the rest of it."""

from __future__ import annotations

import re
import subprocess
import textwrap
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "profile.yml"


def step(name: str) -> str:
    """The text of one step, from its name up to the next step."""
    text = WORKFLOW.read_text(encoding="utf-8")
    return re.split(r"\n      - ", text.split(f"- name: {name}\n", 1)[1])[0]


class CheckoutTests(unittest.TestCase):
    def test_a_refresh_that_waited_starts_from_the_newest_main(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        checkout = re.split(r"\n      - ", text.split("- uses: actions/checkout@", 1)[1])[0]
        self.assertRegex(checkout, r"(?m)^          ref: main$")


class CardFailureTests(unittest.TestCase):
    def test_card_failure_lets_the_other_steps_run(self) -> None:
        card = step("Draw the neofetch card")
        self.assertIn("        id: card\n", card)
        self.assertIn("        continue-on-error: true\n", card)

    def test_a_stuck_card_leaves_time_for_the_rest(self) -> None:
        # when the whole job runs out of time it gets cancelled, and nothing is committed
        job = re.search(r"(?m)^    timeout-minutes: (\d+)$", WORKFLOW.read_text(encoding="utf-8"))
        card = re.search(r"(?m)^        timeout-minutes: (\d+)$", step("Draw the neofetch card"))
        self.assertIsNotNone(card, "the card step has no time limit of its own")
        self.assertLessEqual(int(card.group(1)), int(job.group(1)) / 2)

    def test_a_stuck_city_leaves_time_for_the_commit(self) -> None:
        # it's the last step before the commit, so a stuck one would lose everything drawn before it
        job = re.search(r"(?m)^    timeout-minutes: (\d+)$", WORKFLOW.read_text(encoding="utf-8"))
        card = re.search(r"(?m)^        timeout-minutes: (\d+)$", step("Draw the neofetch card"))
        city = re.search(r"(?m)^        timeout-minutes: (\d+)$", step("Draw the 3D city"))
        self.assertIsNotNone(city, "the city step has no time limit of its own")
        self.assertLess(int(card.group(1)) + int(city.group(1)), int(job.group(1)))

    def test_the_commit_still_runs_when_every_step_that_asks_github_is_stuck(self) -> None:
        # when GitHub is slow it's slow for all of them, so their limits have to fit in the job together
        text = WORKFLOW.read_text(encoding="utf-8")
        names = re.findall(r"^      - name: (.+)$", text, re.MULTILINE)
        waiting = [name for name in names if "GITHUB_TOKEN:" in step(name)]
        self.assertEqual(len(waiting), 4)
        total = 0
        for name in waiting:
            limit = re.search(r"(?m)^        timeout-minutes: (\d+)$", step(name))
            self.assertIsNotNone(limit, f"{name!r} has no time limit of its own")
            total += int(limit.group(1))
        job = re.search(r"(?m)^    timeout-minutes: (\d+)$", text)
        self.assertLessEqual(total + 3, int(job.group(1)))  # 3 minutes for the setup, the tests and the commit

    def test_run_still_fails_after_the_commit(self) -> None:
        names = re.findall(r"^      - name: (.+)$", WORKFLOW.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual(names[-2:], ["Commit what changed", "Fail the run if the card was not drawn"])

        last = step(names[-1])
        # outcome, because conclusion says success when a step has continue-on-error
        self.assertIn("        if: steps.card.outcome == 'failure'\n", last)
        script = textwrap.dedent(last.split("        run: |\n", 1)[1])
        self.assertNotEqual(subprocess.run(["bash", "-e", "-c", script], capture_output=True).returncode, 0)

    def test_broken_scripts_still_stop_everything(self) -> None:
        for name in ("Check the scripts compile", "Run the script tests"):
            with self.subTest(step=name):
                self.assertNotIn("continue-on-error", step(name))


if __name__ == "__main__":
    unittest.main()
