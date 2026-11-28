from pathlib import Path
from ollama import chat

MODEL = "qwen3-vl:4b-instruct"


def ask_ollama(messages, tools):
    """Send a message to Ollama with tool-calling support."""
    response = chat(
        model=MODEL,
        messages=messages,
        tools=tools,
        options={
            "temperature": 0
        }
    )
    return response


def ask_ollama_vision(
    image_paths,
    prompt,
    response_format: str | None = "json",
    num_ctx: int = 6144,
):
    """Send screenshots to Qwen3-VL for visual analysis."""

    validated_paths = []

    for image_path in image_paths:
        path = Path(image_path).resolve()

        if not path.is_file():
            raise FileNotFoundError(
                f"Screenshot not found: {path}"
            )

        validated_paths.append(str(path))

    kwargs = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": validated_paths,
            }
        ],
        "options": {
            "temperature": 0,
            "num_predict": 1200,
            "num_ctx": num_ctx,
        },
    }
    if response_format:
        kwargs["format"] = response_format

    response = chat(**kwargs)

    return response
