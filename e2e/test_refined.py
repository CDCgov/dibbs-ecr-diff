from syrupy.assertion import SnapshotAssertion

from e2e.helpers import FIXTURE_DIR, INVALID_FIXTURE_DIR, Pair, Uploader


def test_refined_pairs(
    uploader: Uploader, snapshot: SnapshotAssertion, entry_authors_enabled: bool
) -> None:
    """Refined eICRs test case."""
    _input_manifest, complete_manifest, _persistence_id = uploader.send_manifest(
        [
            Pair(eicr=f"{FIXTURE_DIR}/1_eICR.xml", rr=f"{FIXTURE_DIR}/1_RR.xml"),
            Pair(eicr=f"{FIXTURE_DIR}/2_eICR.xml", rr=f"{FIXTURE_DIR}/2_RR.xml"),
            Pair(eicr=f"{FIXTURE_DIR}/3_eICR.xml", rr=f"{FIXTURE_DIR}/3_RR.xml"),
            Pair(eicr=f"{FIXTURE_DIR}/4_eICR.xml", rr=f"{FIXTURE_DIR}/4_RR.xml"),
        ]
    )

    assert len(complete_manifest.files) == 4
    (file_1, file_2, file_3, file_4) = complete_manifest.files

    assert file_1.is_actionable
    assert file_2.is_actionable
    assert file_3.is_actionable
    assert not file_4.is_actionable

    # first version should not have a diff output
    assert file_1.versionNumber == 1
    assert file_1.eicr_diff_output is None

    # versions 2-4 should have diff outputs
    assert file_2.versionNumber == 2
    assert file_2.eicr_diff_output is not None
    assert file_3.versionNumber == 3
    assert file_3.eicr_diff_output is not None
    assert file_4.versionNumber == 4
    assert file_4.eicr_diff_output is not None

    # snapshot assertions
    assert uploader.read_object(complete_manifest.key) == snapshot

    for index, file_type, object_key in complete_manifest.iter_output_keys():
        # Only v2 (updated entry) and v3 (added entry) have eligible body changes.
        has_body_change = complete_manifest.files[index].versionNumber in {2, 3}
        content = uploader.read_for_snapshot(
            object_key,
            file_type,
            expect_entry_author=entry_authors_enabled and has_body_change,
        )
        assert content == snapshot(name=f"file_{index}_{file_type}")


def test_invalid_eicr_results_in_skip_behavior(
    uploader: Uploader, snapshot: SnapshotAssertion
) -> None:
    """Test DIDSkip behavior when there is an augmentation failure."""
    _, complete_manifest, _ = uploader.send_manifest(
        [
            Pair(
                eicr=f"{INVALID_FIXTURE_DIR}/1_invalid_eICR.xml",
                rr=f"{INVALID_FIXTURE_DIR}/1_invalid_RR.xml",
            )
        ]
    )

    assert complete_manifest.did_skip is True
    assert complete_manifest.error == "Processing failed during augmentation"
    assert uploader.read_object(complete_manifest.key) == snapshot
