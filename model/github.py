from flask_restful import Resource
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import threading
import time
import requests
from __init__ import app

class GitHubUser(Resource):
    def get(self, uid):
        url = app.config['GITHUB_API_URL'] + f'/users/{uid}'
        token = app.config['GITHUB_TOKEN']
        if not token:
            # assume Test Server and not using GitHub API  
            return {'message': 'GITHUB_TOKEN not set'}, 200

        try:
            headers = {'Authorization': f'token {token}'}
            response = requests.get(url, headers=headers)

            if response.status_code == 404:
                return {'message': f'Invalid UID {uid}'}, 404
            elif response.status_code != 200:
                return {'message': 'GitHub API failed to fetch user data'}, response.status_code

            return response.json(), 200

        except Exception as e:
            return {'message': str(e)}, 500
    
    def get_profile_links(self, uid):
        user_data, status_code = self.get(uid)
        if status_code != 200:
            return user_data, status_code
        
        profile_links = {
            'profile_url': user_data.get('html_url'),
            'repos_url': user_data.get('repos_url')
        }
        return profile_links, 200

    def make_github_graphql_request(self, query, variables):
        url = "https://api.github.com/graphql"
        token = app.config['GITHUB_TOKEN']
        
        if not token:
            return {'message': 'GITHUB_TOKEN not set'}, 400

        headers = {'Authorization': f'bearer {token}'}
        try:
            response = requests.post(url, json={'query': query, 'variables': variables}, headers=headers, timeout=20)
            
            if response.status_code != 200:
                return {'message': 'GitHub API failed to fetch data'}, response.status_code

            return response.json(), 200
        except Exception as e:
            return {'message': str(e)}, 500

    # One repository's commits by one author in a date range, 100 at a time. Asked one repository per request:
    # additions and deletions are slow for GitHub to work out, and a request that asked for them across many
    # repositories at once ran past GitHub's time limit and came back 502 for the busiest accounts.
    REPO_COMMITS_QUERY = """
    query($owner: String!, $name: String!, $after: String, $since: GitTimestamp!, $until: GitTimestamp!, $authorId: ID!) {
        repository(owner: $owner, name: $name) {
            defaultBranchRef { target { ... on Commit {
                history(first: 100, after: $after, since: $since, until: $until, author: {id: $authorId}) {
                    pageInfo { hasNextPage endCursor }
                    nodes { oid committedDate messageHeadline additions deletions url }
                }
            } } }
        }
    }
    """

    CONTRIBUTED_REPOS_QUERY = """
    query($login: String!, $after: String) {
        user(login: $login) {
            repositoriesContributedTo(first: 100, after: $after, privacy: PUBLIC, contributionTypes: [COMMIT], includeUserRepositories: true) {
                pageInfo { hasNextPage endCursor }
                nodes { name owner { login } pushedAt isPrivate }
            }
        }
    }
    """

    ORG_REPOS_QUERY = """
    query($org: String!, $after: String) {
        organization(login: $org) {
            repositories(first: 100, after: $after, privacy: PUBLIC, orderBy: {field: PUSHED_AT, direction: DESC}) {
                pageInfo { hasNextPage endCursor }
                nodes { name owner { login } pushedAt isPrivate }
            }
        }
    }
    """

    # Bounds on one get_commit_stats run, which spends the server's own GitHub token. When one is reached the
    # commits read so far are returned with "incomplete": true, instead of asking GitHub for more.
    MAX_REPO_PAGES = 3          # 300 repositories from each list is more than any account here has
    MAX_HISTORY_PAGES = 10      # 1000 of one account's commits in one repository in the range
    MAX_GRAPHQL_CALLS = 120     # requests to GitHub in all
    MAX_SECONDS = 22            # no new request after this, so the answer comes inside gunicorn's 30 s timeout
    MAX_RANGE_DAYS = 400        # about a school year (api/analytics.py refuses a longer range before this)
    PARALLEL_REQUESTS = 4

    class Budget:
        """How many more GitHub requests one run may make, and until when; shared by its threads."""
        def __init__(self, calls, seconds):
            self.calls, self.deadline, self.lock, self.ran_out = calls, time.monotonic() + seconds, threading.Lock(), False

        def take(self):
            with self.lock:
                if self.calls <= 0 or time.monotonic() >= self.deadline:
                    self.ran_out = True
                    return False
                self.calls -= 1
                return True

    def budgeted_request(self, budget, query, variables):
        """make_github_graphql_request, or (None, None) when the run's budget is spent."""
        if not budget.take():
            return None, None
        return self.make_github_graphql_request(query, variables)

    def list_repos(self, budget, query, variables, path, since_iso, newest_first=False):
        """(public repositories pushed to since since_iso, as {"owner", "name"}, None) or (None, (error, status)).

        Only public ones: these requests use the server's token, which can see private repositories, and an OCS uid
        is not proof that its account owns that GitHub login, so a private repository's commits must never be read
        here for whoever claims it."""
        repos, after = [], None
        for _ in range(self.MAX_REPO_PAGES):
            data, status_code = self.budgeted_request(budget, query, {**variables, "after": after})
            if status_code is None:
                return repos, None
            if status_code != 200:
                return None, ({'error': 'Failed to fetch data from GitHub'}, status_code)
            found = (data or {}).get('data') or {}
            for key in path:
                found = found.get(key) or {}
            for repo in found.get('nodes') or []:
                if repo.get('isPrivate') is not False:
                    continue  # public repositories only (and the query asks for no others): see list_repos
                pushed = repo.get('pushedAt')
                if pushed and pushed >= since_iso:  # a repository not pushed to since then has no commit in range
                    repos.append({"owner": repo['owner']['login'], "name": repo['name']})
                elif newest_first:
                    return repos, None
            page = found.get('pageInfo') or {}
            if not page.get('hasNextPage'):
                return repos, None
            after = page['endCursor']
        budget.ran_out = True  # more repositories than MAX_REPO_PAGES lists
        return repos, None

    def repo_commits(self, budget, repo, since_iso, until_iso, author_id):
        """(commits by author_id in repo's default branch in the range, True when that is all of them), or None
        when GitHub failed twice or the budget ran out before the first page."""
        commits, after = [], None
        for _ in range(self.MAX_HISTORY_PAGES):
            variables = {**repo, "after": after, "since": since_iso, "until": until_iso, "authorId": author_id}
            data, status_code = self.budgeted_request(budget, self.REPO_COMMITS_QUERY, variables)
            if status_code not in (200, None):  # GitHub times out now and then on a busy repository: ask once more
                data, status_code = self.budgeted_request(budget, self.REPO_COMMITS_QUERY, variables)
            if status_code is None:
                return (commits, False) if after else None
            if status_code != 200:
                return (commits, False) if after else None
            # GitHub can answer with data and an error together (a commit too big for it to count its lines):
            # the commits it did return are kept, the missing counts are 0
            repository = ((data or {}).get('data') or {}).get('repository') or {}
            history = (((repository.get('defaultBranchRef') or {}).get('target')) or {}).get('history') or {}
            commits += [c for c in history.get('nodes') or [] if c]
            page = history.get('pageInfo') or {}
            if not page.get('hasNextPage'):
                return commits, True
            after = page['endCursor']
        return commits, False  # more than MAX_HISTORY_PAGES pages

    def get_commit_stats(self, uid, start_date_str, end_date_str):
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d')
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
        start_date_iso = start_date.strftime('%Y-%m-%dT%H:%M:%SZ')
        end_date_iso = end_date.strftime('%Y-%m-%dT%H:%M:%SZ')

        # GitHub filters each repo's history to this user's commits. Reading the latest
        # commits by everyone and keeping this user's missed most of them in busy repos:
        # pages gets thousands of commits a trimester, so only the newest 100 were read and
        # the count fell every day as classmates pushed.
        if start_date > end_date or (end_date - start_date).days > self.MAX_RANGE_DAYS:
            return {'error': f'The date range must be in order and at most {self.MAX_RANGE_DAYS} days'}, 400
        budget = self.Budget(self.MAX_GRAPHQL_CALLS, self.MAX_SECONDS)

        id_data, status_code = self.budgeted_request(
            budget, "query($login: String!) { user(login: $login) { id } }", {"login": uid})
        if status_code != 200:
            return {'error': 'Failed to fetch data from GitHub'}, status_code
        github_user = ((id_data or {}).get('data') or {}).get('user')
        if not github_user:
            return {'error': f'GitHub user {uid} not found'}, 404
        author_id = github_user['id']

        # The repositories to read: the ones GitHub lists as contributed to, and every repository of the
        # organization pushed to in the range. GitHub never lists a fork as contributed to, so a student's
        # commits in one of the organization's forks were missed.
        contributed, error = self.list_repos(budget, self.CONTRIBUTED_REPOS_QUERY, {"login": uid},
                                             ('user', 'repositoriesContributedTo'), start_date_iso)
        if error:
            return error
        org_repos, error = self.list_repos(budget, self.ORG_REPOS_QUERY, {"org": app.config['GITHUB_ORG']},
                                           ('organization', 'repositories'), start_date_iso, newest_first=True)
        if error:
            return error
        repos, seen = [], set()
        for repo in contributed + org_repos:
            key = f"{repo['owner']}/{repo['name']}".lower()
            if key not in seen:
                seen.add(key)
                repos.append(repo)

        with ThreadPoolExecutor(max_workers=self.PARALLEL_REQUESTS) as pool:
            results = list(pool.map(lambda repo: self.repo_commits(budget, repo, start_date_iso, end_date_iso, author_id), repos))

        details_of_commits = []
        unread = []
        incomplete = budget.ran_out
        counted = set()  # a commit pushed to a repository and to its fork has one oid: count it once
        for repo, result in zip(repos, results):
            repo_name = f"{repo['owner']}/{repo['name']}"
            if result is None:
                unread.append(repo_name)
                continue
            commits, complete = result
            incomplete = incomplete or not complete
            for commit in commits:
                if commit.get('oid') in counted:
                    continue
                counted.add(commit.get('oid'))
                details_of_commits.append({
                    "repository": repo_name,
                    "date": commit.get('committedDate'),
                    "message": commit.get('messageHeadline'),
                    "additions": commit.get('additions') or 0,
                    "deletions": commit.get('deletions') or 0,
                    "url": commit.get('url')
                })

        if unread and not details_of_commits:
            return {'error': 'Failed to fetch data from GitHub'}, 502

        return {
            'total_commit_contributions': len(details_of_commits),
            'total_lines_added': sum(c['additions'] for c in details_of_commits),
            'total_lines_deleted': sum(c['deletions'] for c in details_of_commits),
            'details_of_commits': details_of_commits,
            'unread_repositories': unread,
            'incomplete': incomplete or bool(unread)
        }, 200

    def search_all(self, query, search_query):
        """Every edge of a GitHub search, 100 per request (GitHub stops a search at 1000)."""
        edges, after = [], None
        while True:
            data, status_code = self.make_github_graphql_request(query, {"query": search_query, "after": after})
            if status_code != 200:
                return data, status_code
            search = data['data']['search']
            edges += search['edges']
            if not search['pageInfo']['hasNextPage']:
                return edges, 200
            after = search['pageInfo']['endCursor']

    def get_pr_stats(self, uid, start_date_str, end_date_str):
        query = """
        query($query: String!, $after: String) {
            search(query: $query, type: ISSUE, first: 100, after: $after) {
                pageInfo { hasNextPage endCursor }
                edges {
                    node {
                        ... on PullRequest {
                            title
                            url
                            createdAt
                            repository {
                                nameWithOwner
                            }
                            author {
                                login
                            }
                            comments(first: 10) {
                                nodes {
                                    body
                                    author {
                                        login
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        """
        search_query = f"type:pr author:{uid} created:{start_date_str}..{end_date_str}"
        pr_stats, status_code = self.search_all(query, search_query)
        if status_code != 200:
            return pr_stats, status_code

        return {'pull_requests': pr_stats}, 200

    def get_issue_stats(self, uid, start_date_str, end_date_str):
        query = """
        query($query: String!, $after: String) {
            search(query: $query, type: ISSUE, first: 100, after: $after) {
                pageInfo { hasNextPage endCursor }
                edges {
                    node {
                        ... on Issue {
                            title
                            url
                            createdAt
                            repository {
                                nameWithOwner
                            }
                            author {
                                login
                            }
                            comments {
                                totalCount
                                nodes {
                                    body
                                    author {
                                        login
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        """
        search_query = f"type:issue author:{uid} created:{start_date_str}..{end_date_str}"
        issue_stats, status_code = self.search_all(query, search_query)
        if status_code != 200:
            return issue_stats, status_code
        return {'issues': issue_stats}, 200

    def get_total_received_issue_comments(self, user_id, start_date, end_date):
        issues_data, status_code = self.get_issue_stats(user_id, start_date, end_date)
        if status_code != 200:
            return issues_data, status_code
        
        total_comments = 0
        for issue in issues_data["issues"]:
            node = issue.get('node')
            if node and 'comments' in node and node['comments']:
                total_comments += node['comments']['totalCount']
        
        return {"total_received_comments": total_comments}, 200
    
    
    


class GitHubOrg(Resource):
    def get_users(self, org_name):
        url = app.config['GITHUB_API_URL'] + f'/orgs/{org_name}/members'
        token = app.config['GITHUB_TOKEN']
        if not token:
            return {'message': 'GITHUB_TOKEN not set'}, 400

        try:
            headers = {'Authorization': f'token {token}'}
            response = requests.get(url, headers=headers)

            if response.status_code != 200:
                return {'message': 'GitHub API failed to fetch organization members'}, response.status_code

            return response.json(), 200

        except Exception as e:
            return {'message': str(e)}, 500

    def get_repos(self, org_name):
        url = app.config['GITHUB_API_URL'] + f'/orgs/{org_name}/repos'
        token = app.config['GITHUB_TOKEN']
        if not token:
            return {'message': 'GITHUB_TOKEN not set'}, 400

        try:
            headers = {'Authorization': f'token {token}'}
            response = requests.get(url, headers=headers)

            if response.status_code != 200:
                return {'message': 'GitHub API failed to fetch organization repositories'}, response.status_code

            return response.json(), 200

        except Exception as e:
            return {'message': str(e)}, 500
