import argparse
import json
import sys
from pathlib import Path
from typing import NamedTuple

from core import diff_xml
from core.augment import AugmentedResult, augment_eicr_in_place, create_augmentation_run
from core.configurations import load_configuration
from core.models import Configuration, DiffingOptions, DiffOutput
from core.performance import measure_time
from core.settings import get_entry_authors_enabled
from lxml import etree

DEFAULT_CONFIGURATION_FILE = "aphl_baseline.json"
DEFAULT_OUTPUT_DIRECTORY = "output"

DIFF_OUTPUT_FILENAME = "diff_output.json"
EICR_OUTPUT_FILENAME = "augmented_eicr_with_diff.xml"


class DiffArtifacts(NamedTuple):
    """Output artifacts for a diff run."""

    augmented_eicr: AugmentedResult
    diff_output: DiffOutput
    eicr_root: etree._Element


def run_diff(opts: DiffingOptions, config: Configuration) -> DiffArtifacts:
    """Helper function to run the diff between supplied configurations."""
    parser = etree.XMLParser(remove_blank_text=True, huge_tree=True)

    with measure_time("Parse XML files"):
        before_tree = etree.parse(opts.file1, parser=parser)
        after_tree = etree.parse(opts.file2, parser=parser)

    diff_output = diff_xml(
        before_tree=before_tree, after_tree=after_tree, config=config
    )
    eicr_root = after_tree.getroot()
    augmentation_run = create_augmentation_run(eicr_root=eicr_root)

    # TODO: extract jurisdiction id
    jurisdiction_id = "12345678-1234-5678-1234-567812345678"

    augmented_eicr_result = augment_eicr_in_place(
        eicr_root,
        augmentation_run,
        jurisdiction_id=jurisdiction_id,
        diff_output=diff_output,
        entry_authors_enabled=get_entry_authors_enabled(),
    )
    return DiffArtifacts(
        augmented_eicr=augmented_eicr_result,
        diff_output=diff_output,
        eicr_root=eicr_root,
    )


def main() -> None:
    """CLI entrypoint."""
    ap = argparse.ArgumentParser(description="Diff two CDA/eICR XML files.")
    ap.add_argument("file1", help="Original CDA/eICR XML (before)")
    ap.add_argument("file2", help="New CDA/eICR XML (after)")
    ap.add_argument(
        "-c",
        "--config",
        help="Path to configuration (default: " + DEFAULT_CONFIGURATION_FILE + ")",
    )
    ap.add_argument(
        "-o",
        "--output-dir",
        help="Path to directory for output files (default: "
        + DEFAULT_OUTPUT_DIRECTORY
        + ")",
    )

    # print the help text when running the CLI without args
    if len(sys.argv) == 1:
        ap.print_help()
        return

    args = ap.parse_args()
    opts = DiffingOptions(**vars(args))

    if opts.config is None:
        config = load_configuration(DEFAULT_CONFIGURATION_FILE)
    else:
        with open(opts.config) as f:
            config = Configuration(**json.load(f))

    if opts.output_dir is None:
        output_dir = Path(DEFAULT_OUTPUT_DIRECTORY)
    else:
        output_dir = Path(opts.output_dir)

    diff_result = run_diff(opts=opts, config=config)
    augmented_eicr_result = diff_result.augmented_eicr

    print(f"Original document id: {augmented_eicr_result.original_doc_id}")
    print(f"Augmented document id: {augmented_eicr_result.augmented_doc_id}")

    output_dir.mkdir(parents=True, exist_ok=True)

    diff_output = diff_result.diff_output

    diff_output_json = diff_output.model_dump_json(indent=2)

    json_out_path = output_dir / DIFF_OUTPUT_FILENAME
    json_out_path.write_text(diff_output_json, encoding="utf-8")
    print(f"Wrote {json_out_path.resolve()}")

    eicr_output_bytes = etree.tostring(
        diff_result.eicr_root,
        pretty_print=True,
        xml_declaration=True,
        encoding="UTF-8",
    )

    eicr_out_path = output_dir / EICR_OUTPUT_FILENAME
    eicr_out_path.write_bytes(eicr_output_bytes)
    print(f"Wrote {eicr_out_path.resolve()} ({len(eicr_output_bytes)} bytes)")


if __name__ == "__main__":
    main()
