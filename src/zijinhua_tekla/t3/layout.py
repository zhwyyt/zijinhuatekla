"""File names inside one T3 batch directory, shared by the stages that write and read them."""

# Stage outputs, in pipeline order. The frozen export itself lives in batch/ and selection/.
GEOMETRY = "geometry/实例几何证据.json"          # L2 single-part facts
DIRECTIONS = "directions/方向候选与实际跨度.json"  # per-instance direction candidates
GROUPS = "groups/构件方向分组.json"              # per-assembly direction groups
NAMES = "names.json"                            # assembly display names
FEATURES = "features.json"                      # L4 part features
RELATIONS = "interfaces/relations.json"         # L3 part relations
CANDIDATES = "candidates.json"                  # L6 axis candidates
SECTIONS = "sections"                           # cached station slices per assembly
LEDGERS = "ledgers"                             # L7/L8 main-material ledger per assembly
EVIDENCE = "evidence"                           # accepted slice/axis per assembly (gzip)
AUDIT = "audit"                                 # axis trials per assembly
