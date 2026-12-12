"""What CAO's patched Codex detector makes of the footer codex-cli 0.177.3 draws.

    python3 -m unittest discover -s tests

The Dockerfile patches `_compute_tui_footer_cutoff` by string replacement, and its
assert only proves the replacement still applies. Unpatched, a finished turn read IDLE
and every Codex step sat out its 900 s budget (agents-swarm#33), which no build shows.
The frames are `tmux capture-pane` output of codex-cli 0.177.3 at start, under the
spinner and after the reply.

CAO lives in the image, not on the host: there this file runs itself inside `cao:dev`,
and skips when Docker or the image is missing.
"""
import os
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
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


@unittest.skipIf(CodexProvider is not None, "already inside the image")
class InImage(unittest.TestCase):
    def test_footer_tests_pass_inside_the_image(self):
        try:
            found = subprocess.run(["docker", "image", "inspect", IMAGE],
                                   capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            found = False
        if not found:
            self.skipTest("no %s image: run ./cao up" % IMAGE)
        run = subprocess.run(
            ["docker", "run", "--rm", "-v", HERE + ":/t:ro", "--entrypoint", "python", IMAGE,
             "-m", "unittest", "discover", "-s", "/t", "-p", "test_codex_footer.py"],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("skipped=3", run.stderr)


if __name__ == "__main__":
    unittest.main()
