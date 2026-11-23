# Masking cases

What `mask()` in `thread.py` stores today for ordinary code and prose that holds no secret, and for
secrets it does not catch. This is a record of the present behaviour for the owner to decide on,
not a judgement. The rules themselves are in `docs/LIMITS.md` (Limits, "Obvious secrets are masked").

Every case is checked by `tests/e2e/test_15_masking_cases.py`, which reads this file: a change to
the masking fails the test until the case and this list are updated together. Each line is
`input` -> `what is stored`; a newline in a case is written `\n`. Every secret here is made up.

Patterns seen:

- Any value after a name with TOKEN, SECRET, PASSWORD, PASSWD, CREDENTIAL, or ending in `_KEY` or
  `_AUTH`, is masked, also when the value is code (`get_token()`, `str`, `settings.SECRET_KEY`), a
  type, a path, a template (`${{ ... }}`), a placeholder, or a word in prose (`Top secret: the`).
- A bare value ends at a space or quote, so masking code can cut it in the middle
  (`[redacted]'API_KEY']`, `[redacted] -> bool:`).
- The `_KEY` suffix catches database and cache keys (`PRIMARY_KEY`, `SORT_KEY`, `foreign_key`).
- Token shapes are masked wherever they appear, also AWS's documented example key.
- Not caught: secrets passed as command arguments, in URLs, in `Basic` or `token` Authorization
  headers, in cookies, behind short names (`PASS`, `pwd`, `KEY`, `AUTH`), on the line after their
  name, JWTs, PGP private key blocks, and token shapes of other vendors (Google, GitLab, npm,
  Stripe, Hugging Face, AWS temporary keys).
- A bare value with a space, or a quoted value with an escaped quote, is masked only up to it.

## Masked although there is no secret

- `token = get_token()` -> `token = [redacted]`
- `self.token = token` -> `self.token = [redacted]`
- `if not token: return` -> `if not token: [redacted]`
- `password: str` -> `password: [redacted]`
- `def check(password: str) -> bool:` -> `def check(password: [redacted] -> bool:`
- `token: Optional[str] = None` -> `token: [redacted] = None`
- `password = input('Password: ')` -> `password = [redacted]'Password: '[redacted]`
- `api_key=os.environ['API_KEY']` -> `api_key=[redacted]'API_KEY']`
- `SECRET_KEY = settings.SECRET_KEY` -> `SECRET_KEY = [redacted]`
- `token: ${{ secrets.GITHUB_TOKEN }}` -> `token: [redacted] secrets.GITHUB_TOKEN }}`
- `secrets: inherit` -> `secrets: [redacted]`
- `secret: !vault` -> `secret: [redacted]`
- `api_key: <your key here>` -> `api_key: [redacted] key here>`
- `API_KEY=changeme` -> `API_KEY=[redacted]`
- `token_type: bearer` -> `token_type: [redacted]`
- `tokenizer: cl100k_base` -> `tokenizer: [redacted]`
- `max_tokens = MAX` -> `max_tokens = [redacted]`
- `num_tokens: many` -> `num_tokens: [redacted]`
- `tokens: [1, 2, 3]` -> `tokens: [redacted] 2, 3]`
- `TOKEN_URL=https://example.com/oauth/token` -> `TOKEN_URL=[redacted]`
- `PRIMARY_KEY=id` -> `PRIMARY_KEY=[redacted]`
- `SORT_KEY=created_at` -> `SORT_KEY=[redacted]`
- `CACHE_KEY=user:42` -> `CACHE_KEY=[redacted]`
- `foreign_key: users.id` -> `foreign_key: [redacted]`
- `HOCKEY_KEY=puck` -> `HOCKEY_KEY=[redacted]`
- `ssh_key: ~/.ssh/id_ed25519.pub` -> `ssh_key: [redacted]`
- `public_key: ssh-ed25519 AAAAC3` -> `public_key: [redacted] AAAAC3`
- `NO_AUTH=1` -> `NO_AUTH=[redacted]`
- `SKIP_AUTH: yes` -> `SKIP_AUTH: [redacted]`
- `password_hash: $2b$12$abc` -> `password_hash: [redacted]`
- `password_min_length: 8` -> `password_min_length: [redacted]`
- `--password-file=/etc/pw` -> `--password-file=[redacted]`
- `Password: (hidden)` -> `Password: [redacted]`
- `Top secret: the plan is ready` -> `Top secret: [redacted] plan is ready`
- `credentials: read from the keychain` -> `credentials: [redacted] from the keychain`
- `credential.helper=osxkeychain` -> `credential.helper=[redacted]`
- `passwd: files systemd` -> `passwd: [redacted] systemd`
- `/etc/passwd: root:x:0:0` -> `/etc/passwd: [redacted]`
- `the docs example AKIAIOSFODNN7EXAMPLE` -> `the docs example [redacted]`
- `xoxb-not-a-real-token-at-all` -> `[redacted]`

## Similar text that is not masked (for contrast)

- `secret = None`
- `max_tokens=4096`
- `the PASSWORD field is required`
- `Enter your password: `
- `headers = {'Authorization': f'Bearer {token}'}`
- `Bearer tokens expire after 3600 seconds`
- `secret santa: Bob`
- `MONKEY=banana`
- `publicKey: abc`
- `git config credential.helper store`
- `sk-learn is fun`
- `task-sk-learn-tutorial`
- `ghp_ is the classic prefix`

## Secrets that are not masked

- `mysql -u root -pS3cretPw db`
- `mysql --password S3cretPw`
- `--api-key S3cretPw`
- `client_secret S3cretPw`
- `curl -u admin:S3cretPw https://h`
- `https://admin:S3cretPw@example.com/repo.git`
- `postgres://app:S3cretPw@db:5432/app`
- `redis://:S3cretPw@cache:6379`
- `Authorization: Basic YWRtaW46UzNjcmV0UHc=`
- `Authorization: token S3cretPwS3cretPw`
- `Authorization: Bearer short1`
- `x-auth: S3cretPw`
- `Cookie: session=S3cretPw`
- `set-cookie: sid=S3cretPw; Path=/`
- `PGPASS=S3cretPw`
- `DB_PASS=S3cretPw`
- `pwd=S3cretPw`
- `pass: S3cretPw`
- `AUTH=S3cretPw`
- `AUTH_HEADER=S3cretPw`
- `KEY=S3cretPw`
- `key: S3cretPw`
- `privateKey: S3cretPw`
- `TOKEN=12345`
- `the password is S3cretPw`
- `password\nS3cretPw`
- `eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl`
- `AIzaSyAbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb`
- `glpat-cccccccccccccccccccc`
- `npm_dddddddddddddddddddddddddddddddddddd`
- `sk_live_<24 alphanumerics>`
- `hf_iiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiiii`
- `ASIAJJJJJJJJJJJJJJJJ`
- `ghp_mmmmmmmmmm`
- `-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQOYBF\n-----END PGP PRIVATE KEY BLOCK-----`

## Secrets that are masked only in part

- `TOKEN = S3cret Pw two words` -> `TOKEN = [redacted] Pw two words`
- `TOKEN='a\'b'` -> `TOKEN='[redacted]'b'`
- `xoxe.xoxp-<token>` -> `xoxe.[redacted]`
