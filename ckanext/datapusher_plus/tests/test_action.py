# encoding: utf-8

import json
import unittest.mock as mock
import uuid

import pytest

import ckan.plugins.toolkit as tk
from ckan.tests import factories, helpers

import ckanext.datapusher_plus.helpers as dph
import ckanext.datapusher_plus.jobs as dp_jobs
import ckanext.datapusher_plus.utils as dp_utils

API_TOKEN = "dp-plus-test-token-not-a-real-secret"
CALLBACK_URL_BASE = "http://ckan.test"
HOOK_URL = CALLBACK_URL_BASE + "/api/3/action/datapusher_hook"


@pytest.fixture
def dp_tables(clean_db, with_plugins, migrate_db_for):
    migrate_db_for("datapusher_plus")


@pytest.fixture
def editor_resource(dp_tables):
    editor = factories.User()
    org = factories.Organization(
        users=[{"name": editor["name"], "capacity": "editor"}])
    with mock.patch(
            "ckanext.datapusher_plus.plugin.DatapusherPlusPlugin._submit_to_datapusher"):
        dataset = factories.Dataset(
            owner_org=org["id"],
            resources=[{"url": "http://example.com/data.pdf", "format": "PDF"}])
    return editor, dataset["resources"][0]


def _editor_context(editor):
    return {"user": editor["name"], "ignore_auth": False}


def _submit_and_record_job(editor, resource, monkeypatch):
    job_id = str(uuid.uuid4())
    enqueue_job = mock.Mock(return_value=mock.Mock(id=job_id))
    monkeypatch.setattr(tk, "enqueue_job", enqueue_job)

    assert helpers.call_action(
        "datapusher_submit", _editor_context(editor),
        resource_id=resource["id"])

    job_input = enqueue_job.call_args.args[1][0]
    with pytest.raises(dp_utils.JobError):
        dp_jobs.push_to_datastore(job_input, job_id)
    return job_id


def _status_as_editor(editor, resource):
    return helpers.call_action(
        "datapusher_status", _editor_context(editor),
        resource_id=resource["id"])


@pytest.mark.ckan_config("ckan.plugins", "datastore datapusher_plus")
@pytest.mark.ckan_config("ckanext.datapusher_plus.api_token", API_TOKEN)
@pytest.mark.ckan_config("ckanext.datapusher_plus.qsv_bin", "/nonexistent/qsv")
@pytest.mark.ckan_config("ckan.datapusher.callback_url_base", CALLBACK_URL_BASE)
@pytest.mark.usefixtures("with_request_context")
class TestDatapusherStatus:

    def test_status_does_not_return_api_token_to_editor(
            self, editor_resource, monkeypatch):
        editor, resource = editor_resource
        _submit_and_record_job(editor, resource, monkeypatch)

        result = _status_as_editor(editor, resource)

        assert API_TOKEN not in json.dumps(result, default=str)

    def test_status_does_not_return_api_token_from_existing_job_row(
            self, editor_resource):
        editor, resource = editor_resource
        job_id = str(uuid.uuid4())
        dph.add_pending_job(
            job_id, api_key=API_TOKEN, job_type="push_to_datastore")
        helpers.call_action(
            "task_status_update", {},
            entity_id=resource["id"], entity_type="resource",
            task_type="datapusher_plus", key="datapusher_plus",
            value=json.dumps({"job_id": job_id}), state="complete",
            error="{}")

        result = _status_as_editor(editor, resource)

        assert API_TOKEN not in json.dumps(result, default=str)

    def test_status_still_reports_job_to_editor(
            self, editor_resource, monkeypatch):
        editor, resource = editor_resource
        job_id = _submit_and_record_job(editor, resource, monkeypatch)

        result = _status_as_editor(editor, resource)

        assert result["status"] == "pending"
        assert result["job_id"] == job_id
        assert result["task_info"]["job_id"] == job_id
        assert result["task_info"]["status"] == "pending"
        assert result["task_info"]["metadata"]["resource_id"] == resource["id"]
        assert dph.datapusher_status_description(result) == "Pending"

    def test_worker_callback_still_sends_configured_token(self):
        with mock.patch.object(dp_jobs.requests, "post") as post:
            post.return_value.status_code = 200
            dp_jobs.callback_datapusher_hook(
                HOOK_URL,
                {"metadata": {"resource_id": "res-id"}, "status": "running"})

        assert post.call_args.kwargs["headers"]["Authorization"] == API_TOKEN
