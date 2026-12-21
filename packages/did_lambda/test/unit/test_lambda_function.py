import importlib
import json
import traceback
from collections import Counter
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call

import pytest
from core import ChangeType
from core.augment import AugmentationRun
from did_lambda.models import (
    DIDInputFile,
    DIDInputManifest,
    DIDOutputFile,
    EICRStorageRecord,
)
from did_lambda.telemetry import (
    BatchProcessingStats,
    DocumentTelemetry,
)
from did_lambda.telemetry_helpers import (
    ConditionCode,
    make_persistence_id_with_index,
)
from did_lambda.utils import ApplicationError, InfraError
from lxml import etree

from .helpers import (
    emitted_metrics,
    make_change,
    make_result,
)

SENSITIVE_TEST_VALUES = (
    "document-id",
    "s3://bucket/patient.xml",
    "<ClinicalDocument>secret</ClinicalDocument>",
    '{"Records":["secret"]}',
)
SENSITIVE_FAILURE_TEXT = " ".join(SENSITIVE_TEST_VALUES)


@pytest.fixture
def lambda_module(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("DYNAMODB_TABLE", "did-eicr-record")
    return importlib.import_module("did_lambda.lambda_function")


def make_entry() -> DIDInputFile:
    return DIDInputFile(
        eicr="DIDInput/2026/id/jurisdiction/eicr.xml",
        rr="DIDInput/2026/id/jurisdiction/rr.xml",
        setId="set-id",
        versionNumber=1,
        jurisdictions=["TX"],
    )


def configure_manifest_record(monkeypatch: pytest.MonkeyPatch, lambda_module) -> None:
    event = SimpleNamespace(
        detail=SimpleNamespace(
            bucket=SimpleNamespace(name="bucket"),
            object=SimpleNamespace(key="DIDInput/2026/id"),
        )
    )
    monkeypatch.setattr(
        lambda_module, "S3EventBridgeNotificationEvent", lambda _body: event
    )
    monkeypatch.setattr(
        lambda_module,
        "get_input_manifest",
        lambda _bucket, _key: DIDInputManifest(Files=[make_entry()]),
    )


def assert_safe_processing_failure(
    caplog: pytest.LogCaptureFixture,
    raised,
    *,
    stage: str,
    error_type: str,
    expected_message: str,
    persistence_id_with_index: str | None,
) -> None:
    failure_logs = [
        record for record in caplog.records if record.message == "processing_failure"
    ]
    assert len(failure_logs) == 1

    log = failure_logs[0]
    log_fields = vars(log)
    assert log_fields["failure_stage"] == stage
    assert log_fields["error_type"] == error_type
    assert not log.exc_info
    assert not log.stack_info

    if persistence_id_with_index is None:
        assert "persistence_id_with_index" not in log_fields
    else:
        assert log_fields["persistence_id_with_index"] == persistence_id_with_index

    assert str(raised.value) == expected_message
    escaped_traceback = "".join(traceback.format_exception(raised.value))
    for sensitive_value in SENSITIVE_TEST_VALUES:
        assert sensitive_value not in caplog.text
        assert sensitive_value not in escaped_traceback


def test_entry_authors_default_to_enabled(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DID_ENTRY_AUTHORS_ENABLED", raising=False)

    assert lambda_module.get_entry_authors_enabled() is True


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("true", True), ("false", False), (" TrUe\t", True), (" FaLsE ", False)],
)
def test_entry_authors_setting_parses_boolean_values(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    expected: bool,
) -> None:
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)

    assert lambda_module.get_entry_authors_enabled() is expected


@pytest.mark.parametrize("setting", ["", "yes", "1", "disabled"])
def test_entry_authors_setting_rejects_invalid_values(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
) -> None:
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)

    with pytest.raises(
        ValueError, match="DID_ENTRY_AUTHORS_ENABLED must be 'true' or 'false'"
    ):
        lambda_module.get_entry_authors_enabled()


@pytest.mark.parametrize(("setting", "expected"), [("true", True), ("false", False)])
def test_get_augmented_eicr_forwards_entry_author_setting(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    expected: bool,
) -> None:
    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)
    eicr_root = etree.fromstring(b'<ClinicalDocument xmlns="urn:hl7-org:v3"/>')
    augmentation_run = AugmentationRun(
        augmentation_time="20260325120000+0000",
        version_number="1",
        original_eicr_setid_root="input-set-id",
    )
    augment_eicr = Mock()
    monkeypatch.setattr(lambda_module, "augment_eicr_in_place", augment_eicr)

    lambda_module.get_augmented_eicr(
        eicr_root,
        augmentation_run,
        jurisdiction_id="TX",
        diff_output=None,
    )

    augment_eicr.assert_called_once_with(
        eicr_root=eicr_root,
        run=augmentation_run,
        jurisdiction_id="TX",
        diff_output=None,
        entry_authors_enabled=expected,
    )


def test_lambda_handler_rejects_multiple_manifests_before_processing(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    process_sqs_record = Mock()
    monkeypatch.setattr(lambda_module, "process_sqs_record", process_sqs_record)

    with pytest.raises(InfraError) as raised:
        lambda_module.lambda_handler(
            {"Records": [{"body": "{}"}, {"body": "{}"}]}, None
        )

    process_sqs_record.assert_not_called()
    emf_objects = emitted_metrics(capsys)
    aggregate = next(item for item in emf_objects if "BatchDurationMs" in item)
    assert aggregate["ManifestsProcessed"] == [0.0]
    assert aggregate["ManifestsFailed"] == [2.0]
    assert aggregate["DocumentsProcessed"] == [0.0]
    assert aggregate["DocumentsFailed"] == [0.0]
    assert aggregate["ChangesTotal"] == [0.0]
    assert all("SectionChanges" not in item for item in emf_objects)
    assert all("EncountersProcessed" not in item for item in emf_objects)
    assert all(
        record.message
        not in {
            "document_processed",
            "xml_change",
            "documents_processed_by_condition",
        }
        for record in caplog.records
    )
    assert_safe_processing_failure(
        caplog,
        raised,
        stage="manifest_load",
        error_type="InfraError",
        expected_message="SQS event must contain exactly one manifest",
        persistence_id_with_index=None,
    )


def test_lambda_handler_emits_only_failure_metrics_for_failed_manifest(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    failure = ApplicationError("Processing failed during output_write")
    caplog.set_level("INFO")

    def fail_record(_record, stats):
        stats.documents_failed = 1
        raise failure

    monkeypatch.setattr(lambda_module, "process_sqs_record", fail_record)

    lambda_module.lambda_handler({"Records": [{"body": "{}"}]}, None)

    emf_objects = emitted_metrics(capsys)
    aggregate = next(item for item in emf_objects if "BatchDurationMs" in item)
    assert aggregate["ManifestsProcessed"] == [0.0]
    assert aggregate["ManifestsFailed"] == [1.0]
    assert aggregate["DocumentsProcessed"] == [0.0]
    assert aggregate["DocumentsFailed"] == [1.0]
    assert aggregate["ChangesTotal"] == [0.0]
    assert aggregate["BatchDurationMs"][0] >= 0
    assert all("SectionChanges" not in item for item in emf_objects)
    assert all("EncountersProcessed" not in item for item in emf_objects)
    assert all(
        record.message
        not in {
            "document_processed",
            "xml_change",
            "documents_processed_by_condition",
        }
        for record in caplog.records
    )


def test_lambda_handler_counts_successful_manifest_attempt(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_stats = []

    def process_record(_record, stats):
        observed_stats.append(stats)

    monkeypatch.setattr(lambda_module, "process_sqs_record", process_record)

    response = lambda_module.lambda_handler({"Records": [{"body": "{}"}]}, None)

    assert response == {"statusCode": 200, "message": "OK"}
    assert len(observed_stats) == 1
    assert observed_stats[0].manifests_processed == 1
    assert observed_stats[0].manifests_failed == 0


def test_lambda_handler_counts_failure_and_returns_success(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_stats = []
    failure = ApplicationError("Processing failed during manifest_load")

    def fail_record(_record, stats):
        observed_stats.append(stats)
        raise failure

    monkeypatch.setattr(lambda_module, "process_sqs_record", fail_record)

    lambda_module.lambda_handler({"Records": [{"body": "{}"}]}, None)

    assert len(observed_stats) == 1
    assert observed_stats[0].manifests_processed == 0
    assert observed_stats[0].manifests_failed == 1


def test_process_sqs_record_preserves_completion_manifest_schema(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    configure_manifest_record(monkeypatch, lambda_module)
    stats = BatchProcessingStats()
    condition = ConditionCode(code_system="2.16.840.1.113883.6.96", code="840539006")

    def process_entry(_bucket, _persistence_id, _entry, _index, condition_counts):
        condition_counts[condition] += 1
        return make_result()

    def write_completion(_bucket, _key, _body):
        assert stats.documents_processed == 0
        assert stats.encounter_counts == {}
        assert stats.documents_processed_by_condition == {}
        assert all(
            record.message not in {"document_processed", "xml_change"}
            for record in caplog.records
        )

    monkeypatch.setattr(lambda_module, "process_manifest_entry", process_entry)
    put_object = Mock(side_effect=write_completion)
    monkeypatch.setattr(lambda_module, "put_object", put_object)

    lambda_module.process_sqs_record(SimpleNamespace(json_body={}), stats)

    assert stats.documents_processed == 1
    assert stats.documents_failed == 0
    assert stats.encounter_counts == {"ambulatory": 1}
    assert stats.documents_processed_by_condition == {condition: 1}
    doc_log = next(
        record for record in caplog.records if record.message == "document_processed"
    )
    doc_fields = vars(doc_log)
    assert doc_fields["unique_condition_count"] == 0
    assert doc_fields["changes_added"] == 0
    assert doc_fields["changes_updated"] == 0
    assert doc_fields["changes_deleted"] == 0
    assert doc_fields["changes_total"] == 0
    assert all(record.message != "xml_change" for record in caplog.records)
    put_object.assert_called_once()
    bucket, key, body = put_object.call_args.args
    assert bucket == "bucket"
    assert key == "DIDCompleteV2/2026/id"
    assert json.loads(body) == {
        "DIDSkip": False,
        "Files": [
            {
                "eicr": "DIDOutputV2/2026/id/jurisdiction/eicr.xml",
                "rr": "DIDOutputV2/2026/id/jurisdiction/rr.xml",
                "setId": "input-set-id",
                "versionNumber": 1,
                "jurisdictions": ["TX"],
                "eicr_diff_output": None,
                "is_actionable": True,
            }
        ],
    }


def test_process_sqs_record_counts_document_failure_writes_error_manifest_and_rethrows(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_manifest_record(monkeypatch, lambda_module)
    failure = ApplicationError("Processing failed during output_write")

    def fail_entry(*_args):
        raise failure

    monkeypatch.setattr(lambda_module, "process_manifest_entry", fail_entry)
    put_object = Mock()
    monkeypatch.setattr(lambda_module, "put_object", put_object)
    stats = BatchProcessingStats()

    with pytest.raises(ApplicationError) as raised:
        lambda_module.process_sqs_record(SimpleNamespace(json_body={}), stats)

    assert raised.value is failure
    assert stats.documents_processed == 0
    assert stats.documents_failed == 1
    put_object.assert_called_once()
    assert all(
        record.message not in {"document_processed", "xml_change"}
        for record in caplog.records
    )


def test_process_sqs_record_discards_pending_telemetry_on_entry_failure(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_manifest_record(monkeypatch, lambda_module)
    monkeypatch.setattr(
        lambda_module,
        "get_input_manifest",
        lambda _bucket, _key: DIDInputManifest(Files=[make_entry(), make_entry()]),
    )
    failure = ApplicationError("Processing failed during output_write")
    condition = ConditionCode(code_system="2.16.840.1.113883.6.96", code="840539006")
    successful_result = make_result(
        make_change(
            ChangeType.ADDED,
            "/hl7:ClinicalDocument[1]/hl7:component[1]/hl7:section[1]",
        )
    )
    entry_attempts = 0
    pending_condition_counts = None

    def process_entry(_bucket, _persistence_id, _entry, _index, condition_counts):
        nonlocal entry_attempts, pending_condition_counts
        entry_attempts += 1
        pending_condition_counts = condition_counts
        if entry_attempts == 1:
            condition_counts[condition] += 1
            return successful_result
        raise failure

    monkeypatch.setattr(lambda_module, "process_manifest_entry", process_entry)
    put_object = Mock()
    monkeypatch.setattr(lambda_module, "put_object", put_object)
    caplog.set_level("INFO")
    stats = BatchProcessingStats()

    with pytest.raises(ApplicationError) as raised:
        lambda_module.process_sqs_record(SimpleNamespace(json_body={}), stats)

    assert raised.value is failure
    assert pending_condition_counts == {condition: 1}
    assert stats.documents_processed == 0
    assert stats.documents_failed == 1
    assert stats.changes_total == 0
    assert stats.section_change_counts == {}
    assert stats.encounter_counts == {}
    assert stats.documents_processed_by_condition == {}

    # should write the error manifest
    put_object.assert_called_once()

    # grab the error manifest payload from the Mock's args
    payload = put_object.call_args.args[2]
    assert json.loads(payload) == {
        "DIDSkip": True,
        "Error": str(failure),
    }

    assert all(
        record.message not in {"document_processed", "xml_change"}
        for record in caplog.records
    )


def test_process_sqs_record_logs_completed_document_and_reported_changes(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_manifest_record(monkeypatch, lambda_module)
    result = make_result(
        make_change(
            ChangeType.ADDED,
            "/hl7:ClinicalDocument[1]/hl7:component[2]/hl7:section[1]",
        ),
        make_change(
            ChangeType.UPDATED,
            "/hl7:ClinicalDocument[1]/hl7:component[3]/hl7:section[2]",
        ),
        make_change(
            ChangeType.DELETED,
            "/hl7:ClinicalDocument[1]/hl7:component[4]/hl7:section[3]",
        ),
        unique_condition_count=1,
    )
    monkeypatch.setattr(lambda_module, "process_manifest_entry", lambda *_args: result)
    monkeypatch.setattr(lambda_module, "put_object", Mock())
    caplog.set_level("INFO")

    lambda_module.process_sqs_record(
        SimpleNamespace(json_body={}), BatchProcessingStats()
    )

    doc_logs = [
        record for record in caplog.records if record.message == "document_processed"
    ]
    change_logs = [
        record for record in caplog.records if record.message == "xml_change"
    ]
    assert len(doc_logs) == 1
    doc_fields = vars(doc_logs[0])
    assert doc_fields["persistence_id_with_index"] == (
        result.telemetry.persistence_id_with_index
    )
    assert doc_fields["version_number"] == 1
    assert doc_fields["unique_condition_count"] == 1
    assert doc_fields["changes_added"] == 1
    assert doc_fields["changes_updated"] == 1
    assert doc_fields["changes_deleted"] == 1
    assert doc_fields["changes_total"] == 3
    assert "condition_code" not in doc_fields
    assert "condition_code_system" not in doc_fields
    assert "encounter_type" not in doc_fields

    assert [vars(record)["change_type"] for record in change_logs] == [
        "ADDED",
        "UPDATED",
        "DELETED",
    ]
    assert [vars(record)["change_path"] for record in change_logs] == [
        "/hl7:ClinicalDocument/hl7:component/hl7:section",
        "/hl7:ClinicalDocument/hl7:component/hl7:section",
        "/hl7:ClinicalDocument/hl7:component/hl7:section",
    ]
    for record in change_logs:
        fields = vars(record)
        assert fields["persistence_id_with_index"] == (
            result.telemetry.persistence_id_with_index
        )
        assert fields["version_number"] == 1
        assert "unique_condition_count" not in fields
        assert "condition_code" not in fields
        assert "condition_code_system" not in fields
        assert "section_loinc_code" not in fields
        assert "encounter_type" not in fields
        assert "changes_added" not in fields
        assert "changes_updated" not in fields
        assert "changes_deleted" not in fields
        assert "changes_total" not in fields

    logged_fields = repr([vars(record) for record in doc_logs + change_logs])
    assert "radioactive-condition-code" not in logged_fields
    assert "document-id" not in logged_fields
    assert "[1]" not in logged_fields


def test_process_manifest_entry_returns_only_after_entry_writes_succeed(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = make_entry()
    eicr_root = etree.fromstring(
        b"""
        <ClinicalDocument xmlns="urn:hl7-org:v3">
            <setId root="output-set-id"/>
        </ClinicalDocument>
        """
    )
    eicr_tree = SimpleNamespace(getroot=lambda: eicr_root)
    rr_tree = object()
    augmentation_run = object()
    condition_codes = (
        ConditionCode(code_system="2.16.840.1.113883.6.96", code="840539006"),
    )
    documents_processed_by_condition: Counter[ConditionCode] = Counter()
    input_set_id = "set-id"
    output_set_id = "output-set-id"

    monkeypatch.setattr(lambda_module, "get_before_actionable_record", lambda *_: None)
    monkeypatch.setattr(
        lambda_module,
        "get_object_xml_tree",
        Mock(side_effect=[eicr_tree, rr_tree]),
    )
    extract_conditions = Mock(return_value=condition_codes)
    monkeypatch.setattr(lambda_module, "condition_codes_from_rr", extract_conditions)
    extract_encounter_type = Mock(return_value="ambulatory")
    monkeypatch.setattr(
        lambda_module, "encounter_type_from_eicr", extract_encounter_type
    )
    monkeypatch.setattr(
        lambda_module, "create_augmentation_run", lambda *_: augmentation_run
    )
    monkeypatch.setattr(lambda_module, "get_augmented_eicr", lambda *_: b"eicr")
    monkeypatch.setattr(lambda_module, "get_augmented_rr", lambda *_: b"rr")

    operations = Mock()
    put_eicr_record = Mock()
    put_object = Mock()
    operations.attach_mock(put_eicr_record, "put_eicr_record")
    operations.attach_mock(put_object, "put_object")
    monkeypatch.setattr(lambda_module, "put_eicr_record", put_eicr_record)
    monkeypatch.setattr(lambda_module, "put_object", put_object)

    result = lambda_module.process_manifest_entry(
        "bucket", "2026/id", entry, 0, documents_processed_by_condition
    )

    assert result.output_file == DIDOutputFile(
        eicr="DIDOutputV2/2026/id/jurisdiction/eicr.xml",
        rr="DIDOutputV2/2026/id/jurisdiction/rr.xml",
        setId=input_set_id,
        versionNumber=1,
        jurisdictions=["TX"],
        is_actionable=True,
    )
    assert result.changes == ()

    assert result.telemetry == DocumentTelemetry(
        persistence_id_with_index=make_persistence_id_with_index("2026/id", 0),
        input_set_id=input_set_id,
        output_set_id=output_set_id,
        version_number=1,
        encounter_type="ambulatory",
        unique_condition_count=1,
        changes_added=0,
        changes_updated=0,
        changes_deleted=0,
    )
    assert not hasattr(result, "condition_codes")
    assert documents_processed_by_condition == {condition_codes[0]: 1}
    extract_conditions.assert_called_once_with(rr_tree)
    extract_encounter_type.assert_called_once_with(eicr_tree)
    assert operations.mock_calls == [
        call.put_object("bucket", "DIDOutputV2/2026/id/jurisdiction/eicr.xml", b"eicr"),
        call.put_object("bucket", "DIDOutputV2/2026/id/jurisdiction/rr.xml", b"rr"),
        call.put_eicr_record(ANY),
    ]
    storage_record = put_eicr_record.call_args.args[0]
    assert isinstance(storage_record, EICRStorageRecord)
    assert storage_record.model_dump(exclude={"processedAt"}) == {
        "setId": input_set_id,
        "versionNumber": 1,
        "s3Key": entry.eicr,
        "s3KeyRR": entry.rr,
        "s3KeyDiffOutput": None,
        "isActionable": True,
        "comparedToVersion": None,
    }


def test_process_manifest_entry_counts_reported_changes_once(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = make_entry()
    eicr_root = etree.fromstring(
        b"""
        <ClinicalDocument xmlns="urn:hl7-org:v3">
            <setId root="output-set-id"/>
        </ClinicalDocument>
        """
    )
    eicr_tree = SimpleNamespace(getroot=lambda: eicr_root)
    rr_tree = object()
    before_tree = object()
    changes = (
        make_change(ChangeType.ADDED),
        make_change(ChangeType.UPDATED, is_actionable=False),
        make_change(ChangeType.UPDATED),
        make_change(ChangeType.DELETED),
    )
    diff_output = SimpleNamespace(
        changes=changes,
        hasActionableChanges=True,
        model_dump_json=Mock(return_value="{}"),
    )

    monkeypatch.setattr(
        lambda_module,
        "get_before_actionable_record",
        lambda *_: SimpleNamespace(versionNumber=0, s3Key="previous-eicr.xml"),
    )
    monkeypatch.setattr(
        lambda_module,
        "get_object_xml_tree",
        Mock(side_effect=[eicr_tree, rr_tree, before_tree]),
    )
    monkeypatch.setattr(lambda_module, "condition_codes_from_rr", lambda *_: ())
    monkeypatch.setattr(
        lambda_module, "encounter_type_from_eicr", lambda *_: "ambulatory"
    )
    monkeypatch.setattr(lambda_module, "diff_xml", Mock(return_value=diff_output))
    monkeypatch.setattr(lambda_module, "create_augmentation_run", lambda *_: object())
    monkeypatch.setattr(lambda_module, "get_augmented_eicr", lambda *_: b"eicr")
    monkeypatch.setattr(lambda_module, "get_augmented_rr", lambda *_: b"rr")
    monkeypatch.setattr(lambda_module, "put_object", Mock())
    monkeypatch.setattr(lambda_module, "put_eicr_record", Mock())

    result = lambda_module.process_manifest_entry("bucket", "2026/id", entry, 0)

    assert result.changes == changes
    assert result.telemetry.changes_added == 1
    assert result.telemetry.changes_updated == 2
    assert result.telemetry.changes_deleted == 1
    assert result.telemetry.changes_total == 4


def test_process_manifest_entry_propagates_final_write_failure(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = make_entry()
    eicr_root = etree.fromstring(
        b"""
        <ClinicalDocument xmlns="urn:hl7-org:v3">
            <setId root="output-set-id"/>
        </ClinicalDocument>
        """
    )
    eicr_tree = SimpleNamespace(getroot=lambda: eicr_root)
    monkeypatch.setattr(lambda_module, "get_before_actionable_record", lambda *_: None)
    monkeypatch.setattr(
        lambda_module,
        "get_object_xml_tree",
        Mock(side_effect=[eicr_tree, object()]),
    )
    monkeypatch.setattr(lambda_module, "condition_codes_from_rr", lambda *_: ())
    monkeypatch.setattr(
        lambda_module, "encounter_type_from_eicr", lambda *_: "ambulatory"
    )
    monkeypatch.setattr(lambda_module, "create_augmentation_run", lambda *_: object())
    monkeypatch.setattr(lambda_module, "get_augmented_eicr", lambda *_: b"eicr")
    monkeypatch.setattr(lambda_module, "get_augmented_rr", lambda *_: b"rr")
    monkeypatch.setattr(lambda_module, "put_eicr_record", Mock())
    failure = RuntimeError(SENSITIVE_FAILURE_TEXT)
    put_object = Mock(side_effect=[None, failure])
    monkeypatch.setattr(lambda_module, "put_object", put_object)

    with pytest.raises(ApplicationError) as raised:
        lambda_module.process_manifest_entry("bucket", "2026/id", entry, 0)

    assert put_object.call_count == 2
    assert_safe_processing_failure(
        caplog,
        raised,
        stage="output_write",
        error_type="RuntimeError",
        expected_message="Processing failed during output_write",
        persistence_id_with_index=make_persistence_id_with_index("2026/id", 0),
    )


@pytest.mark.parametrize(
    "stage",
    ["document_load", "diff", "augmentation"],
)
def test_process_manifest_entry_sanitizes_each_processing_stage(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stage: str,
) -> None:
    before_record = SimpleNamespace(versionNumber=0, s3Key="sensitive-prior-key")
    monkeypatch.setattr(lambda_module, "get_before_actionable_record", lambda *_: None)
    eicr_tree = SimpleNamespace(getroot=lambda: object())
    monkeypatch.setattr(lambda_module, "get_object_xml_tree", lambda *_: eicr_tree)
    monkeypatch.setattr(lambda_module, "condition_codes_from_rr", lambda *_: ())
    monkeypatch.setattr(
        lambda_module, "encounter_type_from_eicr", lambda *_: "ambulatory"
    )
    monkeypatch.setattr(lambda_module, "create_augmentation_run", lambda *_: object())
    monkeypatch.setattr(lambda_module, "get_augmented_eicr", lambda *_: b"eicr")
    monkeypatch.setattr(lambda_module, "get_augmented_rr", lambda *_: b"rr")
    monkeypatch.setattr(lambda_module, "put_eicr_record", Mock())
    monkeypatch.setattr(lambda_module, "put_object", Mock())

    if stage == "document_load":
        monkeypatch.setattr(
            lambda_module,
            "get_before_actionable_record",
            Mock(side_effect=RuntimeError(SENSITIVE_FAILURE_TEXT)),
        )
    elif stage == "diff":
        monkeypatch.setattr(
            lambda_module, "get_before_actionable_record", lambda *_: before_record
        )
        monkeypatch.setattr(
            lambda_module,
            "diff_xml",
            Mock(side_effect=RuntimeError(SENSITIVE_FAILURE_TEXT)),
        )
    else:
        monkeypatch.setattr(
            lambda_module,
            "get_augmented_eicr",
            Mock(side_effect=RuntimeError(SENSITIVE_FAILURE_TEXT)),
        )

    with pytest.raises(ApplicationError) as raised:
        lambda_module.process_manifest_entry("bucket", "2026/id", make_entry(), 0)

    assert_safe_processing_failure(
        caplog,
        raised,
        stage=stage,
        error_type="RuntimeError",
        expected_message=f"Processing failed during {stage}",
        persistence_id_with_index=make_persistence_id_with_index("2026/id", 0),
    )


def test_process_sqs_record_sanitizes_manifest_load_failure(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        lambda_module,
        "S3EventBridgeNotificationEvent",
        Mock(side_effect=RuntimeError(SENSITIVE_FAILURE_TEXT)),
    )
    stats = BatchProcessingStats()

    with pytest.raises(InfraError) as raised:
        lambda_module.process_sqs_record(SimpleNamespace(json_body={}), stats)

    assert_safe_processing_failure(
        caplog,
        raised,
        stage="manifest_load",
        error_type="InfraError",
        expected_message="Unable to load manifest metadata from S3",
        persistence_id_with_index=None,
    )


def test_process_sqs_record_propagates_completion_write_infra_error(
    lambda_module,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_manifest_record(monkeypatch, lambda_module)
    condition = ConditionCode(code_system="2.16.840.1.113883.6.96", code="840539006")
    result = make_result(
        make_change(
            ChangeType.ADDED,
            "/hl7:ClinicalDocument[1]/hl7:component[1]/hl7:section[1]",
        )
    )

    def process_entry(_bucket, _persistence_id, _entry, _index, condition_counts):
        condition_counts[condition] += 1
        return result

    monkeypatch.setattr(lambda_module, "process_manifest_entry", process_entry)

    # encountering an error while writing the completion manifest should result in an InfraError
    failure = InfraError("S3 put_object failed")
    put_object = Mock(side_effect=failure)
    monkeypatch.setattr(lambda_module, "put_object", put_object)
    stats = BatchProcessingStats()

    with pytest.raises(InfraError) as raised:
        lambda_module.process_sqs_record(SimpleNamespace(json_body={}), stats)

    assert stats.documents_processed == 0
    assert stats.documents_failed == 0
    assert stats.changes_total == 0
    assert stats.section_change_counts == {}
    assert stats.encounter_counts == {}
    assert stats.documents_processed_by_condition == {}
    assert all(
        record.message not in {"document_processed", "xml_change"}
        for record in caplog.records
    )
    assert_safe_processing_failure(
        caplog,
        raised,
        stage="completion_write",
        error_type="InfraError",
        expected_message="S3 put_object failed",
        persistence_id_with_index=None,
    )
