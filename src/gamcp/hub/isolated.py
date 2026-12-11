"""Disposable Workday connection test. Exposes only the three BFF routes."""

import argparse
import os
from datetime import timedelta
from uuid import uuid4

import uvicorn

from gamcp.changes import DirectoryChange, Proposal

from . import store
from .broker import application
from .protocol import Artifact, Submission, now
from .registry import DIRECTORY
from .security import protected_config

CONFIG = "/run/approval-config/config.json"


def seed(config):
    created = now()
    proposal = Proposal(
        proposal_id=uuid4(),
        tenant="darulghufran.org",
        requested_by="isolated-test",
        created_at=created,
        expires_at=created + timedelta(minutes=30),
        change=DirectoryChange(
            resource="user",
            operation="create",
            values={
                "primaryEmail": "sample@example.invalid",
                "givenName": "Test",
                "familyName": "Fixture",
                "orgUnitPath": "/",
            },
        ),
    )
    submission = Submission(
        id=uuid4(),
        reason="Isolated Workday connection test with synthetic data",
        items=[Artifact(approval_json=proposal.signed_bytes().decode())],
    )
    with store.transaction(config["database"]) as db:
        store.submit(db, submission, "producer", DIRECTORY)
    return submission.id


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seed", action="store_true", help="Add a fresh synthetic 30-minute request"
    )
    args = parser.parse_args()
    os.umask(0o077)
    config = protected_config(CONFIG)
    app = application(config, isolated=True)
    if args.seed:
        print(seed(config))
    else:
        seed(config)
        uvicorn.run(
            app, host="0.0.0.0", port=8766, access_log=False, proxy_headers=False
        )


if __name__ == "__main__":
    main()
