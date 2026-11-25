"""Ontology terms for the LoanOps capability knowledge graph (v1 + v2 + v3 + v4).

v4 adds SOP document concepts — BusinessConcept, BusinessRule, DocSection, and
ConceptRelationship — so SOP extraction can anchor glossary terms and policy
rules back to the document section that stated them (ADR-035 Phase 2).
"""

from __future__ import annotations

from pathlib import Path

from rdflib import Graph, Namespace, URIRef
from rdflib.term import Node

DEFAULT_NAMESPACE = "https://loanops.local/ontology/"

ONTOLOGY_TTL_PATH = Path(__file__).resolve().parent / "ontology.ttl"


def loanops_ns(base: str = DEFAULT_NAMESPACE) -> Namespace:
    normalized = base if base.endswith("/") or base.endswith("#") else f"{base}/"
    return Namespace(normalized)


def load_ontology_graph(namespace_base: str = DEFAULT_NAMESPACE) -> Graph:
    """Parse ``ontology.ttl`` into an rdflib Graph.

    When ``namespace_base`` differs from :data:`DEFAULT_NAMESPACE`, every
    term minted under the canonical ``loanops:`` IRI is rewritten onto the
    alternate base so callers (tests, alternate deployments) can reuse the
    single canonical TTL file under a different namespace without
    maintaining a second copy.
    """
    graph = Graph()
    graph.parse(ONTOLOGY_TTL_PATH, format="turtle")

    default_ns = str(loanops_ns())
    target_ns = str(loanops_ns(namespace_base))
    if target_ns == default_ns:
        return graph

    rewritten = Graph()
    for prefix, ns in graph.namespaces():
        rewritten.bind(prefix, ns)

    def _rewrite(term: Node) -> Node:
        if isinstance(term, URIRef):
            text = str(term)
            if text.startswith(default_ns):
                return URIRef(target_ns + text[len(default_ns) :])
        return term

    for s, p, o in graph:
        rewritten.add((_rewrite(s), _rewrite(p), _rewrite(o)))
    return rewritten


# Local names (append to Namespace) — v1
CLASS_CAPABILITY = "Capability"
CLASS_DOMAIN = "BusinessDomain"
CLASS_APPLICATION = "Application"
CLASS_MCP_SERVER = "MCPServer"
CLASS_API = "API"
CLASS_API_OPERATION = "APIOperation"
CLASS_PERMISSION = "Permission"
CLASS_ROLE = "Role"
CLASS_PRINCIPAL = "Principal"
CLASS_DOCUMENTATION = "Documentation"
CLASS_REPOSITORY = "Repository"
CLASS_REVIEW_STATUS = "ReviewStatus"

# v2 enterprise / multi-repo (ADR-015)
CLASS_ENTERPRISE = "Enterprise"
CLASS_DEPLOYABLE = "Deployable"
CLASS_API_SURFACE = "ApiSurface"
CLASS_CODE_UNIT = "CodeUnit"
CLASS_DATA_STORE = "DataStore"
CLASS_EVENT_TOPIC = "EventTopic"
CLASS_SDK_PACKAGE = "SdkPackage"
CLASS_SERVICE_PROXY = "ServiceProxy"
CLASS_ROUTE_COMPOSITION = "RouteComposition"
CLASS_AUTH_PROVIDER = "AuthProvider"
CLASS_CROSS_APP_RELATIONSHIP = "CrossAppRelationship"
CLASS_EVIDENCE = "Evidence"
CLASS_PROPOSAL = "Proposal"

# v3 business process (ADR-028)
CLASS_BUSINESS_PROCESS = "BusinessProcess"
CLASS_PROCESS_STEP = "ProcessStep"
CLASS_TRANSITION = "Transition"
CLASS_CAPABILITY_LINK = "CapabilityLink"
CLASS_BUSINESS_SYSTEM = "BusinessSystem"
CLASS_REGULATION = "Regulation"

# v4 SOP document concepts (ADR-035)
CLASS_DOC_SECTION = "DocSection"
CLASS_BUSINESS_CONCEPT = "BusinessConcept"
CLASS_BUSINESS_RULE = "BusinessRule"
CLASS_CONCEPT_RELATIONSHIP = "ConceptRelationship"
# ADR-036 / Core 4.1.0
CLASS_SOP_DOCUMENT = "SopDocument"
CLASS_PROCESS_INPUT = "ProcessInput"
CLASS_PROCESS_OUTPUT = "ProcessOutput"
CLASS_PROCESS_EXCEPTION = "ProcessException"
CLASS_ACTIVITY = "Activity"

PRED_HAS_DOMAIN = "hasDomain"
PRED_IMPLEMENTED_BY = "implementedBy"
PRED_EXPOSED_BY = "exposedBy"
PRED_REQUIRES_PERMISSION = "requiresPermission"
PRED_AVAILABLE_TO = "availableTo"
PRED_DEPENDS_ON = "dependsOn"
PRED_RELATED_TO = "relatedTo"
PRED_DOCUMENTED_BY = "documentedBy"
PRED_DERIVED_FROM = "derivedFrom"
PRED_REVIEWED_BY = "reviewedBy"
PRED_BELONGS_TO_APP = "belongsToApp"
PRED_OPERATION_ID = "operationId"
PRED_HTTP_METHOD = "httpMethod"
PRED_HTTP_PATH = "httpPath"
PRED_READ_ONLY = "readOnly"
PRED_INTENT = "intent"
PRED_EXAMPLES = "examples"
PRED_REVIEW_STATUS = "hasReviewStatus"
PRED_SOURCE = "source"
PRED_CONFIDENCE = "confidence"
PRED_VERSION = "version"

# v2 predicates
PRED_HAS_EVIDENCE = "hasEvidence"
PRED_IMPLEMENTED_BY_CODE_UNIT = "implementedByCodeUnit"
PRED_BELONGS_TO_REPO = "belongsToRepository"
PRED_HAS_DEPLOYABLE = "hasDeployable"
PRED_HAS_API_SURFACE = "hasApiSurface"
PRED_RELATIONSHIP_KIND = "relationshipKind"
PRED_FROM_APP = "fromApplication"
PRED_TO_APP = "toApplication"
PRED_TO_OPERATION = "toOperation"
PRED_TO_PACKAGE = "toPackage"
PRED_TO_TOPIC = "toTopic"
PRED_TO_DATASTORE = "toDataStore"
PRED_TO_AUTH = "toAuthProvider"
PRED_AUTHZ_SOURCE = "authzSource"
PRED_REPO_ID = "repositoryId"
PRED_COMMIT_SHA = "commitSha"
PRED_FILE_PATH = "filePath"
PRED_LINE_START = "lineStart"
PRED_LINE_END = "lineEnd"
PRED_DETECTOR_ID = "detectorId"
PRED_DETECTOR_VERSION = "detectorVersion"
PRED_EXTRACTED_AT = "extractedAt"
PRED_PACKAGE_ID = "packageId"
PRED_TOPIC_NAME = "topicName"
PRED_CONN_KEY = "connectionKey"
PRED_SERVICE_URL_KEY = "serviceUrlKey"
PRED_PROXY_CLASS = "proxyClass"
PRED_PROXY_BASE = "proxyBase"
PRED_COMPOSED_PATH = "composedPath"
PRED_CALLER_SYMBOL = "callerSymbol"
PRED_HOSTS = "hosts"

# v3 process predicates (ADR-028)
PRED_HAS_STEP = "hasStep"
PRED_FIRST_STEP = "firstStep"
PRED_HAS_TRANSITION = "hasTransition"
PRED_FROM_STEP = "fromStep"
PRED_TO_STEP = "toStep"
PRED_GUARD_LABEL = "guardLabel"
PRED_TRANSITION_KIND = "transitionKind"
PRED_STEP_KIND = "stepKind"
PRED_SUB_PROCESS_OF = "subProcessOf"
PRED_HAS_CAPABILITY_LINK = "hasCapabilityLink"
PRED_TO_CAPABILITY = "toCapability"
PRED_OPERATION_KEY = "operationKey"
PRED_LINK_TYPE = "linkType"
PRED_LINK_STATUS = "linkStatus"
PRED_USES_SYSTEM = "usesSystem"
PRED_GOVERNED_BY = "governedBy"
PRED_SOP_ROLE_LABEL = "sopRoleLabel"
PRED_PROCEDURE_ID = "procedureId"
PRED_EFFECTIVE_DATE = "effectiveDate"
PRED_SOURCE_SECTION = "sourceSection"
PRED_SOURCE_ORDINAL = "sourceOrdinal"
PRED_SOURCE_PAGE_ID = "sourcePageId"
PRED_SOURCE_VERSION = "sourceVersion"
PRED_SOURCE_HASH = "sourceHash"
PRED_EXTRACTOR_VERSION = "extractorVersion"
PRED_MAPS_HASH = "mapsHash"
PRED_THRESHOLD_TEXT = "thresholdText"
PRED_THRESHOLD_VALUE = "thresholdValue"
PRED_THRESHOLD_UNIT = "thresholdUnit"
PRED_SOURCE_COMPLETENESS = "sourceCompleteness"
PRED_EXTRACTION_STATUS = "extractionStatus"
PRED_VALIDATION_STATUS = "validationStatus"
PRED_SOURCE_STATUS = "sourceStatus"
PRED_LOST_FEATURES = "lostFeatures"

# v4 SOP document concept predicates (ADR-035)
PRED_MENTIONS_CONCEPT = "mentionsConcept"
PRED_DEFINES_RULE = "definesRule"
PRED_ONTOLOGY_VERSION = "ontologyVersion"
PRED_EVIDENCE_QUOTE_HASH = "evidenceQuoteHash"
PRED_CONCEPT_OF = "conceptOf"  # optional DocSection -> Concept
PRED_RULE_OF = "ruleOf"
PRED_RELATED_CONCEPT = "relatedConcept"
PRED_RELATIONSHIP_TYPE = "relationshipType"
PRED_REPLACED_BY = "replacedBy"
PRED_DEPRECATED = "deprecated"  # or use owl:deprecated in TTL only
# ADR-036 / Core 4.1.0
PRED_HAS_SECTION = "hasSection"
PRED_HAS_INPUT = "hasInput"
PRED_HAS_OUTPUT = "hasOutput"
PRED_RAISES_EXCEPTION = "raisesException"
PRED_REFERENCES_SOP = "referencesSop"
PRED_WAS_DERIVED_FROM = "wasDerivedFrom"

STEP_KINDS = frozenset({"start", "task", "decision", "end"})
TRANSITION_KINDS = frozenset({"normal", "override", "loopback"})
LINK_STATUSES = frozenset({"ok", "broken", "unverified"})
THRESHOLD_UNITS = frozenset(
    {"calendar_days", "business_days", "days_unspecified", "months"}
)
SOURCE_COMPLETENESS = frozenset(
    {"lossy_unverified", "verified_complete", "complete_unverified"}
)
EXTRACTION_STATUSES = frozenset({"full", "partial", "stub"})
VALIDATION_STATUSES = frozenset({"pass", "fail"})
SOURCE_STATUSES = frozenset({"current", "stale"})

# CrossAppRelationship kinds
KIND_CALLS_OPERATION = "callsOperation"
KIND_CALLS_APPLICATION = "callsApplication"
KIND_CONSUMES_SDK = "consumesSdk"
KIND_SHARES_DTO = "sharesDto"
KIND_PUBLISHES_EVENT = "publishesEvent"
KIND_SUBSCRIBES_EVENT = "subscribesEvent"
KIND_READS_DATASTORE = "readsDataStore"
KIND_OWNS_DATASTORE = "ownsDataStore"
KIND_AUTHENTICATES_VIA = "authenticatesVia"
KIND_OVERLAPS_CAPABILITY = "overlapsCapability"

RELATIONSHIP_KINDS = frozenset(
    {
        KIND_CALLS_OPERATION,
        KIND_CALLS_APPLICATION,
        KIND_CONSUMES_SDK,
        KIND_SHARES_DTO,
        KIND_PUBLISHES_EVENT,
        KIND_SUBSCRIBES_EVENT,
        KIND_READS_DATASTORE,
        KIND_OWNS_DATASTORE,
        KIND_AUTHENTICATES_VIA,
        KIND_OVERLAPS_CAPABILITY,
    }
)

AUTHZ_SOURCES = frozenset({"attribute", "class-level", "convention", "unknown"})
