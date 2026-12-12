"""What `cao` says when the Codex probe fails on a container older than the checkout.

    python3 -m unittest discover -s tests

`cao` changes on `git pull` and the container only on `./cao up`, so a probe naming a
model the old codex-cli rejects used to be reported as a dead login (agents-swarm#33).
probe_failed and codex_stale are cut out of the script and run under its own shell
options, with `docker` replaced by a function: HAVE is the version the container
reports, and an empty HAVE makes `codex --version` fail, printing SAID first if set.

`./cao status` makes the same comparison on the host and hands the result to the script
it runs in the container. That case is cut out too and run with a `docker` on PATH that
runs the inner script here, among stand-ins for what it calls; `timeout` fails, so both
probes do.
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
    *"codex --version"*) [ -n "$HAVE" ] || { echo "$SAID"; return 126; }; echo "codex-cli $HAVE" ;;
  esac
}
%s
false || probe_failed codex chatgpt.com
""" % FUNCTIONS


class CodexStale(unittest.TestCase):
    def said(self, have, said=""):
        with tempfile.TemporaryDirectory() as cwd:
            with open(os.path.join(cwd, "docker-compose.yml"), "w") as f:
                f.write('    build:\n      args:\n        CODEX_VERSION: "0.177.3"\n')
            run = subprocess.run(["bash", "-c", SCRIPT], cwd=cwd, capture_output=True,
                                 text=True, timeout=30,
                                 env={**os.environ, "HAVE": have, "SAID": said})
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

    def test_a_failed_exec_that_complains_on_stdout_is_not_a_version(self):
        said = self.said("", "OCI runtime exec failed: exec failed: unable to start")
        self.assertIn("codex is not logged in", said)
        self.assertNotIn("run ./cao up", said)


def _assignment(name):
    return re.search(r"^%s='.*?'$" % name, _SRC, re.S | re.M).group(0)


STATUS = """set -euo pipefail
C=cao
%s
%s
case status in
%s
esac
""" % ("\n".join(_assignment(n) for n in ("PROBE_CLAUDE", "PROBE_CODEX", "CODEX_HOST")),
       re.search(r"^codex_stale\(\) \{.*?^\}$", _SRC, re.S | re.M).group(0),
       re.search(r"^  status\)\n.*?;;$", _SRC, re.S | re.M).group(0))
# `docker compose exec -T [-e K=V] cao <command>`: the version, or the command run here.
DOCKER = """#!/bin/bash
[ "${2:-}" = exec ] || exit 0
shift 2
envs=()
while [ $# -gt 0 ]; do
  case "$1" in -T) shift ;; -e) envs+=("$2"); shift 2 ;; *) break ;; esac
done
shift
[ "$*" != "codex --version" ] || { echo "codex-cli $HAVE"; exit 0; }
exec env ${envs[@]+"${envs[@]}"} "$@"
"""
STAND_INS = {"docker": DOCKER, "timeout": "#!/bin/sh\nexit 1\n", "getent": "#!/bin/sh\nexit 0\n",
             "gh": "#!/bin/sh\nexit 0\n", "tmux": "#!/bin/sh\necho tmux\n",
             "cao-deepseek-probe": "#!/bin/sh\necho deepseek\n"}


class Status(unittest.TestCase):
    def codex_line(self, have):
        with tempfile.TemporaryDirectory() as cwd:
            with open(os.path.join(cwd, "docker-compose.yml"), "w") as f:
                f.write('    build:\n      args:\n        CODEX_VERSION: "0.177.3"\n')
            bin_ = os.path.join(cwd, "bin")
            os.mkdir(bin_)
            for name, body in STAND_INS.items():
                with open(os.path.join(bin_, name), "w") as f:
                    f.write(body)
                os.chmod(os.path.join(bin_, name), 0o755)
            # A temp HOME: CODEX_HOST reads ~/.codex/auth.json, and the real one is a login.
            run = subprocess.run(["bash", "-c", STATUS], cwd=cwd, capture_output=True, text=True,
                                 timeout=60, env={**os.environ, "HAVE": have, "HOME": cwd,
                                                  "PATH": bin_ + os.pathsep + os.environ["PATH"]})
        self.assertEqual(run.returncode, 0, run.stderr)
        (line,) = [l for l in run.stdout.splitlines() if l.startswith("codex:")]
        return line

    def test_current_container_blames_the_login(self):
        self.assertEqual(self.codex_line("0.177.3"), "codex:  NOT logged in")

    def test_older_container_says_to_rebuild(self):
        line = self.codex_line("0.157.1")
        self.assertIn("not checked", line)
        self.assertIn("codex-cli 0.157.1", line)
        self.assertIn("run ./cao up", line)


if __name__ == "__main__":
    unittest.main()
