"""PoC terminal client (M2/M3 stand-in): render example responses or call the local API.

Uses only the Python standard library and enforces M3 result-card safety invariants
(source tags, uncertainty, false-positive warnings, and non-guarantee notices).
"""

import argparse
import base64
import json
import re
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.constants import LIMIT_NO_GUARANTEE, MAX_IMAGE_SIZE, MAX_RESPONSE_TIME, MAX_TEXT_LENGTH

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
# Allow 2 s past the server's 10 s deadline so a structured "failed" reply can arrive cleanly.
SOCKET_TIMEOUT_SECONDS = MAX_RESPONSE_TIME + 2
MAX_RESPONSE_BYTES = 256_000
ANALYZE_PATH = "/api/v1/analyze"
EVIDENCE_SOURCES = {
    "observed_signal": "Observed Input Signal",
    "external_reference": "External Reference",
    "inference": "Model Inference",
}
UNASSESSED_STATUSES = {
    "pending": "The service is still processing the request.",
    "failed": "The service did not complete the analysis.",
    "cancelled": "The analysis was cancelled.",
}


def submit(input_path: Path, modality: str, port: int) -> dict[str, Any]:
    """Read one bounded local file, POST it to ``/api/v1/analyze``, and verify ``req_id``.

    Why: bounding reads to ``max_bytes + 1`` avoids loading huge files into RAM or racing
    with ``stat()``, and checking ``req_id`` prevents cross-request mix-ups (H8, SR7).
    """
    if not input_path.is_file():
        raise ValueError("Select a readable file.")
    # A UTF-8 code point can take up to four bytes.
    max_bytes = MAX_TEXT_LENGTH * 4 if modality == "text" else MAX_IMAGE_SIZE
    with input_path.open("rb") as sample:
        content = sample.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError("The sample exceeds the input size limit.")

    if modality == "text":
        payload = content.decode("utf-8")
        if len(payload) > MAX_TEXT_LENGTH:
            raise ValueError(f"Select at most {MAX_TEXT_LENGTH:,} characters.")
    else:
        payload = base64.b64encode(content).decode("ascii")

    request_id = str(uuid4())
    request = {"req_id": request_id, "modality": modality, "payload": payload}
    connection = HTTPConnection(HOST, port, timeout=SOCKET_TIMEOUT_SECONDS)
    try:
        connection.request(
            "POST",
            ANALYZE_PATH,
            body=json.dumps(request).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with connection.getresponse() as response:
            if response.status == 503:
                raise ValueError("The analysis service is busy (HTTP 503). Try again.")
            if not (200 <= response.status < 300 or response.status == 422):
                raise ValueError(f"Analysis endpoint returned HTTP {response.status}.")
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ValueError("The service response exceeded the size limit.")
            result = json.loads(body)
            if response.status == 422:
                error = result.get("error") if isinstance(result, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                # Allow only safe snake_case error codes so untrusted text cannot hit the terminal.
                if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,64}", code):
                    raise ValueError(f"Input rejected (HTTP 422, {code}).")
                raise ValueError("Input rejected (HTTP 422).")
    finally:
        connection.close()

    if not isinstance(result, dict) or result.get("req_id") != request_id:
        raise ValueError("The response did not match this request.")
    return result


def display_text(value: object, field: str) -> str:
    """Validate a required string field and replace non-printable characters with spaces.

    Why: prevents ANSI escape sequences or control characters from injecting into terminal output.
    """
    if not isinstance(value, str):
        raise ValueError(f"The response is missing readable {field}.")
    text = "".join(char if char.isprintable() else " " for char in value).strip()
    if not text:
        raise ValueError(f"The response is missing readable {field}.")
    return text


def result_lines(result: dict[str, Any]) -> list[str]:
    """Format one response into terminal lines while enforcing M3 display invariants.

    Why: non-assessment states (pending/failed/cancelled) must ignore partial verdict fields
    (INV2, SR4), flagged completed results must include a false-positive warning (FR3(d)),
    every signal must carry a known source tag (FR7, SR5), and the non-guarantee notice is
    always shown (FR5, SR3).
    """
    status = result.get("status")
    if not isinstance(status, str):
        raise ValueError("The response has no recognized analysis status.")
    if status in UNASSESSED_STATUSES:
        lines = [f"Status  {status}", UNASSESSED_STATUSES[status]]
        reason = result.get("reason") or result.get("uncertainty")
        if status in {"failed", "cancelled"} and reason:
            lines.append(display_text(reason, "failure explanation"))
        return lines
    if status not in {"completed", "inconclusive"}:
        raise ValueError("The response has no recognized analysis status.")

    lines = [f"Status  {status}"]
    if status == "completed":
        direction = result.get("direction")
        if direction not in ("higher", "lower"):
            raise ValueError("The completed response is missing a recognized direction.")
        lines.append(display_text(result.get("summary_label"), "assessment summary"))
        warning = result.get("false_positive_warning")
        if direction == "higher" or warning is not None:
            lines.append(display_text(warning, "false-positive warning"))
    uncertainty = display_text(result.get("uncertainty"), "uncertainty")
    lines.extend(["", "Uncertainty", uncertainty])

    signals = result.get("signals")
    if not isinstance(signals, list) or (status == "completed" and not signals):
        raise ValueError("The response is missing required evidence.")
    lines.extend(["", "Evidence"])
    for signal in signals:
        if not isinstance(signal, dict):
            raise ValueError("The response contains unreadable evidence.")
        source = signal.get("source")
        if not isinstance(source, str) or source not in EVIDENCE_SOURCES:
            raise ValueError("The response contains evidence with an unknown source.")
        summary = display_text(signal.get("summary"), "evidence summary")
        locator = display_text(signal.get("locator"), "evidence locator")
        lines.append(f"- [{EVIDENCE_SOURCES[source]}] {summary} ({locator})")
    if not signals:
        lines.append("The service returned no supporting evidence.")

    limitations = result.get("limitations")
    steps = result.get("verification_steps")
    if not isinstance(limitations, list) or not limitations:
        raise ValueError("The response is missing required limitations.")
    if not isinstance(steps, list) or not steps:
        raise ValueError("The response is missing verification guidance.")
    lines.extend(["", "Limitations"])
    lines.extend(f"- {display_text(item, 'limitation')}" for item in limitations)
    lines.extend(["", "Next verification steps"])
    lines.extend(f"- {display_text(step, 'verification step')}" for step in steps)
    if LIMIT_NO_GUARANTEE not in limitations:
        lines.extend(["", LIMIT_NO_GUARANTEE])
    return lines


def example_results(sample):
    """Yield ``(title, lines)`` pairs for each canned response in an example JSON file."""
    examples = json.loads(sample.read_bytes())
    if not isinstance(examples, list) or not examples:
        raise ValueError("The example file must contain a list of responses.")
    for example in examples:
        response = example.get("response") if isinstance(example, dict) else None
        if not isinstance(response, dict):
            raise ValueError("The example file contains an invalid response.")
        title = display_text(example.get("title"), "example title")
        yield f"Verity PoC | Example response | {title}", result_lines(response)


def main():
    """Parse CLI arguments, display example or live responses, and map errors to exit code 1."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("examples", "text", "image"))
    parser.add_argument("sample", type=Path, help="Example JSON, text, or image file")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help="Local FastAPI port (default %(default)s)",
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    try:
        if args.mode == "examples":
            displays = list(example_results(args.sample))
            exit_code = 0
        else:
            result = submit(args.sample, args.mode, args.port)
            title = f"Verity PoC | Live service | {args.mode.capitalize()} check"
            displays = [(title, result_lines(result))]
            exit_code = 0 if result["status"] in {"completed", "inconclusive", "pending"} else 1
    except UnicodeError:
        print("Invalid text encoding in sample or response.", file=sys.stderr)
    except json.JSONDecodeError:
        print("Invalid JSON in the example file or service response.", file=sys.stderr)
    except ValueError as error:
        print(error, file=sys.stderr)
    # TimeoutError subclasses OSError, and http.client.RemoteDisconnected subclasses both
    # OSError and HTTPException, so catch both before OSError.
    except TimeoutError:
        print("The local analysis service timed out.", file=sys.stderr)
    except HTTPException:
        print("The service returned an invalid HTTP response.", file=sys.stderr)
    except OSError as error:
        if error.filename is None:
            print(f"Could not reach service on {HOST}:{args.port}.", file=sys.stderr)
        else:
            print(f"Could not read the sample file: {error.strerror}", file=sys.stderr)
    else:
        blocks = (f"{title}\n\n" + "\n".join(lines) for title, lines in displays)
        print("\n\n".join(blocks))
        return exit_code
    return 1


if __name__ == "__main__":
    sys.exit(main())
