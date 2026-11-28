import json
import urllib.request
import urllib.error
from urllib.parse import urlparse, quote


GITHUB_API = "https://api.github.com"


def validate_github_url(repo_url: str):
    """Validate and extract the owner and repository name."""

    parsed = urlparse(repo_url.strip())

    if parsed.scheme != "https":
        raise ValueError("Only HTTPS GitHub URLs are accepted.")

    if parsed.hostname != "github.com":
        raise ValueError("Only github.com repositories are supported.")

    parts = parsed.path.strip("/").split("/")

    if len(parts) != 2 or not all(parts):
        raise ValueError(
            "Expected URL format: https://github.com/owner/repository"
        )

    owner, repo = parts

    if repo.endswith(".git"):
        repo = repo[:-4]

    return owner, repo


def github_request(endpoint: str):
    """Make a request to the official GitHub REST API."""

    request = urllib.request.Request(
        GITHUB_API + endpoint,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Bid2Build-AI",
            "X-GitHub-Api-Version": "2022-11-28"
        }
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    except urllib.error.HTTPError as error:

        if error.code == 404:
            raise ValueError(
                "Repository not found or not publicly accessible."
            )

        if error.code == 403:
            raise ValueError(
                "GitHub API rate limit reached or access denied."
            )

        raise ValueError(f"GitHub API error: HTTP {error.code}")

    except urllib.error.URLError as error:
        raise ValueError(f"Network connection failed: {error.reason}")


def inspect_github_repository(repo_url: str) -> str:
    """
    Inspect a public GitHub repository.

    Returns repository metadata, programming languages,
    and a sample of its file structure.
    """

    try:
        owner, repo = validate_github_url(repo_url)

        owner = quote(owner, safe="")
        repo = quote(repo, safe="")

        # Get repository information
        metadata = github_request(
            f"/repos/{owner}/{repo}"
        )

        branch = metadata["default_branch"]

        # Get repository file tree
        tree_data = github_request(
            f"/repos/{owner}/{repo}/git/trees/{quote(branch, safe='')}?recursive=1"
        )

        tree = tree_data.get("tree", [])

        files = [
            item["path"]
            for item in tree
            if item.get("type") == "blob"
        ]

        directories = [
            item["path"]
            for item in tree
            if item.get("type") == "tree"
        ]

        from collections import Counter
        from pathlib import PurePosixPath

        extensions = Counter()

        for file in set(files):
            filename = PurePosixPath(file).name

            # Ignore extensionless files and dotfiles
            if filename.startswith(".") and filename.count(".") == 1:
                continue

            suffix = PurePosixPath(filename).suffix.lower()

            if suffix:
                extensions[suffix] += 1

        extensions = dict(extensions.most_common(15))

        files = sorted(set(files))

        result = {
            "repository": metadata["full_name"],
            "description": metadata.get("description"),
            "url": metadata["html_url"],
            "created_at": metadata["created_at"],
            "updated_at": metadata["updated_at"],
            "pushed_at": metadata.get("pushed_at"),
            "default_branch": branch,
            "stars": metadata["stargazers_count"],
            "forks": metadata["forks_count"],
            "primary_language": metadata.get("language"),
            "license": (
                metadata.get("license") or {}
            ).get("spdx_id"),
            "topics": metadata.get("topics", []),
            "archived": metadata["archived"],
            "file_count": len(files),
            "directory_count": len(directories),
            "file_extensions": extensions,
            "files_sample": files[:150],
            "truncated": tree_data.get("truncated", False)
        }

        return json.dumps(result, indent=2)

    except Exception as error:
        return json.dumps({
            "error": str(error)
        }, indent=2)
