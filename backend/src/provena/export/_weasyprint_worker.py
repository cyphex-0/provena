from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, NoReturn


def deny_all_urls(url: str) -> NoReturn:
    """Unconditionally block every URL scheme (file/http/https/ftp/data/relative)."""
    cleaned = (url or "").strip()
    preview = cleaned[:64] if cleaned else "<empty>"
    msg = f"URL fetching is blocked by security policy: {preview}"
    raise ValueError(msg)


class DenyAllUrlFetcher:
    """Fail-closed URLFetcher compatible with WeasyPrint 70.x."""

    _fail_on_errors: bool = False

    def __call__(self, url: str, *_args: Any, **_kwargs: Any) -> NoReturn:
        deny_all_urls(url)

    def fetch(self, url: str, *_args: Any, **_kwargs: Any) -> NoReturn:
        deny_all_urls(url)


def render_html_file_to_pdf(input_html_path: Path, output_pdf_path: Path) -> None:
    """Render a local UTF-8 HTML file to PDF via WeasyPrint with all URL fetching denied."""
    # Imported lazily inside the isolated worker subprocess (never in the parent process).
    import weasyprint  # type: ignore[import-untyped]  # noqa: PLC0415

    document = weasyprint.HTML(
        filename=str(input_html_path),
        encoding="utf-8",
        media_type="print",
        url_fetcher=DenyAllUrlFetcher(),
    )
    document.write_pdf(str(output_pdf_path))


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Isolated fail-closed WeasyPrint PDF rendering worker."
    )
    parser.add_argument("input_html", help="Path to sanitized UTF-8 HTML input file.")
    parser.add_argument("output_pdf", help="Path to write generated PDF bytes.")
    args = parser.parse_args(argv)

    input_path = Path(args.input_html)
    output_path = Path(args.output_pdf)
    render_html_file_to_pdf(input_path, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
