#!/usr/bin/env python3
"""Verify GitHubUser.get_commit_stats (model/github.py) against a stand-in for GitHub's GraphQL API, offline:

  * it reads the repositories GitHub lists as contributed to and the organization's repositories (forks included),
    skipping any not pushed to since the start date;
  * only public repositories are listed or read, since the server's token can see private ones;
  * a commit found in a repository and in its fork (one oid) is counted once;
  * a repository's history is read page by page;
  * a commit whose line counts GitHub could not give (data and an error together) is kept, with 0 lines;
  * a repository GitHub fails on twice is named in unread_repositories, and the rest are still counted;
  * the bounds on one run: at most MAX_HISTORY_PAGES pages of one repository, at most MAX_GRAPHQL_CALLS requests in
    all, nothing after MAX_SECONDS; reaching one returns what was read with "incomplete": true;
  * a date range out of order, longer than about a school year, or not YYYY-MM-DD is refused with 400, before any
    request to GitHub, both by the model and by GET /api/analytics/github/user/commits.

Usage:  python scripts/verify/verify_github_commit_stats.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-github-commit-stats")

_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def commit(oid, additions=1, deletions=1):
    return {"oid": oid, "committedDate": "2026-10-01T00:00:00Z", "messageHeadline": oid,
            "additions": additions, "deletions": deletions, "url": f"https://example.invalid/{oid}"}


ORG = "Example-Org"
CONTRIBUTED = [("Example-Org", "pages", "2026-12-01T00:00:00Z"), ("student", "own", "2026-11-01T00:00:00Z"),
               ("Example-Org", "private_contributed", "2026-11-05T00:00:00Z"),
               ("student", "old", "2025-01-01T00:00:00Z")]
ORG_REPOS = [("Example-Org", "pages", "2026-12-01T00:00:00Z"), ("Example-Org", "pages_fork", "2026-11-20T00:00:00Z"),
             ("Example-Org", "private_org", "2026-11-25T00:00:00Z"),
             ("Example-Org", "flaky", "2026-11-10T00:00:00Z"), ("Example-Org", "stale", "2025-02-01T00:00:00Z")]
HISTORY = {  # each repository's pages of this student's commits
    "pages": [[commit("a1"), commit("a2")], [commit("a3")]],
    "pages_fork": [[commit("a1"), commit("a2"), commit("f1", additions=None, deletions=None)]],
    "own": [[commit("o1", 10, 2)]],
    "old": [[commit("never")]],
    "private_contributed": [[commit("secret1")]],
    "private_org": [[commit("secret2")]],
    "stale": [[commit("never2")]],
}
calls = []
list_queries = []


def fake_request(self, query, variables):
    calls.append(variables)
    if "user(login: $login) { id }" in query:
        return {"data": {"user": {"id": "U_1"}}}, 200

    def page_of(rows):
        return {"pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{"name": n, "owner": {"login": o}, "pushedAt": p, "isPrivate": n.startswith("private")}
                          for o, n, p in rows]}
    if "repositoriesContributedTo" in query or "organization(login: $org)" in query:
        list_queries.append(query)
    if "repositoriesContributedTo" in query:
        return {"data": {"user": {"repositoriesContributedTo": page_of(CONTRIBUTED)}}}, 200
    if "organization(login: $org)" in query:
        assert variables["org"] == ORG
        return {"data": {"organization": {"repositories": page_of(ORG_REPOS)}}}, 200
    name = variables["name"]
    if name == "flaky":
        return {"message": "GitHub API failed to fetch data"}, 502
    pages = HISTORY[name]
    index = int(variables["after"] or 0)
    more = index + 1 < len(pages)
    history = {"pageInfo": {"hasNextPage": more, "endCursor": str(index + 1) if more else None}, "nodes": pages[index]}
    return {"data": {"repository": {"defaultBranchRef": {"target": {"history": history}}}}}, 200


def main():
    import __init__ as pkg
    from model.github import GitHubUser
    pkg.app.config["GITHUB_ORG"] = ORG
    GitHubUser.make_github_graphql_request = fake_request

    body, status = GitHubUser().get_commit_stats("student", "2026-09-01", "2027-03-31")
    check("answers 200", status == 200, f"{status} {body}")
    oids = [c["message"] for c in body.get("details_of_commits", [])]
    check("every commit is counted once, the fork's copies of a1 and a2 included", sorted(oids) == ["a1", "a2", "a3", "f1", "o1"], str(oids))
    check("a commit only in the organization's fork is counted", "f1" in oids)
    check("a repository's second page is read", "a3" in oids)
    check("both repository lists ask GitHub for public repositories only",
          len(list_queries) == 2 and all("privacy: PUBLIC" in q for q in list_queries), str(len(list_queries)))
    check("a private repository GitHub lists anyway is never read",
          not any(str(v.get("name", "")).startswith("private") for v in calls) and "secret1" not in oids and "secret2" not in oids)
    check("repositories not pushed to since the start date are not read",
          not any(v.get("name") in ("old", "stale") for v in calls))
    check("totals match the commits", body["total_commit_contributions"] == 5 and body["total_lines_added"] == 1 + 1 + 1 + 0 + 10
          and body["total_lines_deleted"] == 1 + 1 + 1 + 0 + 2, str({k: body[k] for k in body if k.startswith("total")}))
    check("missing line counts are 0", [c for c in body["details_of_commits"] if c["message"] == "f1"][0]["additions"] == 0)
    check("a repository GitHub fails on is asked twice", sum(1 for v in calls if v.get("name") == "flaky") == 2)
    check("and named in unread_repositories", body["unread_repositories"] == ["Example-Org/flaky"], str(body["unread_repositories"]))
    check("pages is read once though both lists name it", sum(1 for v in calls if v.get("name") == "pages" and not v.get("after")) == 1)

    check("incomplete is true when a repository went unread", body["incomplete"] is True)
    HISTORY["flaky_ok"] = [[commit("z1")]]
    ORG_REPOS[[n for _, n, _ in ORG_REPOS].index("flaky")] = ("Example-Org", "flaky_ok", "2026-11-10T00:00:00Z")
    body, status = GitHubUser().get_commit_stats("student", "2026-09-01", "2027-03-31")
    check("with every repository read in full, incomplete is false", status == 200 and body["incomplete"] is False
          and body["unread_repositories"] == [], str(body.get("incomplete")))

    # A repository with more pages than MAX_HISTORY_PAGES
    limit = GitHubUser.MAX_HISTORY_PAGES
    HISTORY["pages"] = [[commit(f"p{i}")] for i in range(limit + 5)]
    calls.clear()
    body, status = GitHubUser().get_commit_stats("student", "2026-09-01", "2027-03-31")
    check(f"one repository is read for at most {limit} pages", sum(1 for v in calls if v.get("name") == "pages") == limit,
          str(sum(1 for v in calls if v.get("name") == "pages")))
    check("and the answer says it is incomplete, with what was read", status == 200 and body["incomplete"] is True
          and sum(1 for c in body["details_of_commits"] if c["message"].startswith("p")) == limit)

    # More repositories than MAX_GRAPHQL_CALLS allows
    ORG_REPOS[:] = [("Example-Org", f"repo{i}", "2026-11-01T00:00:00Z") for i in range(300)]
    for i in range(300):
        HISTORY[f"repo{i}"] = [[commit(f"r{i}")]]
    calls.clear()
    body, status = GitHubUser().get_commit_stats("student", "2026-09-01", "2027-03-31")
    cap = GitHubUser.MAX_GRAPHQL_CALLS
    check(f"one run makes at most {cap} requests to GitHub", len(calls) <= cap, str(len(calls)))
    check("and answers 200, incomplete, with the commits it did read", status == 200 and body["incomplete"] is True
          and 0 < body["total_commit_contributions"] < 300, str(body.get("total_commit_contributions")))
    budget = GitHubUser.Budget(5, 0)
    check("no request is made once MAX_SECONDS has passed", budget.take() is False and budget.ran_out)

    # Date ranges
    for start, end, why in (("2027-01-01", "2026-09-01", "out of order"), ("2025-01-01", "2027-01-01", "two years")):
        calls.clear()
        body, status = GitHubUser().get_commit_stats("student", start, end)
        check(f"the model refuses a range {why} with 400 and asks GitHub nothing", status == 400 and not calls, f"{status} {len(calls)}")

    tmp = tempfile.mkdtemp(prefix="commit-stats-")
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(tmp, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model.user import User
    app.config.update(TESTING=True, PROPAGATE_EXCEPTIONS=False)
    password = "Aa1!" + secrets.token_urlsafe(16)
    with app.app_context():
        db.create_all()
        User(name="Student", uid="zz_student", password=password, role="User").create().activate()
    c = app.test_client()
    c.post("/login", data={"username": "zz_student", "password": password})
    for body_sent, why in (({"start_date": "2027-01-01", "end_date": "2026-09-01"}, "out of order"),
                           ({"start_date": "2025-01-01", "end_date": "2027-01-01"}, "two years long"),
                           ({"start_date": "soon", "end_date": "2026-09-01"}, "not a date")):
        calls.clear()
        r = c.get("/api/analytics/github/user/commits", json=body_sent)
        check(f"GET /api/analytics/github/user/commits refuses a range {why} with 400", r.status_code == 400 and not calls,
              f"{r.status_code} {r.data[:80]}")

    print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
    sys.exit(1 if _failures else 0)


main()
