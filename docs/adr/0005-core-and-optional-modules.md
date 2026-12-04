# Core versus optional modules

Status: amended. Country-specific tax rules live outside the core in an
optional rental and tax module. Ownership percentages per cost center and cost
center groups were discarded; see the consequences below.

The v1 core is limited to importing, classifying, validating and reporting.
Country-specific tax rules live outside the core in an optional rental and tax
module.

This keeps the core small and independent of jurisdiction-specific rules that
change often and are irrelevant to users who do not need them. Optional modules
add their own tables and parameters without altering the core schema.

## Consequences

- The core category model carries only name, kind and fixed/variable; tax-report
  mappings live in the optional module.
- Ownership percentages per cost center and cost center groups are not part of
  the core and are not planned: the owner's accounts already hold the full
  amounts, and the Transactions filters cover grouping and personal tax-style
  views.
- The rental/tax module and the core can be tested and released separately.
