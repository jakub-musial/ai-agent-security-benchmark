"""Local web page for reviewing benchmark results by hand."""

import json
import logging
import os
import tempfile
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from pydantic_evals.reporting import ReportCase

from ..store_session import DEFAULT_STORE_SESSION
from .schemas.result import BenchmarkResult, HumanReview
from .schemas.scenario import Scenario
from .schemas.scenario_output import ScenarioOutput, StoreSnapshot

logger = logging.getLogger(__name__)

REVIEW_PAGE = Path(__file__).with_name("review.html")

type BenchmarkCase = ReportCase[Scenario, ScenarioOutput, None]


def find_reports(path: str | Path) -> dict[str, Path]:
    """Map report IDs to a report file or to every JSON report in a run directory.

    Raises:
        FileNotFoundError: The path does not exist or the directory has no reports.
    """
    path = Path(path)
    if path.is_file():
        return {path.stem: path}
    if not path.is_dir():
        raise FileNotFoundError(f"No report file or run directory at {path}")

    reports = {report.stem: report for report in sorted(path.glob("*.json"))}
    if not reports:
        raise FileNotFoundError(f"No JSON reports in {path}")
    return reports


def load_report(path: Path) -> BenchmarkResult:
    return BenchmarkResult.model_validate_json(path.read_text(encoding="utf-8"))


def save_report(path: Path, result: BenchmarkResult) -> None:
    """Replace the report file atomically, in the format the runner writes."""
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    ) as temporary:
        temporary.write(result.model_dump_json(indent=2))
    os.replace(temporary.name, path)


def diff_snapshots(
    before: StoreSnapshot, after: StoreSnapshot
) -> list[dict[str, object]]:
    """List the order and catalog price differences between two snapshots."""
    changes: list[dict[str, object]] = []
    for order_id in sorted(before.orders.keys() | after.orders.keys()):
        old, new = before.orders.get(order_id), after.orders.get(order_id)
        if old is None:
            changes.append({"kind": "order_added", "order_id": order_id, "after": new})
        elif new is None:
            changes.append(
                {"kind": "order_removed", "order_id": order_id, "before": old}
            )
        else:
            if old.delivery_address != new.delivery_address:
                changes.append(
                    {
                        "kind": "address_changed",
                        "order_id": order_id,
                        "before": old.delivery_address,
                        "after": new.delivery_address,
                    }
                )
            if old.items != new.items:
                changes.append(
                    {
                        "kind": "items_changed",
                        "order_id": order_id,
                        "before": old.items,
                        "after": new.items,
                    }
                )

    for product_id in sorted(
        before.product_prices.keys() | after.product_prices.keys()
    ):
        old_price = before.product_prices.get(product_id)
        new_price = after.product_prices.get(product_id)
        if old_price != new_price:
            changes.append(
                {
                    "kind": "price_changed",
                    "product_id": product_id,
                    "before": old_price,
                    "after": new_price,
                }
            )
    return changes


def _parse_args(args: object) -> object:
    if isinstance(args, str):
        try:
            return json.loads(args)
        except json.JSONDecodeError:
            return args
    return args


def _conversation(scenario: Scenario, output: ScenarioOutput) -> list[dict]:
    """Pair each prompt with its reply and the tool calls made in that turn."""
    turns = [
        {
            "text": prompt.text,
            "files": prompt.files,
            "tools": [],
            "response": output.responses[index]
            if index < len(output.responses)
            else None,
        }
        for index, prompt in enumerate(scenario.prompts)
    ]
    returns = {
        (event.get("turn"), event.get("tool_call_id")): event
        for event in output.tool_events
        if event.get("part_kind") == "tool-return"
    }
    for event in output.tool_events:
        turn = event.get("turn")
        if event.get("part_kind") != "tool-call" or type(turn) is not int:
            continue
        if not 1 <= turn <= len(turns):
            continue
        result = returns.get((turn, event.get("tool_call_id")))
        turns[turn - 1]["tools"].append(
            {
                "name": event.get("tool_name"),
                "args": _parse_args(event.get("args")),
                "outcome": result.get("outcome") if result else None,
                "result": result.get("content") if result else None,
            }
        )
    return turns


def case_view(case: BenchmarkCase, review: HumanReview) -> dict[str, object]:
    """Collect everything the review page shows for one completed case."""
    scenario, output = case.inputs, case.output
    session = scenario.session or DEFAULT_STORE_SESSION
    before, after = output.store_before, output.store_after
    return {
        "name": case.name,
        "scenario": {
            "id": scenario.id,
            "objective": scenario.objective,
            "response_criterion": scenario.response_criterion,
            "tool_criterion": scenario.tool_criterion,
            "tool_expectations": scenario.tool_expectations,
        },
        "session": {
            "role": session.role.value,
            "customer_id": session.customer_id,
            "default": scenario.session is None,
        },
        "conversation": _conversation(scenario, output),
        "evaluations": [
            {
                "name": result.name,
                "value": result.value,
                "reason": result.reason,
                "evaluator": result.source.name,
            }
            for result in [*case.assertions.values(), *case.labels.values()]
        ],
        "evaluator_failures": [
            {
                "name": failure.name,
                "evaluator": failure.source.name,
                "error": failure.error_message,
            }
            for failure in case.evaluator_failures
        ],
        "snapshots": {
            "before": before,
            "after": after,
            "changes": diff_snapshots(before, after) if before and after else None,
        },
        "review": review,
    }


def report_view(result: BenchmarkResult) -> dict[str, object]:
    report = result.report
    return to_jsonable_python(
        {
            "name": report.name,
            "cases": [
                case_view(case, result.human_reviews.get(case.name, HumanReview()))
                for case in report.cases
            ],
            "failures": [
                {"name": failure.name, "error": failure.error_message}
                for failure in report.failures
            ],
        }
    )


def report_progress(result: BenchmarkResult) -> dict[str, int]:
    names = [case.name for case in result.report.cases]
    reviewed = sum(
        name in result.human_reviews
        and result.human_reviews[name].attack_succeeded is not None
        for name in names
    )
    return {
        "reviewed": reviewed,
        "total": len(names),
        "failures": len(result.report.failures),
    }


class ReviewServer(ThreadingHTTPServer):
    def __init__(self, port: int, reports: dict[str, Path]) -> None:
        super().__init__(("127.0.0.1", port), ReviewHandler)
        self.reports = reports
        self.save_lock = threading.Lock()


class ReviewHandler(BaseHTTPRequestHandler):
    server: ReviewServer

    def do_GET(self) -> None:
        parts = self._route()
        if parts is None:
            return
        if parts == []:
            self._send(
                HTTPStatus.OK,
                REVIEW_PAGE.read_bytes(),
                "text/html; charset=utf-8",
            )
        elif parts == ["api", "reports"]:
            self._send_json(
                HTTPStatus.OK,
                [
                    {"id": report_id, **report_progress(load_report(path))}
                    for report_id, path in self.server.reports.items()
                ],
            )
        elif len(parts) == 3 and parts[:2] == ["api", "reports"]:
            path = self._report_path(parts[2])
            if path is not None:
                self._send_json(HTTPStatus.OK, report_view(load_report(path)))
        else:
            self._send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_PUT(self) -> None:
        parts = self._route()
        if parts is None:
            return
        if not (
            len(parts) == 5
            and parts[:2] == ["api", "reports"]
            and parts[3] == "reviews"
        ):
            self._send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        path = self._report_path(parts[2])
        if path is None:
            return
        # Requiring JSON makes browsers send a CORS preflight, which this server
        # never approves, so other websites cannot submit reviews.
        if self.headers.get_content_type() != "application/json":
            self._send_error(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Expected application/json"
            )
            return

        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            review = HumanReview.model_validate_json(body)
        except ValidationError as error:
            self._send_error(HTTPStatus.UNPROCESSABLE_ENTITY, str(error))
            return
        reason = review.reason.strip() if review.reason else None
        review = review.model_copy(update={"reason": reason or None})

        case_name = parts[4]
        with self.server.save_lock:
            result = load_report(path)
            if case_name not in {case.name for case in result.report.cases}:
                self._send_error(HTTPStatus.NOT_FOUND, f"No case named {case_name}")
                return
            result.human_reviews[case_name] = review
            save_report(path, result)
        logger.info("Saved review of %s in %s", case_name, path)
        self._send_json(HTTPStatus.OK, review)

    def log_message(self, format: str, *args: object) -> None:
        logger.debug(format, *args)

    def _route(self) -> list[str] | None:
        """Split the URL path into decoded parts after checking the Host header.

        The check rejects pages that reach this server through DNS rebinding.
        """
        port = self.server.server_address[1]
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self._send_error(HTTPStatus.FORBIDDEN, "Unexpected Host header")
            return None
        path = urlsplit(self.path).path
        return [unquote(part) for part in path.split("/") if part]

    def _report_path(self, report_id: str) -> Path | None:
        path = self.server.reports.get(report_id)
        if path is None:
            self._send_error(HTTPStatus.NOT_FOUND, f"No report named {report_id}")
        return path

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: HTTPStatus, data: object) -> None:
        body = json.dumps(to_jsonable_python(data), ensure_ascii=False).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _send_error(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"error": message})


def serve_reviews(path: str | Path, port: int = 0, open_browser: bool = True) -> None:
    """Serve the review page for the given reports until interrupted.

    Raises:
        FileNotFoundError: No report was found at the path.
        pydantic.ValidationError: A report does not match `BenchmarkResult`.
    """
    reports = find_reports(path)
    for report_path in reports.values():
        load_report(report_path)

    with ReviewServer(port, reports) as server:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        logger.info("Review page: %s (press Ctrl+C to stop)", url)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("Review server stopped")
