"""CLI: python -m src.report reports/example.yaml [-o out.pptx] [--csv messages.csv]"""

import argparse
import os
import subprocess
import sys
import warnings

from src.report.builder import ReportBuilder


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate a PowerPoint report from a YAML spec"
    )
    parser.add_argument("spec", help="path to the report YAML")
    parser.add_argument(
        "-o", "--output", help="output .pptx (default: report.output in spec)"
    )
    parser.add_argument("--csv", help="override the spec's source with a messages CSV")
    parser.add_argument(
        "--open", action="store_true", help="open the deck when done (macOS)"
    )
    opts = parser.parse_args(argv)

    # pandas deprecation chatter from the analysis functions isn't actionable here
    warnings.filterwarnings("ignore", category=FutureWarning)
    warnings.filterwarnings("ignore", category=DeprecationWarning)

    # analysis arg parsing inspects sys.argv; keep it clean
    sys.argv = sys.argv[:1]

    builder_kwargs = {}
    if opts.csv:
        from src.report.data import ChatData

        builder_kwargs["data"] = ChatData.load({"csv": os.path.abspath(opts.csv)})

    out = ReportBuilder.from_file(opts.spec, **builder_kwargs).build(opts.output)
    print(f"✅ Wrote {out}")
    if opts.open and sys.platform == "darwin":
        subprocess.run(["open", out], check=False)


if __name__ == "__main__":
    main()
