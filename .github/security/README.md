# Security check on pull requests

`.github/workflows/security.yml` looks for security problems in every pull request, including those from forks. A pull
request fails only for problems it brings in. Problems that were there before do not stop it.

| Job | What it looks for |
|---|---|
| Secrets | Keys, tokens and passwords in any commit of the pull request, also ones a later commit deletes (`gitleaks.toml`) |
| Code rules | User text put into HTML, Jinja's `safe` filter, a role or account taken from the request, a file path built from a uid or file name, programs started by a route, raw text in CSV rows, `eval`, `exec`, `pickle`, `shell=True` (`semgrep/`) |
| CodeQL | GitHub's own scanner, which follows a value through the code. High and critical problems on changed lines fail |
| New dependencies | Added versions with a known high or critical vulnerability (`dependency-review.yml`) |
| Access tests | `scripts/verify/run_all.py`. `verify_permissions.py` fails when a route is not in `model/dataconfigs/permissions.json` or answers a caller with no account that it should refuse |
| security-gate | Passes only if all the others do. This is the one to require |

## When it fails

Open the job. Each message gives the file, the line, what can go wrong and how to fix it. The first ten
also show on the "Files changed" tab.

- **Secrets:** treat the key as stolen. Make a new one and switch the old one off first, then move it to `.env`. Take it
  out of the commits too (`git rebase -i`, or `git reset --soft` and one new commit), because the check reads every
  commit.
- **Code rules, CodeQL:** follow the message. To see it before you push, commit and run
  `.github/security/scan_rules.sh new origin/main /tmp/rules.sarif && .github/security/report.py findings /tmp/rules.sarif`
  (needs Docker).
- **New dependencies:** use the fixed version the job names.
- **Access tests:** Run `python scripts/verify/run_all.py permissions`. If the route should be open, add it to `free` in `permissions.json`. That line is what a reviewer should look at.

## When a finding is wrong

Record it in the pull request, with the reason, so that the reviewer sees it. The check lists every new exception as a
warning, and fails if one has no reason.

| Job | How |
|---|---|
| Code rules | On the line or the line above: `// nosemgrep: user-text-as-html - titles come from this file` |
| CodeQL | On the line or the line above: `// codeql[js/xss] titles come from this file` |
| Secrets | On the line: `# gitleaks:allow made-up key for the login test`. If the commit is already made, put the fingerprint from the message in `.gitleaksignore` in the main folder, under a `#` line with the reason |
| New dependencies | The advisory's id in `dependency-review.yml`, with a comment |

If a rule is wrong often, change the rule: edit it in `semgrep/`, add the case to the sample file with the same name
(`ruleid:` above a line it must find, `ok:` above one it must not), and run `.github/security/scan_rules.sh test`.

## What it does not catch

A pull request that passes is not proven safe. A person still has to look at changes to login, roles and student data.

- **A missing or wrong permission check inside a handler.** Tools are bad at this one. The rules notice a handler that
  takes an account from the request and never mentions the caller. They can not tell whether a check that is there is
  the right one, or whether an answer holds more than the caller should see.
- Checks inside the socket servers (`socket/`, `websocket/`). The access checks cover the main app only.
- Mistakes in how a feature should work: grading yourself, voting twice, two requests at the same moment.
- User text whose name says nothing. The HTML rule goes by names such as `user.name` and `post.content`.
- Known vulnerabilities in many of our libraries. `requirements.txt` gives no versions, and without a version GitHub reports nothing. Writing versions (`requests==2.32.5`) turns this job from nearly blind to useful.
- Settings on the servers, and anything committed before this check existed.
- Anything in a file that a scanner skips: over 1 MB, minified, or in a test folder.
- A change to the check itself. A pull request runs its own version of these files. The check warns when they are
  edited, but only `.github/CODEOWNERS` with a required review stops it.

## Settings for an owner

These are not in the code. Run them with an account that is an admin of the repository.

```bash
# Dependabot alerts for versions we already use
gh api -X PUT repos/Open-Coding-Society/flask/vulnerability-alerts
# Pull requests from Dependabot that fix them
gh api -X PUT repos/Open-Coding-Society/flask/automated-security-fixes
# Secret scanning, and refusing a push that contains a known kind of key
gh api -X PATCH repos/Open-Coding-Society/flask --input - <<'JSON'
{"security_and_analysis": {"secret_scanning": {"status": "enabled"}, "secret_scanning_push_protection": {"status": "enabled"}}}
JSON
# A private way to report a problem
gh api -X PUT repos/Open-Coding-Society/flask/private-vulnerability-reporting
# Require the check, and a pull request, on main. Do this after the check has run once.
gh api -X POST repos/Open-Coding-Society/flask/rulesets --input - <<'JSON'
{"name": "main: security", "target": "branch", "enforcement": "active",
 "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
 "rules": [
   {"type": "deletion"}, {"type": "non_fast_forward"},
   {"type": "pull_request", "parameters": {"required_approving_review_count": 0, "dismiss_stale_reviews_on_push": false,
     "require_code_owner_review": true, "require_last_push_approval": false, "required_review_thread_resolution": false}},
   {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": false,
     "required_status_checks": [{"context": "security-gate", "integration_id": 15368}]}}]}
JSON
```

The ruleset applies to admins too, so direct pushes to main stop. `require_code_owner_review` does nothing until
`.github/CODEOWNERS` names someone. Leave CodeQL's "default setup" off: GitHub refuses this workflow's results while it
is on.

Update by hand, together with their checksums: gitleaks in `security.yml` and Semgrep in `scan_rules.sh`. Dependabot
raises the rest.
