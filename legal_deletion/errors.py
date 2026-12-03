"""Integer business codes used by the version-chain builder."""

CHAIN_GAP = 2001
MULTIPLE_CURRENT = 2002
DANGLING_REFERENCE = 2003
DUPLICATE_VERSION = 2004
INVALID_VERSION_NUMBER = 2005
CURRENT_VERSION_NOT_FOUND = 2006
EMPTY_DOCUMENT = 2007
TARGET_NOT_FOUND = 2008

ERROR_NAMES = {
    CHAIN_GAP: "version_chain_gap",
    MULTIPLE_CURRENT: "multiple_current_versions",
    DANGLING_REFERENCE: "dangling_reference",
    DUPLICATE_VERSION: "duplicate_version_id",
    INVALID_VERSION_NUMBER: "invalid_version_number",
    CURRENT_VERSION_NOT_FOUND: "current_version_not_found",
    EMPTY_DOCUMENT: "empty_document",
    TARGET_NOT_FOUND: "deletion_target_not_found",
}

