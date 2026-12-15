from cli.main import run_diff
from core.configurations import load_configuration
from core.models import ChangeType, DiffingOptions

from e2e.helpers import FIXTURE_DIR, Pair
from packages.cli.src.cli.main import DEFAULT_CONFIGURATION_FILE


def test_baseline_refined_pairs_produce_expected_changes():
    file_1 = (Pair(eicr=f"{FIXTURE_DIR}/1_eICR.xml", rr=f"{FIXTURE_DIR}/1_RR.xml"),)
    file_2 = (Pair(eicr=f"{FIXTURE_DIR}/2_eICR.xml", rr=f"{FIXTURE_DIR}/2_RR.xml"),)
    file_3 = (Pair(eicr=f"{FIXTURE_DIR}/3_eICR.xml", rr=f"{FIXTURE_DIR}/3_RR.xml"),)
    file_4 = (Pair(eicr=f"{FIXTURE_DIR}/4_eICR.xml", rr=f"{FIXTURE_DIR}/4_RR.xml"),)

    default_config = load_configuration(DEFAULT_CONFIGURATION_FILE)
    file_1_vs_file_2 = DiffingOptions(
        file1=file_1[0].eicr,
        file2=file_2[0].eicr,
    )
    v1_vs_v2 = run_diff(opts=file_1_vs_file_2, config=default_config)
    assert len(v1_vs_v2.diff_output.changes) == 1
    change_file_1_vs_file_2 = v1_vs_v2.diff_output.changes[0]
    assert change_file_1_vs_file_2.changeType == ChangeType.UPDATED
    assert change_file_1_vs_file_2.isActionable

    file_2_vs_file_3 = DiffingOptions(
        file1=file_2[0].eicr,
        file2=file_3[0].eicr,
    )
    v2_vs_v3 = run_diff(opts=file_2_vs_file_3, config=default_config)
    assert len(v2_vs_v3.diff_output.changes) == 1
    change_v2_vs_v3 = v2_vs_v3.diff_output.changes[0]

    assert change_v2_vs_v3.changeType == ChangeType.ADDED
    assert change_v2_vs_v3.isActionable

    file_3_vs_file_4 = DiffingOptions(
        file1=file_3[0].eicr,
        file2=file_4[0].eicr,
    )
    # should have no changes
    v3_vs_v4 = run_diff(opts=file_3_vs_file_4, config=default_config)
    assert len(v3_vs_v4.diff_output.changes) == 0
