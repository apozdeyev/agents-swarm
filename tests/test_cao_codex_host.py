"""Which host `cao` resolves when the Codex probe fails.

    python3 -m unittest discover -s tests

CODEX_HOST is a one-line program kept in a shell string and spliced into two commands,
so an edit to its precedence or its escaping fails silently: the wrapper then checks
the wrong host, or an empty one, and reports a good login as dead or a dead one as a
network outage (PR#20-22 reviews). Each row is an auth.json shape whose host was read
off Codex 0.157.1 itself; the last three are the fallback for a file nobody can read.
"""
import os
import re
import subprocess
import tempfile
import unittest

CAO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cao")
# The value sh assigns, not the text between the quotes: a stray `'` in the Python ends
# the literal early, and only the shell's own reading of the line shows that.
with open(CAO) as f:
    _ASSIGNMENT = re.search(r"^CODEX_HOST='.*?'$", f.read(), re.S | re.M).group(0)
CODEX_HOST = subprocess.run(["sh", "-c", _ASSIGNMENT + '\nprintf %s "$CODEX_HOST"'],
                            capture_output=True, text=True, timeout=30).stdout

API, CHATGPT = "api.openai.com", "chatgpt.com"
TOKENS = '"tokens":{"id_token":"x","access_token":"x","refresh_token":"r","account_id":"a"}'
# (what the file is, its content or None for no file, the host Codex uses)
CASES = [
    ("apikey login as Codex writes it",
     '{\n  "auth_mode": "apikey",\n  "OPENAI_API_KEY": "sk-x"\n}', API),
    ("apikey login, compact", '{"auth_mode":"apikey","OPENAI_API_KEY":"sk-x"}', API),
    ("no auth_mode, key only", '{"OPENAI_API_KEY":"sk-x"}', API),
    ("no auth_mode, key, tokens null", '{"OPENAI_API_KEY":"sk-x","tokens":null}', API),
    ("no auth_mode, tokens, key null", '{"OPENAI_API_KEY":null,%s}' % TOKENS, CHATGPT),
    ("no auth_mode, tokens and key", '{"OPENAI_API_KEY":"sk-x",%s}' % TOKENS, API),
    ("auth_mode chatgpt, tokens and key",
     '{"auth_mode":"chatgpt","OPENAI_API_KEY":"sk-x",%s}' % TOKENS, CHATGPT),
    ("auth_mode apikey, key and tokens",
     '{"auth_mode":"apikey","OPENAI_API_KEY":"sk-x",%s}' % TOKENS, API),
    ("auth_mode null, key and tokens",
     '{"auth_mode":null,"OPENAI_API_KEY":"sk-x",%s}' % TOKENS, API),
    ("auth_mode null, tokens, key null",
     '{"auth_mode":null,"OPENAI_API_KEY":null,%s}' % TOKENS, CHATGPT),
    ("empty key and tokens", '{"OPENAI_API_KEY":"",%s}' % TOKENS, API),
    ("key only, odd whitespace", '{ "OPENAI_API_KEY" :\n\t"sk-x" }', API),
    ("no file", None, CHATGPT),
    ("malformed JSON", '{"OPENAI_API_KEY":', CHATGPT),
    ("top-level array", "[]", CHATGPT),
]


class CodexHost(unittest.TestCase):
    def host(self, content, script):
        # A temp HOME: the rule reads ~/.codex/auth.json, and the real one is a login.
        with tempfile.TemporaryDirectory() as home:
            if content is not None:
                os.mkdir(os.path.join(home, ".codex"))
                with open(os.path.join(home, ".codex", "auth.json"), "w") as f:
                    f.write(content)
            out = subprocess.run(["sh", "-c", script], env={**os.environ, "HOME": home},
                                 capture_output=True, text=True, timeout=30)
        return out.stdout.strip()

    def test_host_follows_the_login_in_auth_json(self):
        for name, content, want in CASES:
            with self.subTest(name):
                self.assertEqual(self.host(content, CODEX_HOST), want)

    def test_survives_the_splice_status_makes(self):
        # `status` drops the string into a command substitution inside double quotes.
        script = 'x="$(' + CODEX_HOST + ')"; echo "$x"'
        for name, content, want in CASES:
            with self.subTest(name):
                self.assertEqual(self.host(content, script), want)


if __name__ == "__main__":
    unittest.main()
