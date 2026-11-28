import io
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def download_github_repository(repo_url: str) -> str:
    """
    Download a public GitHub repository into a temporary directory.
    Returns the local repository path.
    """

    pattern = r"^https://github\.com/([^/]+)/([^/#?]+?)/?$"
    match = re.match(pattern, repo_url.strip())

    if not match:
        return "Error: Provide a valid GitHub repository URL."

    owner, repo = match.groups()

    if owner in (".", "..") or repo in (".", ".."):
        return "Error: Invalid repository name."

    api_url = f"https://api.github.com/repos/{owner}/{repo}"

    request = Request(
        api_url,
        headers={
            "User-Agent": "Bid2Build-AI",
            "Accept": "application/vnd.github+json"
        }
    )

    try:
        with urlopen(request, timeout=20) as response:
            import json
            metadata = json.loads(response.read().decode("utf-8"))

        branch = metadata["default_branch"]

        archive_url = (
            f"https://api.github.com/repos/{owner}/{repo}"
            f"/zipball/{branch}"
        )

        archive_request = Request(
            archive_url,
            headers={"User-Agent": "Bid2Build-AI"}
        )

        with urlopen(archive_request, timeout=60) as response:
            archive_data = response.read(25 * 1024 * 1024 + 1)

        if len(archive_data) > 25 * 1024 * 1024:
            return "Error: Repository archive exceeds 25 MB."

        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            members = archive.infolist()

            if len(members) > 5000:
                return "Error: Repository contains too many files."

            total_size = sum(item.file_size for item in members)

            if total_size > 100 * 1024 * 1024:
                return "Error: Extracted repository exceeds 100 MB."

            with tempfile.TemporaryDirectory(
                prefix="bid2build_"
            ) as temp_dir:
                destination = Path(temp_dir).resolve()

                for item in members:
                    target = (destination / item.filename).resolve()

                    if not target.is_relative_to(destination):
                        return "Error: Unsafe archive path detected."

                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(
                            parents=True,
                            exist_ok=True
                        )

                        with archive.open(item) as source:
                            with target.open("wb") as output:
                                shutil.copyfileobj(source, output)

                folders = [
                    path for path in destination.iterdir()
                    if path.is_dir()
                ]

                if not folders:
                    return "Error: Repository archive is empty."

                extracted_folder = folders[0]

                # Keep the folder after TemporaryDirectory closes.
                permanent_folder = (
                    Path("workspace") / "downloaded_submissions"
                    / f"{owner}_{repo}"
                ).resolve()

                permanent_folder.mkdir(
                    parents=True,
                    exist_ok=True
                )

                final_folder = permanent_folder / "source"

                if final_folder.exists():
                    shutil.rmtree(final_folder)

                shutil.copytree(extracted_folder, final_folder)

                return str(final_folder)

    except HTTPError as error:
        return f"GitHub HTTP error: {error.code}"
    except URLError:
        return "Error: Could not connect to GitHub."
    except (KeyError, zipfile.BadZipFile, OSError, ValueError) as error:
        return f"Download failed: {error}"
