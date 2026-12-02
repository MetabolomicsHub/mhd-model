import logging
import re
from pathlib import Path

import dateutil
import httpx2

from mhd_model.domain_utils import (
    OntologySourceReference,
    OntologySourceReferenceTemplate,
)

logger = logging.getLogger(__name__)


def fetch_ols_ontologies() -> OntologySourceReference:
    params = {"lang": "en", "size": 50, "page": 0}
    headers = {"accept": "application/json"}
    url = "https://www.ebi.ac.uk/ols4/api/v2/ontologies"
    refs: list[OntologySourceReferenceTemplate] = []

    try:
        total = 0
        for idx in range(100):
            params["page"] = idx
            logger.info("Fetch ontologies from OLS. Page: %s", idx)
            response = httpx2.get(url, params=params, headers=headers, timeout=20)
            json_data = response.json()

            ontologies = json_data.get("elements")
            for ontology in ontologies:
                base_uri = ontology.get("baseUri", None)
                if isinstance(base_uri, str):
                    base_uri = [base_uri]
                elif isinstance(base_uri, list) and base_uri:
                    base_uri = base_uri[0]
                prefix = base_uri
                ontology_id = ontology.get("ontologyId", "") or ""
                title = ontology.get("title", "") or ""
                uri = ontology.get("uri", "") or ""

                iri = ontology.get("ontologyPurl") or ontology.get("iri", "") or ""
                version = (
                    ontology.get("http://www.w3.org/2002/07/owl#versionInfo", "") or ""
                )
                if isinstance(version, list) and version:
                    version = version[-1].strip()
                    if ":" in version:
                        version = version.split(":")[-1].strip()
                if not version:
                    source_file_timestamp = (
                        ontology.get("sourceFileTimestamp", "") or ""
                    )
                    try:
                        version_datetime = dateutil.parser.parse(source_file_timestamp)
                        version = version_datetime.strftime("%Y-%m-%d")
                    except Exception:
                        version = ""

                description = ontology.get("description", "") or ""

                file = uri or iri or ""
                source_name = ontology_id
                if (
                    not prefix
                    and file
                    and file.startswith("http://purl.obolibrary.org/obo/")
                ):
                    prefix = f"http://purl.obolibrary.org/obo/{ontology_id.upper()}_"
                if not source_name:
                    logger.warning(
                        "OLS ontology has no preferred prefix for namespace %s. "
                        "Uppercase version of namespace '%s' will be used.",
                        ontology_id,
                        ontology_id.upper(),
                    )
                match = re.match(r"[A-Za-z0-9_-]+", source_name)
                if not match:
                    logger.warning(
                        "OLS ontology source name has an expected name. "
                        "This ontology source will be ignored. %s",
                        ontology_id.upper(),
                    )
                    continue
                refs.append(
                    OntologySourceReferenceTemplate(
                        name=source_name.upper(),
                        file=file,
                        version=version or "",
                        description=title or "",
                        details=description or "",
                        prefix=prefix or "",
                    )
                )

            num_elements = json_data.get("numElements")
            total_elements = json_data.get("totalElements")
            if total_elements <= num_elements + total:
                break
            total += num_elements

    except Exception as ex:
        import traceback

        traceback.print_exc()
        logger.error("Ontologies are not fetched from OLS: %s", ex)

    return OntologySourceReference(ontologies=refs)


def update_ontology_source_json():
    ref = fetch_ols_ontologies()
    file = Path("mhd_model/shared/ontology_sources.json")
    file.write_text(ref.model_dump_json(indent=2))


if __name__ == "__main__":
    update_ontology_source_json()
