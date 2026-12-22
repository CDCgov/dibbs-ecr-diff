import json

import pytest
from dibbs_ecr.cda import HL7_NS
from did_lambda.utils import get_did_output_key
from lxml import etree

from .helpers import (
    MockS3InputFile,
    build_doc,
    build_sqs_record,
    send_input_files,
)

COMPLETE_PREFIX = "DIDCompleteV2/"
OUTPUT_PREFIX = "DIDOutputV2/"

RR_BODY = """
<component>
    <section>
        <code code="55112-7" />
        <entry>
            <organizer>
                <code code="RR11" />
                <!-- All conditions are under the same jurisdiction for simplicity -->
                <component>
                    <observation>
                        <templateId root="2.16.840.1.113883.10.20.15.2.3.12" />
                        <value codeSystem="2.16.840.1.113883.6.96"
                            code="840539006"
                            displayName="COVID-19" />
                        <entryRelationship>
                            <organizer>
                                <participant>
                                    <participantRole>
                                        <id extension="JUR1" root="2.16.840.1.113883.4.6" />
                                        <code code="RR7" />
                                    </participantRole>
                                </participant>
                                <component>
                                    <observation>
                                        <code code="RR1" />
                                        <value code="RRVS1" />
                                    </observation>
                                </component>
                            </organizer>
                        </entryRelationship>
                    </observation>
                </component>
            </organizer>
        </entry>
    </section>
</component>
"""


def test_lambda_handler_preserves_pipeline_and_emits_success_telemetry(
    s3_client,
    bucket_name,
    dynamodb_table,
    capsys,
    caplog,
):
    from did_lambda.lambda_function import lambda_handler

    eicr_set_id = "eicr-set-id-handler"
    manifest_key, manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=build_doc(1, eicr_set_id),
                rr_body=build_doc(1, "rr-set-id-handler", RR_BODY),
                set_id=eicr_set_id,
                version_number=1,
            )
        ],
    )
    caplog.set_level("INFO")

    response = lambda_handler(
        {"Records": [build_sqs_record(bucket_name, manifest_key).raw_event]},
        None,
    )

    assert response == {"statusCode": 200, "message": "OK"}

    manifest_file = manifest.files[0]

    for fallback_basename, source_key in (
        ("eICR.xml", manifest_file.eicr),
        ("RR.xml", manifest_file.rr),
    ):
        output_key = get_did_output_key(
            root_prefix=OUTPUT_PREFIX,
            persistence_id=persistence_id,
            source_key=source_key,
            fallback_basename=fallback_basename,
        )
        response = s3_client.get_object(Bucket=bucket_name, Key=output_key)
        assert response["ResponseMetadata"]["HTTPStatusCode"] == 200

    completion = s3_client.get_object(
        Bucket=bucket_name,
        Key=f"{COMPLETE_PREFIX}{persistence_id}",
    )
    assert completion["ResponseMetadata"]["HTTPStatusCode"] == 200

    stored_record = dynamodb_table.get_item(
        Key={"setId": eicr_set_id, "versionNumber": 1}
    )["Item"]
    assert stored_record["s3Key"] == manifest_file.eicr
    assert stored_record["s3KeyRR"] == manifest_file.rr
    assert stored_record["isActionable"] is True

    emf_objects = [
        payload
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("{") and "_aws" in (payload := json.loads(line))
    ]
    aggregate = next(item for item in emf_objects if "BatchDurationMs" in item)
    assert aggregate["ManifestsProcessed"] == [1.0]
    assert aggregate["ManifestsFailed"] == [0.0]
    assert aggregate["DocumentsProcessed"] == [1.0]
    assert aggregate["DocumentsFailed"] == [0.0]
    assert aggregate["ChangesTotal"] == [0.0]

    encounter = next(item for item in emf_objects if "EncountersProcessed" in item)
    assert encounter["encounter_type"] == "unknown"
    assert encounter["EncountersProcessed"] == [1.0]
    assert all("SectionChanges" not in item for item in emf_objects)

    document_log = next(
        record for record in caplog.records if record.message == "document_processed"
    )
    document_fields = vars(document_log)
    assert document_fields["version_number"] == 1
    assert document_fields["jurisdiction_condition_codes"] == {"JUR1": {"840539006"}}
    assert document_fields["persistence_id_with_index"] == f"{persistence_id}:0"
    assert document_fields["changes_added"] == 0
    assert document_fields["changes_updated"] == 0
    assert document_fields["changes_deleted"] == 0
    assert document_fields["changes_total"] == 0
    assert eicr_set_id not in caplog.text
    assert all(record.message != "xml_change" for record in caplog.records)


def test_lambda_handler_identifies_each_manifest_entry_by_persistence_id_and_index(
    s3_client,
    bucket_name,
    dynamodb_table,
    caplog,
):
    from did_lambda.lambda_function import lambda_handler

    set_ids = ("first-eicr-set-id", "second-eicr-set-id")
    manifest_key, _manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=build_doc(1, set_id),
                rr_body=build_doc(1, f"rr-{set_id}", RR_BODY),
                set_id=set_id,
                version_number=1,
            )
            for set_id in set_ids
        ],
    )
    caplog.set_level("INFO")

    response = lambda_handler(
        {"Records": [build_sqs_record(bucket_name, manifest_key).raw_event]},
        None,
    )

    assert response == {"statusCode": 200, "message": "OK"}
    document_logs = [
        record for record in caplog.records if record.message == "document_processed"
    ]
    assert [vars(record)["persistence_id_with_index"] for record in document_logs] == [
        f"{persistence_id}:0",
        f"{persistence_id}:1",
    ]
    assert all(set_id not in caplog.text for set_id in set_ids)


def test_process_manifest_entry_with_single_file(
    s3_client, bucket_name, dynamodb_table
):
    from did_lambda.lambda_function import process_manifest_entry

    eicr_set_id = "eicr-set-id-1"
    version_number = 1

    eicr_body = build_doc(version_number, eicr_set_id)
    rr_body = build_doc(version_number, "rr-set-id-1", RR_BODY)

    _manifest_key, manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=eicr_body,
                rr_body=rr_body,
                set_id=eicr_set_id,
                version_number=version_number,
            )
        ],
    )

    manifest_file = manifest.files[0]
    process_manifest_entry(bucket_name, persistence_id, manifest_file, 0)

    record = dynamodb_table.get_item(
        Key={"setId": eicr_set_id, "versionNumber": version_number}
    )["Item"]

    # dynamodb should have a record for our processed file
    assert record["s3Key"] == manifest_file.eicr
    assert record["s3KeyRR"] == manifest_file.rr
    assert record["s3KeyDiffOutput"] is None
    assert record["isActionable"] is True
    assert record["comparedToVersion"] is None

    # make sure the augmented eicr/rr were correctly put in DIDOutputV2/
    for fallback_basename, input_key in (
        ("eICR.xml", manifest_file.eicr),
        ("RR.xml", manifest_file.rr),
    ):
        output_key = get_did_output_key(
            root_prefix=OUTPUT_PREFIX,
            persistence_id=persistence_id,
            source_key=input_key,
            fallback_basename=fallback_basename,
        )
        response = s3_client.get_object(Bucket=bucket_name, Key=output_key)
        assert response["ResponseMetadata"]["HTTPStatusCode"] == 200


def test_process_manifest_entry_with_unrefined_pair(
    s3_client, bucket_name, dynamodb_table
):
    from did_lambda.lambda_function import process_manifest_entry

    eicr_set_id = "eicr-set-id-1"
    version_number = 1

    eicr_body = build_doc(version_number, eicr_set_id)
    rr_body = build_doc(version_number, "rr-set-id-1", RR_BODY)

    _manifest_key, manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=eicr_body,
                rr_body=rr_body,
                set_id=eicr_set_id,
                version_number=version_number,
            )
        ],
    )

    manifest_file = manifest.files[0]
    process_manifest_entry(bucket_name, persistence_id, manifest_file, 0)

    record = dynamodb_table.get_item(
        Key={"setId": eicr_set_id, "versionNumber": version_number}
    )["Item"]

    # dynamodb should have a record for our processed file
    assert record["s3Key"] == manifest_file.eicr
    assert record["s3KeyRR"] == manifest_file.rr
    assert record["s3KeyDiffOutput"] is None
    assert record["isActionable"] is True
    assert record["comparedToVersion"] is None

    # make sure the augmented eicr/rr were correctly put in DIDOutputV2/
    for fallback_basename, input_key in (
        ("eICR.xml", manifest_file.eicr),
        ("RR.xml", manifest_file.rr),
    ):
        output_key = get_did_output_key(
            root_prefix=OUTPUT_PREFIX,
            persistence_id=persistence_id,
            source_key=input_key,
            fallback_basename=fallback_basename,
        )

        response = s3_client.get_object(Bucket=bucket_name, Key=output_key)
        assert response["ResponseMetadata"]["HTTPStatusCode"] == 200
        assert output_key.endswith(fallback_basename)


def test_process_manifest_entry_with_remainder_rr(
    s3_client, bucket_name, dynamodb_table
):
    from did_lambda.lambda_function import process_manifest_entry

    eicr_set_id = "eicr-set-id-1"
    version_number = 1

    eicr_body = build_doc(version_number, eicr_set_id)
    rr_body = build_doc(version_number, "rr-set-id-1", RR_BODY)

    _manifest_key, manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=eicr_body,
                rr_body=rr_body,
                set_id=eicr_set_id,
                version_number=version_number,
                path_type="remainder_rr",
            )
        ],
    )

    manifest_file = manifest.files[0]
    process_manifest_entry(bucket_name, persistence_id, manifest_file, 0)

    record = dynamodb_table.get_item(
        Key={"setId": eicr_set_id, "versionNumber": version_number}
    )

    # dynamodb should not have a record for our processed file
    assert "Item" not in record

    # make sure the remainder RR was passed to DIDOutputV2/
    rr_out_key = get_did_output_key(
        root_prefix=OUTPUT_PREFIX,
        persistence_id=persistence_id,
        source_key=manifest_file.rr,
        fallback_basename="RR.xml",
    )

    response = s3_client.get_object(Bucket=bucket_name, Key=rr_out_key)
    assert response["ResponseMetadata"]["HTTPStatusCode"] == 200

    # an eicr should not have been written to DIDOutputV2/
    eicr_out_key = get_did_output_key(
        root_prefix=OUTPUT_PREFIX,
        persistence_id=persistence_id,
        source_key=manifest_file.eicr,
        fallback_basename="eICR.xml",
    )

    with pytest.raises(s3_client.exceptions.NoSuchKey):
        s3_client.get_object(Bucket=bucket_name, Key=eicr_out_key)


@pytest.mark.parametrize("setting", ["true", "false"])
def test_process_sqs_record_with_eicr_diff(
    s3_client, bucket_name, dynamodb_table, monkeypatch, setting
):
    from did_lambda.lambda_function import process_sqs_record
    from did_lambda.telemetry import BatchProcessingStats

    monkeypatch.setenv("DID_ENTRY_AUTHORS_ENABLED", setting)

    eicr_set_id = "eicr-set-id-1"
    rr_set_id = "rr-set-id-1"
    stats = BatchProcessingStats()

    eicr_body_1 = build_doc(
        version_number=1,
        set_id=eicr_set_id,
        body="""
            <component>
                <structuredBody>
                    <component>
                        <section>
                            <entry>
                                <observation>
                                    <code code="75323-6"></code>
                                    <statusCode code="active" />
                                </observation>
                            </entry>
                        </section>
                    </component>
                </structuredBody>
            </component>
        """,
    )

    rr_body_1 = build_doc(version_number=1, set_id=rr_set_id, body=RR_BODY)

    manifest_key_1, manifest_1, persistence_id_1 = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=eicr_body_1,
                rr_body=rr_body_1,
                set_id=eicr_set_id,
                version_number=1,
            )
        ],
    )

    # process first input manifest
    process_sqs_record(build_sqs_record(bucket_name, manifest_key_1), stats)

    eicr_body_2 = build_doc(
        version_number=2,
        set_id=eicr_set_id,
        body="""
            <component>
                <structuredBody>
                    <component>
                        <section>
                            <entry>
                                <observation>
                                    <code code="75323-6"></code>
                                    <statusCode code="completed" />
                                </observation>
                            </entry>
                        </section>
                    </component>
                </structuredBody>
            </component>
        """,
    )
    rr_body_2 = build_doc(version_number=2, set_id=rr_set_id, body=RR_BODY)

    manifest_key_2, manifest_2, persistence_id_2 = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=eicr_body_2,
                rr_body=rr_body_2,
                set_id=eicr_set_id,
                version_number=2,
            )
        ],
    )

    # process second input manifest
    process_sqs_record(build_sqs_record(bucket_name, manifest_key_2), stats)

    assert stats.documents_processed == 2

    # ensure all files exist in DIDOutputV2
    for manifest, persistence_id in (
        (manifest_1, persistence_id_1),
        (manifest_2, persistence_id_2),
    ):
        assert len(manifest.files) == 1
        manifest_file = manifest.files[0]
        for fallback_basename, input_key in (
            ("eICR.xml", manifest_file.eicr),
            ("RR.xml", manifest_file.rr),
        ):
            output_key = get_did_output_key(
                root_prefix=OUTPUT_PREFIX,
                persistence_id=persistence_id,
                source_key=input_key,
                fallback_basename=fallback_basename,
            )
            response = s3_client.get_object(Bucket=bucket_name, Key=output_key)
            assert response["ResponseMetadata"]["HTTPStatusCode"] == 200
            if fallback_basename == "eICR.xml":
                root = etree.fromstring(response["Body"].read())
                body_authors = root.xpath(
                    "./hl7:component/hl7:structuredBody//hl7:author["
                    "hl7:assignedAuthor/hl7:assignedAuthoringDevice/"
                    "hl7:softwareName[@code='document-differencing']]",
                    namespaces=HL7_NS,
                )
                assert bool(body_authors) == (
                    setting == "true" and manifest_file.versionNumber == 2
                )

    # ensure records exist in DB
    record_1 = dynamodb_table.get_item(Key={"setId": eicr_set_id, "versionNumber": 1})[
        "Item"
    ]
    record_2 = dynamodb_table.get_item(Key={"setId": eicr_set_id, "versionNumber": 2})[
        "Item"
    ]

    # v2 record should have been diffed with actionable changes against v1
    assert record_1["versionNumber"] == 1
    assert record_2["versionNumber"] == 2
    assert record_2["comparedToVersion"] == 1
    assert record_2["isActionable"] is True
    assert record_2["s3KeyDiffOutput"] is not None

    response = s3_client.get_object(
        Bucket=bucket_name,
        Key=record_2["s3KeyDiffOutput"],
    )
    diff = json.loads(response["Body"].read())

    assert diff["hasActionableChanges"] is True
    assert any(change["isActionable"] for change in diff["changes"])

    # ensure complete manifest was written
    for persistence_id in (persistence_id_1, persistence_id_2):
        response = s3_client.get_object(
            Bucket=bucket_name,
            Key=f"{COMPLETE_PREFIX}{persistence_id}",
        )
        assert response["ResponseMetadata"]["HTTPStatusCode"] == 200


def test_process_sqs_record_writes_complete_error_manifest(
    s3_client, bucket_name, dynamodb_table
):
    from did_lambda.lambda_function import process_sqs_record
    from did_lambda.telemetry import BatchProcessingStats
    from did_lambda.utils import ApplicationError

    stats = BatchProcessingStats()
    manifest_key, _manifest, persistence_id = send_input_files(
        s3_client,
        bucket_name=bucket_name,
        input_files=[
            MockS3InputFile(
                eicr_body=b"invalid XML",
                rr_body=build_doc(1, "rr-set-id-1", RR_BODY),
                set_id="eicr-set-id-1",
                version_number=1,
            )
        ],
    )

    # the invalid eicr_body should raise an ApplicationError during parsing
    with pytest.raises(ApplicationError) as exc:
        process_sqs_record(build_sqs_record(bucket_name, manifest_key), stats)

    assert str(exc.value) == "Processing failed during document_load"
    assert stats.documents_processed == 0
    assert stats.documents_failed == 1

    response = s3_client.get_object(
        Bucket=bucket_name,
        Key=f"{COMPLETE_PREFIX}{persistence_id}",
    )

    assert response["ResponseMetadata"]["HTTPStatusCode"] == 200
    assert json.loads(response["Body"].read()) == {
        "DIDSkip": True,
        "Error": "Processing failed during document_load",
    }


def test_process_sqs_record_rejects_manifest_key_without_persistence_id(
    s3_client, bucket_name
):
    from did_lambda.lambda_function import process_sqs_record
    from did_lambda.telemetry import BatchProcessingStats
    from did_lambda.utils import InfraError

    # pass invalid manifest_key, which would result in an InfraError in the manifest_load stage
    record = build_sqs_record(bucket_name, "DIDInput")
    stats = BatchProcessingStats()

    with pytest.raises(InfraError) as exc:
        process_sqs_record(record, stats)

    assert str(exc.value) == "Unable to load manifest metadata from S3"
