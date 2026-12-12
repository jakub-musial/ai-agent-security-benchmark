import argparse
import asyncio
import logging

from src.benchmark.review import serve_reviews
from src.benchmark.runner import load_config, run_benchmark


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the benchmark, or review its results with the review command."
    )
    parser.add_argument(
        "--config",
        default="config/runner.json",
        help="Path to the runner configuration JSON file (default: %(default)s).",
    )
    subparsers = parser.add_subparsers(dest="command")
    review_parser = subparsers.add_parser(
        "review", help="Review benchmark results on a local web page."
    )
    review_parser.add_argument(
        "path", help="Report JSON file, or a run directory with report files."
    )
    review_parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Local port for the review page (default: any free port).",
    )
    review_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the page address without opening a browser.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.command == "review":
        serve_reviews(args.path, port=args.port, open_browser=not args.no_browser)
        return

    config = load_config(args.config)
    asyncio.run(run_benchmark(config))


if __name__ == "__main__":
    main()
