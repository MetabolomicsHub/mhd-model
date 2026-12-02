from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import get_args

import click

from mhd_model.log_utils import set_basic_logging_config
from mhd_model.mhd_client import AccessionType, MhdClient


@click.command(name="fetch-mhd-accession", no_args_is_help=True)
@click.option(
    "--accession-type",
    default="mhd",
    help="""MHD accession type.
    Select mhd, legacy, test-legacy, test-mhd, dev.
    default is mhd.
    """,
)
@click.option(
    "--api-token",
    default="",
    help="""Repository API token
    It is required if api-token-file-path is not set and there is no MHD_CLIENT_API_TOKEN environment variable
    """,
)
@click.option(
    "--api-token-file-path",
    default="",
    help="""Repository API token file path
    """,
)
@click.option(
    "--dataset-repository-identifier",
    default="",
    help="""Dataset Identifier managed by repository
    """,
    required=True,
)
@click.option(
    "--output-file-path",
    default=None,
    help="Optional JSON file path to save the repository identifier and MHD accession.",
)
@click.pass_context
def get_new_accession_task(
    ctx: click.Context,
    dataset_repository_identifier: str,
    accession_type: AccessionType,
    api_token: None | str,
    api_token_file_path: None | str,
    output_file_path: None | str = None,
):
    """Returns MHD accession number for the repository dataset.
    If dataset has already a MHD accession, MHD server will return the registered accession.
    Otherwise it will create new accession. If accession type is selected as legacy,
    MHD Server will not set an MHD accession and return same repository dataset identifier.
    It returns an output with the specified format REPOSITORY_ACCESSION: MHD_ASSIGNMENT.
    REPOSITORY_ACCESSION: Dataset identifier assigned by repository.
    MHD_ASSIGNMENT: MHD accession for MHD datasets or
    Dataset identifier assigned by repository for legacy datasets
    """
    if output_file_path and Path(output_file_path).suffix != ".json":
        click.echo("Output file path must have a .json extension.")
        sys.exit(1)

    if not api_token:
        if api_token_file_path and Path(api_token_file_path).exists():
            api_token = Path(api_token_file_path).read_text().strip()
        if not api_token:
            api_token = os.environ.get("MHD_CLIENT_API_TOKEN")
            if not api_token:
                click.echo("Repository API token is not defined.")
                sys.exit(1)
    mhd_server_url = ctx.parent.obj["mhd_server_url"]
    mhd_server_api_version = ctx.parent.obj["mhd_server_api_version"]

    if accession_type not in get_args(AccessionType):
        click.echo(f"{accession_type} is not valid. Select valid accession type")
        sys.exit(1)
    set_basic_logging_config()
    try:
        client = MhdClient(
            mhd_webservice_base_url=mhd_server_url,
            api_token=api_token,
            api_version=mhd_server_api_version,
        )
        new_accession = client.get_new_mhd_accession(
            dataset_repository_identifier=dataset_repository_identifier,
            accession_type=accession_type,
        )
        repo_accession = dataset_repository_identifier
        if output_file_path:
            output_file = Path(output_file_path)
            output_file.parent.mkdir(parents=True, exist_ok=True)
            with output_file.open("w") as f:
                json.dump(
                    {
                        "repository_id": repo_accession,
                        "mhd_id": new_accession,
                    },
                    f,
                    indent=2,
                )
        click.echo(f"{new_accession}")
        return
    except Exception:
        traceback.print_exc()

    sys.exit(1)
