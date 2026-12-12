"""What `cao` says when the Codex probe fails on a container older than the checkout.

    python3 -m unittest discover -s tests

`cao` changes on `git pull` and the container only on `./cao up`, so a probe naming a
model the old codex-cli rejects used to be reported as a dead login (agents-swarm#33).
probe_failed and codex_stale are cut out of the script and run under its own shell
options, with `docker` replaced by a function: HAVE is the version the container
reports, and an empty HAVE makes `codex --version` fail.
"""
import os
import re
import subprocess
import tempfile
import unittest

CAO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cao")
with open(CAO) as f:
    _SRC = f.read()
FUNCTIONS = "\n".join(re.search(r"^%s\(\) \{.*?^\}$" % name, _SRC, re.S | re.M).group(0)
                      for name in ("codex_stale", "probe_failed"))
SCRIPT = """set -euo pipefail
C=cao
docker() {
  case "$*" in
    *"codex --version"*) [ -n "$HAVE" ] || return 127; echo "codex-cli $HAVE" ;;
  esac
}
%s
false || probe_failed codex chatgpt.com
""" % FUNCTIONS


class CodexStale(unittest.TestCase):
    def said(self, have):
        with tempfile.TemporaryDirectory() as cwd:
            with open(os.path.join(cwd, "docker-compose.yml"), "w") as f:
                f.write('    build:\n      args:\n        CODEX_VERSION: "0.177.3"\n')
            run = subprocess.run(["bash", "-c", SCRIPT], cwd=cwd, capture_output=True,
                                 text=True, timeout=30, env={**os.environ, "HAVE": have})
        self.assertEqual(run.returncode, 1)
        return run.stderr

    def test_same_version_blames_the_login(self):
        self.assertIn("codex is not logged in", self.said("0.177.3"))

    def test_older_container_says_to_rebuild(self):
        said = self.said("0.157.1")
        self.assertIn("codex-cli 0.157.1", said)
        self.assertIn("run ./cao up", said)
        self.assertNotIn("not logged in", said)

    def test_unreadable_version_still_gets_a_diagnosis(self):
        self.assertIn("codex is not logged in", self.said(""))


if __name__ == "__main__":
    unittest.main()
