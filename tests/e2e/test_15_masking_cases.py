"""Scenario 15: the over-masking and under-masking catalogue. Each case records what mask() stores
today; it is a record for the owner, not a judgement. docs/MASKING-CASES.md lists the same cases.

A case that starts to fail means the masking changed: update the case and the doc together."""
import re
import sys
import unittest

from .harness import REPO

sys.path.insert(0, str(REPO))
import thread  # noqa: E402

R = "[redacted]"
DOC = REPO / "docs" / "MASKING-CASES.md"

# (input, stored): ordinary code and prose with no secret in it that is masked anyway
OVER = (
    ("token = get_token()", "token = " + R),
    ("self.token = token", "self.token = " + R),
    ("if not token: return", "if not token: " + R),
    ("password: str", "password: " + R),
    ("def check(password: str) -> bool:", "def check(password: " + R + " -> bool:"),
    ("token: Optional[str] = None", "token: " + R + " = None"),
    ("password = input('Password: ')", "password = " + R + "'Password: '" + R),
    ("api_key=os.environ['API_KEY']", "api_key=" + R + "'API_KEY']"),
    ("SECRET_KEY = settings.SECRET_KEY", "SECRET_KEY = " + R),
    ("token: ${{ secrets.GITHUB_TOKEN }}", "token: " + R + " secrets.GITHUB_TOKEN }}"),
    ("secrets: inherit", "secrets: " + R),
    ("secret: !vault", "secret: " + R),
    ("api_key: <your key here>", "api_key: " + R + " key here>"),
    ("API_KEY=changeme", "API_KEY=" + R),
    ("token_type: bearer", "token_type: " + R),
    ("tokenizer: cl100k_base", "tokenizer: " + R),
    ("max_tokens = MAX", "max_tokens = " + R),
    ("num_tokens: many", "num_tokens: " + R),
    ("tokens: [1, 2, 3]", "tokens: " + R + " 2, 3]"),
    ("TOKEN_URL=https://example.com/oauth/token", "TOKEN_URL=" + R),
    ("PRIMARY_KEY=id", "PRIMARY_KEY=" + R),
    ("SORT_KEY=created_at", "SORT_KEY=" + R),
    ("CACHE_KEY=user:42", "CACHE_KEY=" + R),
    ("foreign_key: users.id", "foreign_key: " + R),
    ("HOCKEY_KEY=puck", "HOCKEY_KEY=" + R),
    ("ssh_key: ~/.ssh/id_ed25519.pub", "ssh_key: " + R),
    ("public_key: ssh-ed25519 AAAAC3", "public_key: " + R + " AAAAC3"),
    ("NO_AUTH=1", "NO_AUTH=" + R),
    ("SKIP_AUTH: yes", "SKIP_AUTH: " + R),
    ("password_hash: $2b$12$abc", "password_hash: " + R),
    ("password_min_length: 8", "password_min_length: " + R),
    ("--password-file=/etc/pw", "--password-file=" + R),
    ("Password: (hidden)", "Password: " + R),
    ("Top secret: the plan is ready", "Top secret: " + R + " plan is ready"),
    ("credentials: read from the keychain", "credentials: " + R + " from the keychain"),
    ("credential.helper=osxkeychain", "credential.helper=" + R),
    ("passwd: files systemd", "passwd: " + R + " systemd"),
    ("/etc/passwd: root:x:0:0", "/etc/passwd: " + R),
    ("the docs example AKIAIOSFODNN7EXAMPLE", "the docs example " + R),
    ("xoxb-not-a-real-token-at-all", R),
)

# ordinary text of a similar form that is NOT masked (for contrast)
KEPT = (
    "secret = None", "max_tokens=4096", "the PASSWORD field is required", "Enter your password: ",
    "headers = {'Authorization': f'Bearer {token}'}", "Bearer tokens expire after 3600 seconds",
    "secret santa: Bob", "MONKEY=banana", "publicKey: abc", "git config credential.helper store",
    "sk-learn is fun", "task-sk-learn-tutorial", "ghp_ is the classic prefix",
)

# secrets (made up) that are stored as they are
UNDER = (
    "mysql -u root -pS3cretPw db", "mysql --password S3cretPw", "--api-key S3cretPw",
    "client_secret S3cretPw", "curl -u admin:S3cretPw https://h",
    "https://admin:S3cretPw@example.com/repo.git", "postgres://app:S3cretPw@db:5432/app",
    "redis://:S3cretPw@cache:6379", "Authorization: Basic YWRtaW46UzNjcmV0UHc=",
    "Authorization: token S3cretPwS3cretPw", "Authorization: Bearer short1", "x-auth: S3cretPw",
    "Cookie: session=S3cretPw", "set-cookie: sid=S3cretPw; Path=/", "PGPASS=S3cretPw",
    "DB_PASS=S3cretPw", "pwd=S3cretPw", "pass: S3cretPw", "AUTH=S3cretPw", "AUTH_HEADER=S3cretPw",
    "KEY=S3cretPw", "key: S3cretPw", "privateKey: S3cretPw", "TOKEN=12345", "the password is S3cretPw",
    "password\nS3cretPw", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
    "AIzaSyA" + "b" * 32, "glpat-" + "c" * 20, "npm_" + "d" * 36, "sk_live_" + "f" * 24,
    "hf_" + "i" * 34, "ASIA" + "J" * 16, "ghp_" + "m" * 10,
    "-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQOYBF\n-----END PGP PRIVATE KEY BLOCK-----",
)

# (input, stored): secrets that are masked only in part
PARTIAL = (
    ("TOKEN = S3cret Pw two words", "TOKEN = " + R + " Pw two words"),
    ("TOKEN='a\\'b'", "TOKEN='" + R + "'b'"),
    ("xoxe.xoxp-1-" + "e" * 20, "xoxe." + R),
)


def doc_line(text):
    """How a case is written in the doc: one code span, a newline as \\n."""
    return "`" + text.replace("\n", "\\n") + "`"


class MaskingCases(unittest.TestCase):
    def test_over_masked(self):
        for raw, stored in OVER:
            self.assertEqual(thread.mask(raw), stored, raw)

    def test_kept(self):
        for raw in KEPT:
            self.assertEqual(thread.mask(raw), raw)

    def test_under_masked(self):
        for raw in UNDER:
            self.assertEqual(thread.mask(raw), raw)

    def test_partly_masked(self):
        for raw, stored in PARTIAL:
            self.assertEqual(thread.mask(raw), stored, raw)

    def test_the_doc_lists_every_case(self):
        doc = DOC.read_text(encoding="utf-8")
        for raw, stored in OVER + PARTIAL:
            self.assertIn(f"- {doc_line(raw)} -> {doc_line(stored)}", doc)
        for raw in KEPT + UNDER:
            self.assertIn(f"- {doc_line(raw)}", doc)
        listed = len(re.findall(r"^- `", doc, re.M))
        self.assertEqual(listed, len(OVER) + len(KEPT) + len(UNDER) + len(PARTIAL))


if __name__ == "__main__":
    unittest.main()
