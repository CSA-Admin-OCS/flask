#!/usr/bin/env python3
"""Verify GitHubUser.get_commit_stats (model/github.py) against a stand-in for GitHub's GraphQL API, offline:

  * commits in the organization's forks are counted, though GitHub never lists a fork as contributed to;
  * a commit that a repository and its fork share is counted once;
  * a repository with more than 100 commits is read page by page, and one with none is not read;
  * only public repositories are asked for;
  * GitHub failing on one repository is an error, not a lower count.

Usage:  python scripts/verify/verify_github_commit_stats.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import os, re, sys
from unittest.mock import patch

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-github-commit-stats")

from model.github import GitHubUser

_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail else ""))
    if not cond:
        _failures.append(label)


# repository -> the oids of the student's commits in it
COMMITS = {
    "example-org/pages": ["shared"] + [f"pages{n}" for n in range(149)],
    "example-org/pages_fork": ["shared", "fork1", "fork2"],
    "example-org/untouched": [],
    "student/own": ["own1"],
}
LISTS = {
    "repositoriesContributedTo": ["example-org/pages", "student/own"],  # GitHub leaves the fork out
    "repositories": ["example-org/pages", "example-org/pages_fork", "example-org/untouched"],
}


class FakeGitHub:
    """Answers the queries get_commit_stats sends, and keeps what it was asked."""
    def __init__(self, broken=None):
        self.broken, self.queries, self.read = broken, [], []

    def history(self, name, after=None):
        start = int(after or 0)
        oids = COMMITS[name][start:start + 100]
        return {"target": {"history": {
            "totalCount": len(COMMITS[name]),
            "pageInfo": {"hasNextPage": start + 100 < len(COMMITS[name]), "endCursor": str(start + 100)},
            "nodes": [{"oid": o, "committedDate": "2026-10-01T00:00:00Z", "messageHeadline": o, "additions": 2,
                       "deletions": 1, "url": f"https://example.invalid/{o}"} for o in oids]}}}

    def __call__(self, query, variables):
        self.queries.append(query)
        for connection in LISTS:
            if re.search(rf"\b{connection}\(", query):
                owner = "user" if connection == "repositoriesContributedTo" else "organization"
                return {"data": {owner: {connection: {"nodes": [
                    {"name": n.split("/")[1], "owner": {"login": n.split("/")[0]}, "defaultBranchRef": self.history(n)}
                    for n in LISTS[connection]]}}}}, 200
        if "repository(" in query:
            name = f"{variables['owner']}/{variables['name']}"
            self.read.append(name)
            if name == self.broken:
                return {"message": "GitHub API failed to fetch data"}, 502
            return {"data": {"repository": {"defaultBranchRef": self.history(name, variables.get("after"))}}}, 200
        return {"data": {"user": {"id": "student-id"}}}, 200


def stats(github):
    with patch.object(GitHubUser, "make_github_graphql_request", lambda self, query, variables: github(query, variables)):
        return GitHubUser().get_commit_stats("student", "2026-09-01", "2026-12-31")


github = FakeGitHub()
result, status = stats(github)
names = [c["message"] for c in result.get("details_of_commits", [])]
check("the request succeeds", status == 200, str(status))
check("commits in the organization's fork are counted", {"fork1", "fork2"} <= set(names))
check("a commit in a repository and its fork is counted once", names.count("shared") == 1, str(names.count("shared")))
check("every page of a long history is read", sum(n.startswith("pages") for n in names) == 149)
check("the totals match the commits", (result.get("total_commit_contributions"), result.get("total_lines_added"),
                                       result.get("total_lines_deleted")) == (153, 306, 153))
check("a repository with no commits is not read", "example-org/untouched" not in github.read)
lists = [q for q in github.queries if any(re.search(rf"\b{c}\(", q) for c in LISTS)]
check("only public repositories are asked for", len(lists) == 2 and all("privacy: PUBLIC" in q for q in lists))

result, status = stats(FakeGitHub(broken="example-org/pages_fork"))
check("GitHub failing on one repository is an error, not a lower count", status == 502 and "error" in result, str(status))

print(f"\n{len(_failures)} failed" if _failures else "\nall checks passed")
sys.exit(1 if _failures else 0)
