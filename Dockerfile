# CAO (cli-agent-orchestrator) in an isolated container.
# Shape adapted from upstream examples/cao-clusters/kubernetes/eks/Dockerfile.
#
# bookworm ships tmux 3.3a, which meets CAO's enforced ">= 3.3" floor,
# so there is no need for the source build that upstream's installer falls back to.
FROM python:3.12-slim-bookworm

ARG CAO_VERSION=2.5.0
ARG CLAUDE_VERSION=2.1.283
ARG CODEX_VERSION=0.177.3
ARG OPENCODE_VERSION=1.18.29
ARG NODE_MAJOR=22

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_ROOT_USER_ACTION=ignore \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# procps is required by CAO for provider process detection. ripgrep is here because
# Codex reaches for `rg` unprompted during a review and, without it, burns a search
# round on exit 127 before falling back to find -exec grep.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tmux git curl ca-certificates procps less gnupg ripgrep \
    && rm -rf /var/lib/apt/lists/*

# Node from NodeSource: Claude Code declares engines.node >= 22 and bookworm's
# packaged nodejs is too old. Codex ships a JS entrypoint, so it needs Node too.
RUN curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# gh: used for `gh auth login` inside the container and as the git credential helper.
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && chmod go+r /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g --no-fund --no-audit \
        "@anthropic-ai/claude-code@${CLAUDE_VERSION}" \
        "@openai/codex@${CODEX_VERSION}" \
        "opencode-ai@${OPENCODE_VERSION}" \
    && npm cache clean --force

# No linux/arm64 wheel is published, so pip falls back to the sdist. That is fine:
# the sdist carries the prebuilt web UI assets. Only the Rust `cao tui` is lost.
RUN pip install --no-cache-dir "cli-agent-orchestrator==${CAO_VERSION}"

# Upstream's v2.5.1 is a git tag only: not on PyPI, and its tree lacks the built web_ui/
# the sdist carries. So the one fix in it this stack needs is applied here instead of
# installing the tag (awslabs/cli-agent-orchestrator bcc73836, #763): codex-cli
# alternates the spinner glyph between "•" and "◦", and a status pattern that knew
# only "•" read a working Codex as finished on every hollow frame -- three of four
# Codex steps torn down mid-turn in one review here. The assert makes the build fail
# rather than silently ship an unpatched image once the line moves upstream; drop
# this step when a PyPI release carries the fix.
RUN python -c 'import cli_agent_orchestrator.providers.codex as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
old, new = "TUI_PROGRESS_PATTERN = r\"•[", "TUI_PROGRESS_PATTERN = r\"[•◦]["; \
assert s.count(old) == 1, "codex.py no longer has the unpatched pattern: re-check whether this step is still needed"; \
open(p, "w", encoding="utf-8").write(s.replace(old, new))'

# codex-cli 0.177 draws a taller footer than the one CAO knows: the composer sits
# between two "─" rules, and under it come a status line ("GPT-6.3-Astra high · ~/dir ·
# <task title>") and then the "? for shortcuts" line. CAO finds the footer by walking up
# from the last footer-looking line over blank lines only, so it stopped at the status
# line and left the composer's placeholder ("› Ask Codex to do anything") above the
# cutoff, where it reads as the latest user message with no reply after it. A finished
# turn was therefore IDLE, never COMPLETED, and IDLE only ends a step once the agent was
# seen working -- which the latched status never showed. On agents-swarm#33 Codex wrote
# its findings in 43 s and the step sat out the full 900 s, in both rounds. The walk now
# also crosses status lines and rules, and may go six lines up, not three: three was
# exactly the 0.177.3 footer, so one more row of chrome would have brought the stall
# back. Having stopped at the composer it also takes the rule above it, which otherwise
# ends the extracted reply with a line of "─". The reply has a second way out that never
# used the cutoff: once a long turn has pushed the task out of the capture, extraction
# reads from the last "•" to an EMPTY prompt, and the 0.177 composer always holds its
# placeholder, so the whole footer came back as reply. That path now stops at the cutoff
# too -- but only when the cutoff is where the walk above leaves it for a real footer:
# at the composer, "›" in column 0, with nothing but rules before it. The cutoff is
# found by text ("N% left", "· ~/"), and a reply ending "Only 5% left on disk." put it
# mid-reply and lost the rest; looking for a prompt glyph anywhere after it was not
# enough either, since a reply can quote one ("  ❯ df -h"). It only ever shortens: an
# empty prompt further up has already ended the reply. tests/test_codex_footer.py runs the patched detector on saved 0.177.3 frames, and
# fails when the image was built from another version of this step. Bound to
# CODEX_VERSION: re-check the footer shape before bumping the pin.
RUN python -c 'import cli_agent_orchestrator.providers.codex as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
edits = [ \
  ("        if not line.strip():\n            footer_start_idx = j\n", \
   "        if not line.strip(\" ─\") or re.search(TUI_FOOTER_PATTERN, line):\n            footer_start_idx = j\n"), \
  ("max(footer_start_idx - 4, -1)", "max(footer_start_idx - 7, -1)"), \
  ("            footer_start_idx = j\n            break\n", \
   "            footer_start_idx = j - 1 if j > 0 and all_lines[j - 1].strip() and not all_lines[j - 1].strip(\" ─\") else j\n            break\n"), \
  ("        end_pos = start_pos + idle_after.start() if idle_after else len(clean_output)\n", \
   "        end_pos = start_pos + idle_after.start() if idle_after else len(clean_output)\n        end_pos = min(end_pos, max(start_pos, cutoff_pos)) if re.match(r\"(?:[ ─]*\\n)*›\", clean_output[cutoff_pos:]) else end_pos\n"), \
]; \
assert all(s.count(old) == 1 for old, _ in edits), "codex.py no longer has the unpatched footer walk: re-check whether this step is still needed"; \
[s := s.replace(old, new) for old, new in edits]; open(p, "w", encoding="utf-8").write(s)'

# Same treatment for Claude Code, whose defect has no upstream fix at all. The idle
# prompt was any ">" or "❯" followed by whitespace, anywhere in the buffer, and once a
# long thinking phase has scrolled the input box's separators out of the window that
# is the only thing COMPLETED still hinges on -- so the echo of the pasted task ("❯ You
# are reviewing…") and even a "=> return" inside Claude's own grep pattern each ended
# a live step, one of them six minutes and 27k tokens in. The real idle prompt is the
# glyph ALONE on its line ("❯\xa0"), so that is what this asks for.
#
# What is NOT established is how much this buys. The live detector runs on the pyte
# COMPOSITE of the pane (CAO_PYTE_STATUS is on), and replaying a saved log offline --
# as the raw stream or fed whole into a fresh screen -- does not reproduce what the
# monitor actually sees: the two replays disagree with each other, and one of them
# predicts hangs that have not happened. So judge it on the runs, not on a replay. In
# the five days after it went in: 46 Claude steps, no step ever ran to its timeout
# (the failure mode to fear here), and teardowns still occurred. Neutral at worst,
# and the misreads it removes are real ones. Bound to CLAUDE_VERSION: a TUI that puts
# placeholder text on the prompt line would never read idle under this, and every
# step would then hang until its timeout -- re-check that before bumping the pin.
RUN python -c 'import cli_agent_orchestrator.providers.claude_code as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
old, new = "IDLE_PROMPT_PATTERN = r\"[>❯][\\s\\xa0]\"", "IDLE_PROMPT_PATTERN = r\"(?m)^[ \\t]*[>❯][ \\t\\xa0]*$\""; \
assert s.count(old) == 1, "claude_code.py no longer has the unpatched pattern: re-check whether this step is still needed"; \
open(p, "w", encoding="utf-8").write(s.replace(old, new))'

# A step ends on the FIRST COMPLETED read, and every provider shows COMPLETED
# mid-turn: Codex posts a progress note ("• I found a mismatch: …") with no spinner
# under it, and that frame reads exactly like a finished reply. One poll landing on
# it and the agent gets /exit -- 8 of 28 Codex exits on 0.157, a whole review lost
# when both attempts hit it. Measured over the server logs, the COMPLETED reads that
# went back to PROCESSING held 1.0s median, 1.4s p90 and 19s max for Codex (126 of
# 128 under 10s), and at most 3s for Claude. So COMPLETED now has to hold for 10
# consecutive 1s polls, as IDLE already has to for 3. A COMPLETED read also counts as
# having seen the agent work: the stable-IDLE exit requires that, and a short turn
# can finish between two polls, so a real reply that settles from COMPLETED to IDLE
# would otherwise wait out the whole step budget.
RUN python -c 'import cli_agent_orchestrator.services.agent_step as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
edits = [ \
  ("_IDLE_STABLE_POLLS = 3\n", "_IDLE_STABLE_POLLS = 3\n_COMPLETED_STABLE_POLLS = 10\n"), \
  ("    consecutive_idle = 0\n    redeliveries = 0\n", "    consecutive_idle = 0\n    consecutive_completed = 0\n    redeliveries = 0\n"), \
  ("        if current == TerminalStatus.COMPLETED:\n            return\n        if current == TerminalStatus.IDLE:", \
   "        if current == TerminalStatus.COMPLETED:\n            observed_working = True\n            consecutive_completed += 1\n            if consecutive_completed >= _COMPLETED_STABLE_POLLS:\n                return\n        else:\n            consecutive_completed = 0\n        if current == TerminalStatus.IDLE:"), \
]; \
assert all(s.count(old) == 1 for old, _ in edits), "agent_step.py no longer has the unpatched completion wait: re-check whether this step is still needed"; \
[s := s.replace(old, new) for old, new in edits]; \
open(p, "w", encoding="utf-8").write(s)'

# The stable-poll rule above cannot see a status that never moves, and this one does
# not: StatusMonitor latches the first ready reading until new input is sent, so the
# ten polls read one cached COMPLETED ten times. On Grima#6 that ended Claude 73 s into
# reading the diff, Codex 4 s after it started, and the arbiter twice -- 21 of 25
# Claude COMPLETED statuses in that server's log were followed by nothing but the
# /exit. Which detector misreads differs by harness and no offline replay settles it,
# so this does not touch detection. It adds the one signal that does not depend on
# reading the screen: a working TUI repaints its spinner, an idle one writes nothing.
# Measured on the pinned CLIs -- gaps between pane chunks while working were at most
# 0.45 s (Claude), 0.11 s (Codex), and none of the three wrote a byte in two idle
# minutes (Codex's last repaint lands 6 s after its turn). So a poll only counts
# toward a stable COMPLETED or IDLE if the pane has been silent for 2 s. The cost is
# the direction to watch: a TUI that keeps repainting while idle would never count as
# done and every step would run to its timeout -- re-measure before bumping a CLI pin.
RUN python -c 'import cli_agent_orchestrator.services.status_monitor as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
edits = [ \
  ("import threading\n", "import threading\nimport time\n"), \
  ("        self._buffers: Dict[str, str] = {}\n", "        self._buffers: Dict[str, str] = {}\n        self._last_output_at: Dict[str, float] = {}\n"), \
  ("            self._buffers[terminal_id] = buffer\n", "            self._buffers[terminal_id] = buffer\n            self._last_output_at[terminal_id] = time.monotonic()\n"), \
  ("    def get_buffer(self, terminal_id: str) -> str:", "    def quiet_for(self, terminal_id: str) -> float:\n        \"\"\"Seconds since the terminal last wrote to its pane.\"\"\"\n        with self._lock:\n            last = self._last_output_at.get(terminal_id)\n        return float(\"inf\") if last is None else time.monotonic() - last\n\n    def get_buffer(self, terminal_id: str) -> str:"), \
]; \
assert all(s.count(old) == 1 for old, _ in edits), "status_monitor.py no longer matches: re-check whether this step is still needed"; \
[s := s.replace(old, new) for old, new in edits]; \
open(p, "w", encoding="utf-8").write(s)'
RUN python -c 'import cli_agent_orchestrator.services.agent_step as m; \
p = m.__file__; s = open(p, encoding="utf-8").read(); \
edits = [ \
  ("_COMPLETED_STABLE_POLLS = 10\n", "_COMPLETED_STABLE_POLLS = 10\n_QUIET_BEFORE_DONE = 2.0\n"), \
  ("        if current == TerminalStatus.COMPLETED:\n            observed_working = True\n            consecutive_completed += 1\n", "        quiet = status_monitor.quiet_for(terminal_id) >= _QUIET_BEFORE_DONE\n        if current == TerminalStatus.COMPLETED:\n            observed_working = True\n            consecutive_completed = consecutive_completed + 1 if quiet else 0\n"), \
  ("                consecutive_idle += 1\n", "                consecutive_idle = consecutive_idle + 1 if quiet else 0\n"), \
]; \
assert all(s.count(old) == 1 for old, _ in edits), "agent_step.py no longer has the patched completion wait: re-check whether this step is still needed"; \
[s := s.replace(old, new) for old, new in edits]; \
open(p, "w", encoding="utf-8").write(s)'

RUN useradd --create-home --shell /bin/bash --uid 1000 cao

# A container is always a Claude Code "first run": without this it opens the
# interactive theme picker, cao launch never sees a REPL, and the session dies
# with "Claude Code initialization timed out".
RUN mkdir -p /opt/cao \
    && echo '{"hasCompletedOnboarding": true}' > /opt/cao/claude.json.template \
    && chmod 644 /opt/cao/claude.json.template
COPY profiles/ /opt/cao/profiles/
COPY workflows/ /opt/cao/workflows/
COPY bin/cao-trust /usr/local/bin/cao-trust
COPY bin/cao-deepseek-probe /usr/local/bin/cao-deepseek-probe
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 755 /usr/local/bin/entrypoint.sh /usr/local/bin/cao-trust /usr/local/bin/cao-deepseek-probe

# Every volume mountpoint must exist in the image owned by cao. Docker seeds an
# empty named volume from the image path including ownership; if the directory is
# missing the volume lands root:root and the non-root user cannot write to it.
RUN mkdir -p /home/cao/.cao /home/cao/.claude /home/cao/.codex \
             /home/cao/.config/gh /home/cao/.aws /home/cao/workspace \
    && chown -R cao:cao /home/cao

# CAO_API_HOST is deliberately NOT set: constants.py uses it both as the server
# bind address and as the base URL the `cao` CLI calls. Setting it to 0.0.0.0
# makes every in-container CLI command send "Host: 0.0.0.0", which
# TrustedHostMiddleware rejects with 400. The bind address goes to cao-server as
# a flag instead (CAO_BIND_HOST), leaving the CLI on its 127.0.0.1 default.
ENV CAO_HOME_DIR=/home/cao/.cao \
    CAO_BIND_HOST=0.0.0.0 \
    CAO_API_PORT=9889 \
    DISABLE_AUTOUPDATER=1

# Never run the (unauthenticated) server as root. Beyond the usual reasons, CAO
# omits --dangerously-skip-permissions when euid==0 because Claude Code rejects
# it under root, and agents then hang on permission prompts.
USER cao
WORKDIR /home/cao/workspace
EXPOSE 9889
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
