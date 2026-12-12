"""What CAO's patched Codex detector makes of the footer codex-cli 0.177.3 draws.

    python3 -m unittest discover -s tests

The Dockerfile patches `_compute_tui_footer_cutoff` by string replacement, and its
assert only proves the replacement still applies. Unpatched, a finished turn read IDLE
and every Codex step sat out its 900 s budget (agents-swarm#33), which no build shows.
The frames are `tmux capture-pane` output of codex-cli 0.177.3 at start, under the
spinner and after the reply.

CAO lives in the image, not on the host: there this file runs itself inside `cao:dev`,
and skips when Docker or the image is missing. An image built before the Dockerfile's
footer step was last edited is a failure, not a pass on the old patch: run ./cao up.
"""
import os
import re
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DOCKERFILE = os.path.join(os.path.dirname(HERE), "Dockerfile")
FRAMES = os.path.join(HERE, "fixtures", "codex-0.177.3")
IMAGE = "cao:dev"

try:
    from cli_agent_orchestrator.providers.codex import CodexProvider
except ImportError:
    CodexProvider = None


def frame(name):
    with open(os.path.join(FRAMES, name + ".txt"), encoding="utf-8") as f:
        return f.read().splitlines()


def provider():
    # No terminal behind it: only the text detectors are under test.
    p = CodexProvider.__new__(CodexProvider)
    p._initialized = False
    p.shell_baseline = None
    p._resolve_native_status = lambda output: None
    p._resolve_buffer = lambda output: output
    return p


@unittest.skipIf(CodexProvider is None, "CAO is not installed here: see InImage")
class Footer(unittest.TestCase):
    def status(self, lines):
        return provider().get_status_from_screen(lines).value

    def test_a_turn_reads_idle_then_processing_then_completed(self):
        self.assertEqual([self.status(frame(n)) for n in ("idle", "processing", "completed")],
                         ["idle", "processing", "completed"])

    def test_one_more_row_of_footer_chrome_still_reads_completed(self):
        # One row is all the slack there is: CAO looks for the composer in the last
        # IDLE_PROMPT_TAIL_LINES (5) lines, and 0.177.3 already puts it fourth from the end.
        lines = frame("completed")
        last = max(i for i, line in enumerate(lines) if line.strip())
        lines.insert(last, lines[last - 1])  # a second status row
        self.assertEqual(self.status(lines), "completed")

    def test_the_reply_does_not_end_with_the_rule_above_the_composer(self):
        # The saved pane is 50 rows with the turn at the top; a pane a review has filled
        # ends at the footer, and that is where CAO looks for it.
        pane = "\n".join(frame("completed")).rstrip()
        reply = provider().extract_last_message_from_script(pane)
        self.assertIn("done", reply)
        self.assertNotIn("─", reply)

    def test_nor_does_it_carry_the_footer_once_the_task_has_scrolled_away(self):
        # A long turn pushes the "› <task>" line out of what CAO captures, and extraction
        # then starts from the last "•" instead of from the task.
        lines = [line for line in frame("completed") if not line.startswith("› Run")]
        reply = provider().extract_last_message_from_script("\n".join(lines).rstrip())
        self.assertIn("done", reply)
        self.assertNotIn("─", reply)
        self.assertNotIn("Ask Codex", reply)

    def test_a_reply_that_reads_like_a_footer_comes_back_whole(self):
        # "N% left" is how CAO knows a status bar, so the cutoff lands inside this reply;
        # with no composer after it, that is not a footer to stop at.
        for tail in ("\n›", ""):
            pane = "• Backup finished.\n  Only 5% left on disk. Cleanup failed." + tail
            reply = provider().extract_last_message_from_script(pane)
            self.assertEqual(reply, "Backup finished.\n  Only 5% left on disk. Cleanup failed.")

    def test_so_does_one_that_quotes_a_prompt(self):
        # Reply lines are indented; the composer is not.
        for quoted in ("  ❯ df -h /", "  › Cleanup step"):
            body = "Backup finished.\n  Only 5% left on disk.\n" + quoted + "\n  Cleanup failed."
            self.assertEqual(provider().extract_last_message_from_script("• " + body), body)

    def test_an_empty_composer_between_rules_is_a_footer_too(self):
        pane = ("• done\n────────\n›\n────────\n"
                "  GPT-6.3-Astra low · ~/workspace\n  ? for shortcuts")
        self.assertEqual(provider().extract_last_message_from_script(pane), "done")

    def test_the_footer_never_moves_the_end_past_an_earlier_empty_prompt(self):
        pane = ("• done\n›\nSession closed.\n────\n› Ask Codex to do anything\n────\n"
                "  GPT-6.3-Astra low · ~/workspace\n  ? for shortcuts")
        self.assertEqual(provider().extract_last_message_from_script(pane), "done")

    def test_only_a_prompt_in_column_0_is_the_composer(self):
        # The same pane twice, apart from the indent of the "›" line under the rule.
        pane = "• Backup finished.\n────\n%s› some quoted line\n  cleanup done · ~/workspace"
        extract = provider().extract_last_message_from_script
        self.assertEqual(extract(pane % ""), "Backup finished.")
        self.assertEqual(extract(pane % "  "), (pane % "  ")[2:])


def footer_step():
    """The Dockerfile's footer step as `docker history` records it: one line."""
    with open(DOCKERFILE, encoding="utf-8") as f:
        steps = re.findall(r"^RUN (python -c '(?:.*\\\n)*.*)$", f.read(), re.M)
    (step,) = [s for s in steps if "footer_start_idx" in s]
    return step.replace("\\\n", "")


@unittest.skipIf(CodexProvider is not None, "already inside the image")
class InImage(unittest.TestCase):
    def docker(self, *args):
        return subprocess.run(("docker",) + args, capture_output=True, text=True, timeout=300)

    def test_footer_tests_pass_inside_the_image(self):
        try:
            found = self.docker("image", "inspect", IMAGE).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            found = False
        if not found:
            self.skipTest("no %s image: run ./cao up" % IMAGE)
        history = self.docker("history", "--no-trunc", "--format", "{{.CreatedBy}}", IMAGE)
        self.assertIn(footer_step(), history.stdout,
                      "%s was not built from this Dockerfile's footer step: run ./cao up" % IMAGE)
        # Only Footer, and every one of its tests: a CAO that no longer imports skips
        # them all and unittest still exits 0.
        run = self.docker("run", "--rm", "-v", HERE + ":/t:ro", "--entrypoint", "python", IMAGE,
                          "-m", "unittest", "discover", "-s", "/t", "-p", "test_codex_footer.py",
                          "-k", ".Footer.")
        self.assertEqual(run.returncode, 0, run.stderr)
        expected = len(unittest.defaultTestLoader.getTestCaseNames(Footer))
        self.assertIn("Ran %d tests" % expected, run.stderr)
        self.assertNotIn("skipped", run.stderr)


if __name__ == "__main__":
    unittest.main()
