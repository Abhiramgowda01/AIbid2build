import json
import tomllib
from pathlib import Path


IMPORTANT_FILES = [
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "Pipfile",
    "Cargo.toml",
    "pom.xml",
    "README.md"
]


def analyze_source_structure(repo_path: str) -> str:
    """Inspect project configuration without executing student code."""

    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        return "Error: Repository folder does not exist."

    results = {
        "project_path": str(root),
        "detected_files": [],
        "technologies": [],
        "dependencies": [],
        "scripts": [],
        "errors": []
    }

    for filename in IMPORTANT_FILES:
        file_path = root / filename

        if not file_path.is_file():
            continue

        results["detected_files"].append(filename)

        try:
            if filename == "package.json":
                data = json.loads(file_path.read_text(encoding="utf-8"))

                dependencies = data.get("dependencies", {})
                dev_dependencies = data.get("devDependencies", {})

                results["dependencies"].extend(dependencies.keys())
                results["dependencies"].extend(dev_dependencies.keys())

                results["scripts"].extend(
                    f"{name}: {command}"
                    for name, command in data.get("scripts", {}).items()
                )

                results["technologies"].append("JavaScript / Node.js")

                for framework in [
                    "react", "next", "vue", "angular",
                    "express", "vite", "tailwindcss"
                ]:
                    if framework in dependencies or framework in dev_dependencies:
                        results["technologies"].append(framework.title())

            elif filename == "requirements.txt":
                content = file_path.read_text(
                    encoding="utf-8", errors="replace"
                )

                results["technologies"].append("Python")

                for line in content.splitlines():
                    line = line.strip()

                    if line and not line.startswith(("#", "-")):
                        results["dependencies"].append(line)

            elif filename == "pyproject.toml":
                with file_path.open("rb") as file:
                    data = tomllib.load(file)

                project = data.get("project", {})
                results["technologies"].append("Python")

                results["dependencies"].extend(
                    project.get("dependencies", [])
                )

                for group in project.get("optional-dependencies", {}).values():
                    results["dependencies"].extend(group)

            elif filename == "Pipfile":
                with file_path.open("rb") as file:
                    data = tomllib.load(file)

                results["technologies"].append("Python")

                for section in ["packages", "dev-packages"]:
                    results["dependencies"].extend(
                        data.get(section, {}).keys()
                    )

            elif filename == "Cargo.toml":
                with file_path.open("rb") as file:
                    data = tomllib.load(file)

                results["technologies"].append("Rust")
                results["dependencies"].extend(
                    data.get("dependencies", {}).keys()
                )

            elif filename == "pom.xml":
                results["technologies"].append("Java / Maven")

            elif filename == "README.md":
                results["readme_preview"] = file_path.read_text(
                    encoding="utf-8", errors="replace"
                )[:3000]

        except (OSError, json.JSONDecodeError, tomllib.TOMLDecodeError) as error:
            results["errors"].append(f"{filename}: {error}")

    results["technologies"] = sorted(set(results["technologies"]))
    results["dependencies"] = sorted(set(results["dependencies"]))[:100]

    return json.dumps(results, indent=2)
