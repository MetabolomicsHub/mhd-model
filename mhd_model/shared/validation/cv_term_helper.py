import json
import logging
import pathlib
from typing import Any, TypeVar

import bioregistry
import httpx2
from cachetools import TTLCache, cached
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic.alias_generators import to_camel, to_pascal

from mhd_model.shared.base import CvTerm
from mhd_model.shared.cv_definitions import OTHER_COMMON_CV_DEFINITIONS
from mhd_model.shared.model import CvDefinition
from mhd_model.shared.validation.base_cv_term_helper import BaseCvTermHelper
from mhd_model.shared.validation.definitions import ParentCvTerm

logger = logging.getLogger(__name__)

T = TypeVar("T")


class OlsBaseModel(BaseModel):
    """Base model class to convert python attributes to camel case"""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=to_camel,
        json_schema_serialization_defaults_required=True,
        field_title_generator=lambda field_name, field_info: to_pascal(
            field_name.replace("_", " ").strip()
        ),
    )


class OlsSearchModel[T](OlsBaseModel):
    page: int
    num_elements: int
    total_pages: int
    total_elements: int
    elements: list[T]


class ChildrenSearchModel(OlsBaseModel):
    curie: str
    has_hierarchical_children: bool
    has_direct_children: bool
    iri: str
    is_obsolete: bool
    label: str
    ontology_preferred_prefix: str

    @field_validator("label", mode="before")
    @classmethod
    def label_validator(cls, value: list[str] | Any | None) -> str:
        if value is None:
            return ""
        if isinstance(value, list):
            return value[0] if value else ""
        return str(value)


@cached(
    key=lambda url, params, headers, *args, **kwargs: (
        url,
        json.dumps(params, sort_keys=True),
        json.dumps(headers, sort_keys=True),
    ),
    cache=TTLCache(maxsize=2048, ttl=600),
)
def search_ols(
    url: str, params: dict, headers: dict, timeout: int = 10
) -> tuple[int, dict[str, Any]]:
    result = httpx2.get(url, params=params, headers=headers, timeout=timeout)
    if result.status_code in {200, 201}:
        return result.status_code, result.json()
    logger.warning(
        "Could not find CV term: %s %s",
        result.status_code,
        json.dumps(params, sort_keys=True),
    )
    return result.status_code, {}


class CvTermHelper(BaseCvTermHelper):
    def __init__(self) -> None:
        self.cache: dict[str, None | dict[str, CvTerm]] = {}
        self.search_cache: dict[str, tuple[bool, str | None]] = {}
        self.cv_term_cache: dict[str, None | CvTerm] = {}

    def get_ontology_definition(self, ontology_name: str) -> None | CvDefinition:
        if not ontology_name:
            return None
        try:
            url = (
                "https://www.ebi.ac.uk/ols4/api/v2/ontologies/" + ontology_name.lower()
            )
            response = search_ols(url=url)
            response.raise_for_status()
            json_response: dict = response.json()
            base_uri = json_response.get("baseUris", [])

            return CvDefinition(
                name=json_response.get("label", [""])[0] or json_response.get("title"),
                uri=json_response.get("versionIri")
                or json_response.get("iri")
                or json_response.get("ontologyIri", None),
                prefix=base_uri[0] if base_uri else None,
                label=json_response.get("preferredPrefix", "").upper()
                or json_response.get("ontologyId", "").upper()
                or None,
            )
        except Exception as e:
            logger.error(
                "Error while fetching ontology definition from OLS: '%s' - %s",
                ontology_name,
                e,
            )
            return None

    def save_children(self, parent: ParentCvTerm, children: dict[str, CvTerm]) -> None:
        file_path = self.get_children_cache_file_path(parent)
        children_dict = {x: y.model_dump() for x, y in children.items()}
        with file_path.open("w") as f:
            f.write(
                json.dumps(
                    {
                        "parent": parent.model_dump(),
                        "children": children_dict,
                    },
                    indent=2,
                )
            )

    def get_children_cache_file_path(self, parent: ParentCvTerm) -> pathlib.Path:
        parent_path = pathlib.Path("cache")
        parent_path.mkdir(parents=True, exist_ok=True)
        parent_option = "p" if parent.allow_parent else "_"
        leaf_option = "l" if parent.allow_parent else "_"
        name_prefix = (
            parent.cv_term.accession.replace(":", "_") if parent.cv_term else ""
        )
        file_path = parent_path / pathlib.Path(
            f"{name_prefix}_children_{parent_option}_{leaf_option}.json"
        )
        return file_path

    def load_children(self, parent: ParentCvTerm) -> None | dict[str, CvTerm]:
        file_path = self.get_children_cache_file_path(parent)
        if file_path in self.cache:
            self.cache[file_path]
        if not file_path.exists():
            return None
        try:
            logger.debug(
                "Loading children CV Terms for %s - %s: %s",
                parent.cv_term.accession,
                parent.cv_term.name,
                file_path,
            )
            with file_path.open() as f:
                data = json.load(f)
            object_map = {
                x: CvTerm.model_validate(y) for x, y in data["children"].items()
            }
            # key = (parent.cv_term.source, parent.cv_term.accession)
            # if key not in self.cache:
            self.cache[file_path] = object_map
            logger.debug("Children CV Terms are loaded. %s", file_path)
            return object_map
        except Exception as ex:
            logger.exception("Failed to load children CV Terms: %s", ex)
            return None

    def get_uri_with_custom_convertor(self, cv_term: CvTerm) -> None | str:
        source = cv_term.source
        cv_definition = OTHER_COMMON_CV_DEFINITIONS.get(source.upper())
        parent_uri = None
        accession = cv_term.source

        if cv_definition:
            accession = cv_term.accession
            if not accession:
                return ""
            if accession.startswith(cv_definition.prefix):
                parent_uri = accession
            elif ":" in accession:
                parent_uri = cv_definition.prefix + accession.split(":")[1]
            else:
                parent_uri = cv_definition.prefix + accession
        else:
            return None
        return parent_uri
        # search.page

    def get_uri(self, cv_term: CvTerm) -> str | None:
        if cv_term.accession and (
            cv_term.accession.startswith("http://")
            or cv_term.accession.startswith("https://")
        ):
            return cv_term.accession
        uri = None
        if cv_term and ":" in cv_term.accession:
            uri = self.get_uri_with_custom_convertor(cv_term)
            if not uri:
                prefix, identifier = cv_term.accession.split(":")
                uri = bioregistry.get_default_iri(prefix, identifier)
                if uri and isinstance(uri, str) and "iri=" in uri:
                    return uri.split("iri=")[-1]

        return uri or None

    def get_curie(self, cv_term: CvTerm) -> str | None:
        result, _ = self.find_cv_term_with_accession(
            source=cv_term.source, accession=cv_term.accession
        )
        return result.accession if result else None

    def find_cv_term_with_accession(
        self, source: str, accession: str, allow_obsoletes: bool = True
    ) -> tuple[CvTerm, list[str]]:

        curi = accession
        if accession and (accession.startswith(("http://", "https://"))):
            if source.upper() == "EDAM" and accession:
                curi = f"EDAM:{accession.rstrip('/').split('/')[-1]}"
            else:
                curi = bioregistry.curie_from_iri(accession)

        params = {
            "q": curi.lower(),
            "ontology": source.lower(),
            "type": "class,property,individual",
            "exact": True,
            "format": "json",
            "start": 0,
            "rows": 1,
            "local": False,
            "lang": "en",
        }
        if not allow_obsoletes:
            params["obsoletes"] = False
        params["queryFields"] = "obo_id,iri,short_form"
        params["fieldList"] = "iri,obo_id,label,short_form,ontology_prefix,synonym"
        children_subpath = "/search"
        ols4_base_url = "https://www.ebi.ac.uk/ols4/api"
        url = ols4_base_url + children_subpath

        headers = {"Accept": "application/json"}
        try:
            logger.debug("Searching %s", url)
            status_code, result_json = search_ols(url, params, headers, timeout=10)
            if status_code == 404:
                return None, []
            docs = result_json.get("response", {}).get("docs")
            if not docs:
                return None, []
            label = docs[0].get("label", "")
            synonym = docs[0].get("synonym", []) or []
            return CvTerm(
                accession=accession,
                name=label,
                source=source,
            ), synonym
        except Exception as ex:
            logger.exception(ex)
            return None, []

    def find_cv_term(
        self,
        source: str,
        accession_or_label: str,
        matched_accession: None | str = None,
        allow_synonym_search: bool = False,
        allow_obsoletes: bool = True,
    ) -> None | CvTerm:
        key = (source, accession_or_label, matched_accession, allow_synonym_search)
        if self.cv_term_cache.get(key):
            return self.cv_term_cache[key]
        if not source or not accession_or_label:
            raise ValueError("Source and accession_or_label must be provided")
        search_by_accession = None
        is_accession_input = len(accession_or_label.split(":")) == 2
        if matched_accession:
            search_by_accession = matched_accession
        if not search_by_accession and is_accession_input:
            search_by_accession = accession_or_label

        if search_by_accession:
            term_result, synonym = self.find_cv_term_with_accession(
                source=source, accession=search_by_accession
            )
            if term_result:
                if is_accession_input:
                    if key not in self.cache or not self.cv_term_cache[key]:
                        self.cv_term_cache[key] = term_result
                    return term_result
                else:
                    if (
                        term_result.name.lower() == accession_or_label.lower()
                        or accession_or_label.lower() in {x.lower() for x in synonym}
                    ):
                        if key not in self.cv_term_cache or not self.cv_term_cache[key]:
                            self.cv_term_cache[key] = term_result
                        return term_result

        label = accession_or_label.strip().lower()
        source_list = [x.strip().lower() for x in source.split(",") if x and x.strip()]
        params = {
            "q": label,
            "ontology": ",".join(source_list),
            "type": "class,property,individual",
            "exact": True,
            "format": "json",
            "start": 0,
            "rows": len(source_list) * 2,
            "local": False,
            "lang": "en",
            # "isLeaf": (
            #     True if parent_cv_term and parent_cv_term.allow_only_leaf else False
            # ),
        }
        if not allow_obsoletes:
            params["obsoletes"] = False
        if allow_synonym_search:
            params["queryFields"] = "obo_id,iri,label,short_form,synonym"
            params["fieldList"] = "iri,obo_id,label,short_form,ontology_prefix,synonym"
        else:
            params["queryFields"] = "obo_id,iri,label,short_form"
            params["fieldList"] = "iri,obo_id,label,short_form,ontology_prefix"

        children_subpath = "/search"
        ols4_base_url = "https://www.ebi.ac.uk/ols4/api"
        url = ols4_base_url + children_subpath

        headers = {"Accept": "application/json"}
        try:
            logger.debug("Searching %s", url)
            status_code, result_json = search_ols(url, params, headers, timeout=10)
            if status_code == 404:
                self.search_cache[key] = None
                return self.search_cache[key]
            docs = result_json.get("response", {}).get("docs")
            results = []
            for doc in docs or []:
                obo_id = doc.get("obo_id", "")
                iri = doc.get("iri", "")
                label = doc.get("label", "")
                # synonyms = docs[0].get("synonym", [])
                ontology_prefix = doc.get("ontology_prefix", "").lower()
                if ontology_prefix not in source_list:
                    logger.warning(
                        "CV Term %s not found in %s", accession_or_label, source
                    )
                    continue
                # uppercase_source = source.upper()
                if obo_id == label and len(source_list) == 1:
                    result_source = source_list[0].upper()
                else:
                    result_source = (
                        ontology_prefix.upper() or obo_id.split(":")[0].upper()
                    )
                    if obo_id.upper() == result_source.upper():
                        result_source = (
                            source_list[0].upper() if len(source_list) == 1 else ""
                        )
                if ":" in obo_id:
                    result_accession = obo_id
                else:
                    result_accession = iri
                term = CvTerm(
                    accession=result_accession,
                    name=label,
                    source=result_source,
                )

                results.append(term)
            source_order = {x.lower(): idx for idx, x in enumerate(source_list)}
            results.sort(key=lambda x: source_order.get(x.source.lower(), 1000))
            selected = results[0] if results else None
            if key not in self.cv_term_cache or not self.cv_term_cache[key]:
                self.cv_term_cache[key] = selected
            return selected
        except Exception as ex:
            logger.exception("Failed to find cv term: %s", ex)
            return None

    def check_cv_term(
        self,
        cv_term: CvTerm,
        parent_cv_term: None | ParentCvTerm = None,
        allow_synonym_search: bool = False,
        allow_obsoletes: bool = True,
    ) -> tuple[bool, None | str]:
        if not cv_term.accession or not cv_term.name or not cv_term.source:
            message = f"Invalid cv term [{cv_term.source}, {cv_term.accession}, {cv_term.name}]"
            logger.error(message)
            return False, message
        if not parent_cv_term or not parent_cv_term.cv_term:
            term = self.find_cv_term(
                cv_term.source,
                cv_term.accession,
                allow_synonym_search=allow_synonym_search,
            )
            if not term:
                return False, f"CV term {cv_term.accession} not found"
            return True, ""
        parent = parent_cv_term.cv_term if parent_cv_term else None

        if parent and (not parent.accession or not parent.name or not parent.source):
            message = f"Invalid cv term parent [{parent.source}, {parent.accession}, {parent.name}"
            logger.error(message)
            return False, message

        key = ",".join([str(cv_term), str(parent), str(allow_synonym_search)])

        if key in self.search_cache:
            return self.search_cache[key]

        children_subpath = "/search"
        if parent_cv_term:
            logger.debug(
                "Check CV term %s - %s whether is child of %s %s",
                cv_term.accession,
                cv_term.name,
                parent_cv_term.cv_term.accession,
                parent_cv_term.cv_term.name,
            )
        else:
            logger.debug("Check CV term %s - %s", cv_term.accession, cv_term.name)

        # TODO: REMOVE after OLS service patch
        accession = cv_term.accession
        search_ontology = (cv_term.source or "").lower()
        params = {
            "q": accession.lower(),
            "type": "class,property,individual",
            "exact": True,
            "start": 0,
            "rows": 1,
            # "local": False,
            "format": "json",
            "lang": "en",
            # "isLeaf": (
            #     True if parent_cv_term and parent_cv_term.allow_only_leaf else False
            # ),
        }
        if not allow_obsoletes:
            params["obsoletes"] = False
        if allow_synonym_search:
            params["queryFields"] = "obo_id,short_form,iri,synonym"
            params["fieldList"] = "iri,obo_id,label,short_form,ontology_prefix,synonym"
        else:
            params["queryFields"] = "obo_id,short_form,iri"
            params["fieldList"] = "iri,obo_id,label,short_form,ontology_prefix"
        if search_ontology:
            params["ontology"] = search_ontology

        ols4_base_url = "https://www.ebi.ac.uk/ols4/api"
        url = ols4_base_url + children_subpath
        parent_uri = self.get_uri(parent_cv_term.cv_term)
        params["allChildrenOf"] = parent_uri
        logger.debug(
            "%s: %s in cv %s, parent %s",
            url,
            accession,
            cv_term.source,
            parent_uri,
        )

        headers = {"Accept": "application/json"}
        try:
            logger.debug("Searching %s", url)
            status_code, result_json = search_ols(url, params, headers, timeout=10)
            if status_code == 404:
                self.search_cache[key] = (
                    False,
                    f"{cv_term.source} is not valid or {accession} is not in ontology {cv_term.source}",
                )
                return self.search_cache[key]
            docs = result_json.get("response", {}).get("docs")
            if docs:
                obo_id = docs[0].get("obo_id", "")
                iri_id = docs[0].get("iri", "")
                synonyms = docs[0].get("synonym", []) or []
                synonyms_lower_set = {s.lower() for s in synonyms}
                if accession.lower() in {obo_id.lower(), iri_id.lower()} and (
                    docs[0].get("label", "").lower() == cv_term.name.lower()
                    or (
                        allow_synonym_search
                        and cv_term.name.lower() in synonyms_lower_set
                    )
                ):
                    if parent_cv_term:
                        logger.debug(
                            "CV term %s - %s is child of %s %s",
                            cv_term.accession,
                            cv_term.name,
                            (
                                parent_cv_term.cv_term.accession
                                if parent_cv_term
                                else None
                            ),
                            parent_cv_term.cv_term.name if parent_cv_term else None,
                        )
                    else:
                        logger.debug(
                            "CV term %s - %s is valid CV term",
                            accession,
                            cv_term.name,
                        )
                    self.search_cache[key] = (True, "")
                    return self.search_cache[key]
                if not parent_cv_term:
                    self.search_cache[key] = (
                        False,
                        f"'{cv_term.source}' is not valid source or [{cv_term.source}, {accession}, {cv_term.name}] is not found in {cv_term.source} ontology",
                    )
                else:
                    self.search_cache[key] = (
                        False,
                        f"{cv_term.name} {accession} is not child of {parent.accession} on source {parent.source}. ",
                    )
                return self.search_cache[key]

            else:
                self.search_cache[key] = (False, f"{accession} does not match")
                return self.search_cache[key]

        except httpx2.HTTPStatusError as ex:
            return False, f"{accession} search failed: {ex!s}"
        except Exception as ex:
            return (
                False,
                f"{accession} is not in {cv_term.source} ontology. {ex!s}",
            )
